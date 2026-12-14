"""Master appointments management, status transitions, payments, and manual booking."""

from __future__ import annotations

from datetime import date, timedelta
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.db.models import Master
from bot.db.repository import CRMRepository, SlotConflictError, utc_now
from bot.keyboards.callbacks import BookingCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import (
    booking_detail_kb,
    bookings_list_kb,
    manual_booking_clients_kb,
    manual_booking_dates_kb,
    manual_booking_services_kb,
    manual_booking_slots_kb,
    payment_method_kb,
)
from bot.services.freemium import PlanGuard
from bot.services.notifications import (
    esc,
    format_appointment_card_for_master,
    format_local_dt,
    safe_edit_text,
    safe_send_message,
)
from bot.services.slots import (
    day_bounds_utc,
    get_available_dates,
    get_available_slots,
    get_zone,
    local_to_utc,
)
from bot.states.forms import BookingFormFSM

router = Router(name="master_bookings")


async def _fetch_tab_appointments(repo: CRMRepository, master: Master, tab: str):
    now_dt = utc_now()
    local_today = now_dt.astimezone(get_zone(master.timezone)).date()
    if tab == "today":
        s, e = day_bounds_utc(local_today, master.timezone)
        return await repo.list_master_appointments(
            master.id,
            start_from_utc=s,
            start_to_utc=e,
            statuses=("pending", "confirmed", "completed", "no_show"),
        )
    if tab == "tomorrow":
        s, e = day_bounds_utc(local_today + timedelta(days=1), master.timezone)
        return await repo.list_master_appointments(
            master.id,
            start_from_utc=s,
            start_to_utc=e,
            statuses=("pending", "confirmed"),
        )
    if tab == "week":
        s, _ = day_bounds_utc(local_today, master.timezone)
        _, e = day_bounds_utc(local_today + timedelta(days=6), master.timezone)
        return await repo.list_master_appointments(
            master.id,
            start_from_utc=s,
            start_to_utc=e,
            statuses=("pending", "confirmed"),
        )
    if tab == "pending":
        return await repo.list_master_appointments(
            master.id,
            start_from_utc=now_dt - timedelta(days=1),
            statuses=("pending",),
        )
    # history
    return await repo.list_master_appointments(
        master.id,
        descending=True,
        limit=15,
    )


async def _render_bookings_list(
    target: CallbackQuery | Message,
    master: Master,
    repo: CRMRepository,
    tab: str,
) -> None:
    details = await _fetch_tab_appointments(repo, master, tab)
    tab_titles = {
        "today": "Сегодня",
        "tomorrow": "Завтра",
        "week": "Ближайшие 7 дней",
        "pending": "Ожидают подтверждения",
        "history": "История записей",
    }
    header = f"📅 <b>Записи · {tab_titles.get(tab, tab)}</b>"
    body = "\n\nЗаписей нет." if not details else "\n\nНажмите на запись для управления:"
    kb = bookings_list_kb(details, tab, master.timezone)
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, header + body, reply_markup=kb)
    else:
        await target.answer(header + body, reply_markup=kb)


@router.callback_query(BookingCB.filter(F.action == "list"))
async def cb_bookings_list(callback: CallbackQuery, callback_data: BookingCB, state: FSMContext, repo: CRMRepository) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await _render_bookings_list(callback, master, repo, callback_data.arg or "today")
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "view"))
async def cb_booking_view(callback: CallbackQuery, callback_data: BookingCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    detail = await repo.get_appointment_detail(callback_data.id)
    if detail is None or detail.appointment.master_id != master.id:
        await callback.answer("Запись не найдена", show_alert=True)
        return
    await safe_edit_text(
        callback.message,
        format_appointment_card_for_master(detail),
        reply_markup=booking_detail_kb(detail, callback_data.arg or "today"),
    )
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "ok"))
async def cb_booking_confirm(callback: CallbackQuery, callback_data: BookingCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    detail = await repo.get_appointment_detail(callback_data.id)
    if detail is None or detail.appointment.master_id != master.id:
        await callback.answer("Не найдено", show_alert=True)
        return
    updated = await repo.update_appointment_status(detail.appointment.id, "confirmed")
    assert updated is not None
    if updated.client_tg_user_id:
        dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
        await safe_send_message(
            callback.bot,
            updated.client_tg_user_id,
            f"✅ <b>Запись подтверждена!</b>\n\n"
            f"👩‍💼 {esc(updated.master_name)} ждёт вас {dt_str}\n"
            f"💼 {esc(updated.appointment.service_name)}",
        )
    await callback.answer("Запись подтверждена")
    await cb_booking_view(callback, BookingCB(action="view", id=updated.appointment.id, arg=callback_data.arg), repo)


@router.callback_query(BookingCB.filter(F.action == "can"))
async def cb_booking_cancel(callback: CallbackQuery, callback_data: BookingCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    detail = await repo.get_appointment_detail(callback_data.id)
    if detail is None or detail.appointment.master_id != master.id:
        await callback.answer("Не найдено", show_alert=True)
        return
    updated = await repo.update_appointment_status(detail.appointment.id, "cancelled_master")
    assert updated is not None
    if updated.client_tg_user_id:
        dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
        await safe_send_message(
            callback.bot,
            updated.client_tg_user_id,
            f"🚫 <b>Мастер отменил запись</b>\n\n"
            f"👩‍💼 {esc(updated.master_name)}\n"
            f"💼 {esc(updated.appointment.service_name)} · {dt_str}\n"
            f"Вы можете выбрать другое время в меню «Мои записи».",
        )
    await callback.answer("Запись отменена")
    await cb_booking_view(callback, BookingCB(action="view", id=updated.appointment.id, arg=callback_data.arg), repo)


@router.callback_query(BookingCB.filter(F.action == "noshow"))
async def cb_booking_noshow(callback: CallbackQuery, callback_data: BookingCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    detail = await repo.get_appointment_detail(callback_data.id)
    if detail is None or detail.appointment.master_id != master.id:
        await callback.answer("Не найдено", show_alert=True)
        return
    updated = await repo.update_appointment_status(detail.appointment.id, "no_show")
    assert updated is not None
    await callback.answer("Отмечена неявка")
    await cb_booking_view(callback, BookingCB(action="view", id=updated.appointment.id, arg=callback_data.arg), repo)


@router.callback_query(BookingCB.filter(F.action == "pay_menu"))
async def cb_booking_pay_menu(callback: CallbackQuery, callback_data: BookingCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    detail = await repo.get_appointment_detail(callback_data.id)
    if detail is None or detail.appointment.master_id != master.id:
        await callback.answer("Не найдено", show_alert=True)
        return
    await safe_edit_text(
        callback.message,
        f"💰 <b>Завершение записи #{detail.appointment.id}</b>\n"
        f"Услуга: {esc(detail.appointment.service_name)} ({detail.appointment.price} ₽)\n\n"
        f"Выберите способ оплаты:",
        reply_markup=payment_method_kb(detail.appointment.id, callback_data.arg or "today"),
    )
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "pay"))
async def cb_booking_pay_method(
    callback: CallbackQuery,
    callback_data: BookingCB,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    method, _, back_tab = callback_data.arg.partition("_")
    detail = await repo.get_appointment_detail(callback_data.id)
    if detail is None or detail.appointment.master_id != master.id:
        await callback.answer("Не найдено", show_alert=True)
        return

    if method == "free":
        updated = await repo.complete_and_pay_appointment(detail.appointment.id, payment_method="free", paid_amount=0)
        assert updated is not None
        await callback.answer("Визит завершён (бесплатно)")
        await safe_edit_text(
            callback.message,
            format_appointment_card_for_master(updated),
            reply_markup=booking_detail_kb(updated, back_tab or "today"),
        )
        return

    await state.update_data(
        pay_appt_id=detail.appointment.id,
        pay_method=method,
        pay_back_tab=back_tab or "today",
        default_price=detail.appointment.price,
    )
    await state.set_state(BookingFormFSM.pay_amount)
    await safe_edit_text(
        callback.message,
        f"💳 Введите фактически полученную сумму в рублях (или отправьте <code>-</code> для цены по прайсу <b>{detail.appointment.price} ₽</b>):",
        reply_markup=cancel_fsm_kb(f"bk:view:{detail.appointment.id}:{back_tab or 'today'}"),
    )
    await callback.answer()


@router.message(BookingFormFSM.pay_amount)
async def msg_booking_pay_amount(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    data = await state.get_data()
    raw = (message.text or "").strip()
    if raw == "-":
        amount = int(data["default_price"])
    elif raw.isdigit() and int(raw) >= 0:
        amount = int(raw)
    else:
        await message.answer("Введите целое число >= 0 или <code>-</code>:")
        return

    updated = await repo.complete_and_pay_appointment(
        data["pay_appt_id"],
        payment_method=data["pay_method"],
        paid_amount=amount,
    )
    await state.clear()
    if updated:
        await message.answer(
            "✅ Визит завершён и оплата учтена!\n\n" + format_appointment_card_for_master(updated),
            reply_markup=booking_detail_kb(updated, data["pay_back_tab"]),
        )


@router.callback_query(BookingCB.filter(F.action == "note"))
async def cb_booking_note_ask(callback: CallbackQuery, callback_data: BookingCB, state: FSMContext) -> None:
    assert callback.message is not None
    await state.update_data(note_appt_id=callback_data.id, note_back_tab=callback_data.arg or "today")
    await state.set_state(BookingFormFSM.master_note)
    await safe_edit_text(
        callback.message,
        "📝 Введите вашу заметку по визиту (например, формулу цвета или тему урока):",
        reply_markup=cancel_fsm_kb(f"bk:view:{callback_data.id}:{callback_data.arg or 'today'}"),
    )
    await callback.answer()


@router.message(BookingFormFSM.master_note)
async def msg_booking_note_save(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    data = await state.get_data()
    updated = await repo.update_appointment_note(data["note_appt_id"], (message.text or "")[:500])
    await state.clear()
    if updated:
        await message.answer(
            "✅ Заметка сохранена.\n\n" + format_appointment_card_for_master(updated),
            reply_markup=booking_detail_kb(updated, data["note_back_tab"]),
        )


# ------------------------------------------------------------------
# Manual Booking Wizard (for Master)
# ------------------------------------------------------------------


async def start_manual_booking_for_client(
    target: CallbackQuery | Message,
    *,
    master: Master,
    client_id: int,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    services = await repo.list_services(master.id, active_only=True)
    if not services:
        text = "⚠️ Сначала добавьте хотя бы одну активную услугу в разделе «Услуги»."
        if isinstance(target, CallbackQuery):
            await target.answer(text, show_alert=True)
        else:
            await target.answer(text)
        return

    await state.update_data(man_client_id=client_id)
    kb = manual_booking_services_kb(services)
    text = "➕ <b>Ручная запись (шаг 2/4)</b>\nВыберите услугу:"
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(BookingCB.filter(F.action == "man_start"))
async def cb_manual_start(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return

    gate = await plan_guard.can_create_booking(master)
    if not gate.allowed:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")],
                [InlineKeyboardButton(text="◀️ В кабинет", callback_data="nav:master:")],
            ]
        )
        await safe_edit_text(callback.message, f"🔒 {gate.reason}", reply_markup=kb)
        await callback.answer()
        return

    await state.clear()
    clients = await repo.list_clients(master.id)
    await safe_edit_text(
        callback.message,
        "➕ <b>Ручная запись (шаг 1/4)</b>\nВыберите клиента или создайте нового:",
        reply_markup=manual_booking_clients_kb(clients),
    )
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "man_newcli"))
async def cb_manual_new_client(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    gate = await plan_guard.can_add_client(master)
    if not gate.allowed:
        await callback.answer(gate.reason, show_alert=True)
        return
    await state.set_state(BookingFormFSM.manual_new_name)
    await safe_edit_text(
        callback.message,
        "👤 Введите имя нового клиента:",
        reply_markup=cancel_fsm_kb("nav:master:"),
    )
    await callback.answer()


@router.message(BookingFormFSM.manual_new_name)
async def msg_manual_new_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2 or len(name) > 60:
        await message.answer("Имя должно быть от 2 до 60 символов:")
        return
    await state.update_data(new_cli_name=name)
    await state.set_state(BookingFormFSM.manual_new_phone)
    await message.answer(
        "📞 Введите телефон клиента (или <code>-</code>, чтобы пропустить):",
        reply_markup=cancel_fsm_kb("nav:master:"),
    )


@router.message(BookingFormFSM.manual_new_phone)
async def msg_manual_new_phone(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        await state.clear()
        return
    raw_phone = (message.text or "").strip()
    phone = "" if raw_phone == "-" else raw_phone[:30]
    data = await state.get_data()
    client = await repo.create_offline_client(master.id, name=data["new_cli_name"], phone=phone)
    await state.set_state(None)
    await start_manual_booking_for_client(message, master=master, client_id=client.id, state=state, repo=repo)


@router.callback_query(BookingCB.filter(F.action == "man_cli"))
async def cb_manual_pick_client(callback: CallbackQuery, callback_data: BookingCB, state: FSMContext, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await start_manual_booking_for_client(callback, master=master, client_id=callback_data.id, state=state, repo=repo)
    await callback.answer()


async def _show_manual_dates(callback: CallbackQuery, master: Master, service_id: int, repo: CRMRepository) -> None:
    assert callback.message is not None
    svc = await repo.get_service(service_id, master.id)
    if svc is None:
        await callback.answer("Услуга не найдена", show_alert=True)
        return
    wh = await repo.get_working_hours(master.id)
    blocks = await repo.list_blocked_slots(master.id)
    now_dt = utc_now()
    appts = [
        d.appointment
        for d in await repo.list_master_appointments(
            master.id,
            start_from_utc=now_dt - timedelta(days=1),
            statuses=("pending", "confirmed"),
        )
    ]
    ext_events = await repo.list_external_calendar_events(
        master.id,
        start_from_utc=now_dt - timedelta(days=1),
        start_to_utc=now_dt + timedelta(days=16),
    )
    dates = get_available_dates(
        master=master,
        working_hours=wh,
        blocked_slots=blocks,
        appointments=appts,
        duration_min=svc.duration_min,
        days_ahead=14,
        now_utc=now_dt,
        external_events=ext_events,
    )
    if not dates:
        await safe_edit_text(
            callback.message,
            "😔 На ближайшие 14 дней нет свободных окон по вашему графику.",
            reply_markup=cancel_fsm_kb("nav:master:"),
        )
        return
    await safe_edit_text(
        callback.message,
        f"➕ <b>Ручная запись (шаг 3/4)</b>\nУслуга: <b>{esc(svc.name)}</b>\nВыберите дату:",
        reply_markup=manual_booking_dates_kb(dates),
    )


@router.callback_query(BookingCB.filter(F.action == "man_svc"))
async def cb_manual_pick_service(callback: CallbackQuery, callback_data: BookingCB, state: FSMContext, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await state.update_data(man_service_id=callback_data.id)
    await _show_manual_dates(callback, master, callback_data.id, repo)
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "man_dates_back"))
async def cb_manual_dates_back(callback: CallbackQuery, state: FSMContext, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    data = await state.get_data()
    if master and "man_service_id" in data:
        await _show_manual_dates(callback, master, data["man_service_id"], repo)
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "man_dt"))
async def cb_manual_pick_date(callback: CallbackQuery, callback_data: BookingCB, state: FSMContext, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    data = await state.get_data()
    if master is None or "man_service_id" not in data:
        await callback.answer("Сессия устарела", show_alert=True)
        return
    svc = await repo.get_service(data["man_service_id"], master.id)
    if svc is None:
        await callback.answer()
        return
    y, m, d = int(callback_data.arg[:4]), int(callback_data.arg[4:6]), int(callback_data.arg[6:8])
    target_date = date(y, m, d)
    await state.update_data(man_date=target_date.isoformat())

    wh = await repo.get_working_hours(master.id)
    blocks = await repo.list_blocked_slots(master.id, from_date=target_date.isoformat(), to_date=target_date.isoformat())
    s_utc, e_utc = day_bounds_utc(target_date, master.timezone)
    appts = [
        x.appointment
        for x in await repo.list_master_appointments(
            master.id,
            start_from_utc=s_utc - timedelta(hours=12),
            start_to_utc=e_utc + timedelta(hours=12),
            statuses=("pending", "confirmed"),
        )
    ]
    ext_events = await repo.list_external_calendar_events(
        master.id,
        start_from_utc=s_utc - timedelta(hours=12),
        start_to_utc=e_utc + timedelta(hours=12),
    )
    slots = get_available_slots(
        master=master,
        working_hours=wh,
        blocked_slots=blocks,
        appointments=appts,
        target_date=target_date,
        duration_min=svc.duration_min,
        external_events=ext_events,
    )
    if not slots:
        await callback.answer("Свободных окон на эту дату уже нет", show_alert=True)
        return
    await safe_edit_text(
        callback.message,
        f"➕ <b>Ручная запись (шаг 4/4)</b>\nДата: <b>{target_date.strftime('%d.%m.%Y')}</b>\nВыберите время:",
        reply_markup=manual_booking_slots_kb(slots),
    )
    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "man_tm"))
async def cb_manual_create(
    callback: CallbackQuery,
    callback_data: BookingCB,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    data = await state.get_data()
    if master is None or not {"man_client_id", "man_service_id", "man_date"}.issubset(data):
        await callback.answer("Сессия устарела", show_alert=True)
        return

    gate = await plan_guard.can_create_booking(master)
    if not gate.allowed:
        await callback.answer(gate.reason, show_alert=True)
        return

    svc = await repo.get_service(data["man_service_id"], master.id)
    client = await repo.get_client(data["man_client_id"], master.id)
    if svc is None or client is None:
        await callback.answer("Клиент или услуга не найдены", show_alert=True)
        return

    hhmm = f"{callback_data.arg[:2]}:{callback_data.arg[2:]}"
    target_date = date.fromisoformat(data["man_date"])
    start_utc = local_to_utc(target_date, hhmm, master.timezone)
    end_utc = start_utc + timedelta(minutes=svc.duration_min)

    try:
        appt = await repo.create_appointment(
            master_id=master.id,
            client_id=client.id,
            service_id=svc.id,
            service_name=svc.name,
            price=svc.price,
            duration_min=svc.duration_min,
            start_utc=start_utc,
            end_utc=end_utc,
            status="confirmed",
            buffer_min=master.buffer_min,
        )
    except SlotConflictError:
        await callback.answer("Это время уже занято!", show_alert=True)
        return

    await state.clear()
    detail = await repo.get_appointment_detail(appt.id)
    assert detail is not None
    if detail.client_tg_user_id:
        dt_str = format_local_dt(appt.start_utc, master.timezone)
        await safe_send_message(
            callback.bot,
            detail.client_tg_user_id,
            f"📅 <b>Мастер {esc(master.display_name)} записал вас на визит</b>\n\n"
            f"💼 {esc(svc.name)} — {svc.price} ₽\n"
            f"🕒 {dt_str}",
        )
    await safe_edit_text(
        callback.message,
        "✅ Запись создана!\n\n" + format_appointment_card_for_master(detail),
        reply_markup=booking_detail_kb(detail, "today"),
    )
    await callback.answer("Запись создана")
