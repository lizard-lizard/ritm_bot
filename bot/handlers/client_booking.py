"""Client self-booking flow, 'My Bookings', cancellation, and rescheduling."""

from __future__ import annotations

from datetime import date, timedelta
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.db.repository import CRMRepository, SlotConflictError, parse_utc, utc_now
from bot.handlers.helpers import render_client_master_card
from bot.keyboards.callbacks import ClientFlowCB
from bot.keyboards.client_kb import (
    client_booking_detail_kb,
    client_confirm_kb,
    client_dates_kb,
    client_my_bookings_kb,
    client_slots_kb,
)
from bot.services.calendar_sync import (
    build_google_calendar_event_url,
    sign_event_ics_token,
)
from bot.services.freemium import PlanGuard
from bot.services.moderation import check_text, sanitize_text
from bot.services.notifications import (
    esc,
    format_appointment_card_for_client,
    format_local_dt,
    safe_edit_text,
    safe_send_message,
)
from bot.services.slots import (
    day_bounds_utc,
    get_available_dates,
    get_available_slots,
    local_to_utc,
)
from bot.states.forms import ClientBookingFSM

router = Router(name="client_booking")


@router.callback_query(ClientFlowCB.filter(F.action == "card"), StateFilter("*"))
async def cb_client_master_card(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_id(callback_data.m_id)
    if master is None:
        await callback.answer("Мастер не найден", show_alert=True)
        return
    await repo.get_or_create_client_by_tg(
        master.id,
        tg_user_id=callback.from_user.id,
        tg_username=callback.from_user.username,
        name=callback.from_user.full_name or "Клиент",
    )
    await render_client_master_card(
        callback,
        master=master,
        viewer_tg_id=callback.from_user.id,
        repo=repo,
        plan_guard=plan_guard,
        settings=settings,
    )
    await callback.answer()


async def _show_client_dates(
    callback: CallbackQuery,
    *,
    master_id: int,
    service_id: int,
    repo: CRMRepository,
) -> None:
    assert callback.message is not None
    master = await repo.get_master_by_id(master_id)
    svc = await repo.get_service(service_id, master_id)
    if master is None or svc is None or not svc.is_active:
        await callback.answer("Услуга недоступна", show_alert=True)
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
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К услугам", callback_data=f"cf:card:{master.id}:0:")]
            ]
        )
        await safe_edit_text(
            callback.message,
            f"😔 На ближайшие 14 дней свободных окошек на «{esc(svc.name)}» пока нет.",
            reply_markup=kb,
        )
        return

    await safe_edit_text(
        callback.message,
        f"✨ <b>{esc(svc.name)}</b> — {svc.price} ₽ ({svc.duration_min} мин)\n"
        f"👩‍💼 Мастер: {esc(master.display_name)}\n\n"
        f"📅 <b>Выберите удобный день:</b>",
        reply_markup=client_dates_kb(master.id, svc.id, dates),
    )


@router.callback_query(ClientFlowCB.filter(F.action == "svc"))
async def cb_client_pick_service(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    await state.update_data(reschedule_appt_id=None)
    await _show_client_dates(callback, master_id=callback_data.m_id, service_id=callback_data.s_id, repo=repo)
    await callback.answer()


@router.callback_query(ClientFlowCB.filter(F.action == "dt"))
async def cb_client_pick_date(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    repo: CRMRepository,
) -> None:
    assert callback.message is not None
    master = await repo.get_master_by_id(callback_data.m_id)
    svc = await repo.get_service(callback_data.s_id, callback_data.m_id)
    if master is None or svc is None:
        await callback.answer("Услуга не найдена", show_alert=True)
        return
    y, m, d = int(callback_data.arg[:4]), int(callback_data.arg[4:6]), int(callback_data.arg[6:8])
    target_date = date(y, m, d)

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
        await callback.answer("Свободные окна на этот день уже разобрали", show_alert=True)
        await _show_client_dates(callback, master_id=master.id, service_id=svc.id, repo=repo)
        return

    await safe_edit_text(
        callback.message,
        f"📅 <b>{target_date.strftime('%d.%m.%Y')}</b> · {esc(svc.name)} ({svc.duration_min} мин)\n\n"
        f"🕒 <b>Выберите время:</b>",
        reply_markup=client_slots_kb(master.id, svc.id, callback_data.arg, slots),
    )
    await callback.answer()


@router.callback_query(ClientFlowCB.filter(F.action == "tm"))
async def cb_client_pick_time(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_id(callback_data.m_id)
    svc = await repo.get_service(callback_data.s_id, callback_data.m_id)
    if master is None or svc is None:
        await callback.answer("Не найдено", show_alert=True)
        return

    date_part, _, time_part = callback_data.arg.partition("_")
    target_date = date(int(date_part[:4]), int(date_part[4:6]), int(date_part[6:8]))
    hhmm = f"{time_part[:2]}:{time_part[2:]}"

    client, _ = await repo.get_or_create_client_by_tg(
        master.id,
        tg_user_id=callback.from_user.id,
        tg_username=callback.from_user.username,
        name=callback.from_user.full_name or "Клиент",
    )

    if not client.phone:
        await state.update_data(
            cb_master_id=master.id,
            cb_service_id=svc.id,
            cb_slot_arg=callback_data.arg,
        )
        await state.set_state(ClientBookingFSM.phone_and_comment)
        await safe_edit_text(
            callback.message,
            f"📝 Почти готово!\n"
            f"Услуга: <b>{esc(svc.name)}</b> · {target_date.strftime('%d.%m')} в <b>{hhmm}</b>\n\n"
            f"Отправьте номер телефона (или комментарий/пожелание) одним сообщением, либо отправьте <code>-</code> чтобы пропустить:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="◀️ Изменить время",
                            callback_data=f"cf:dt:{master.id}:{svc.id}:{date_part}",
                        )
                    ]
                ]
            ),
        )
        await callback.answer()
        return

    await state.update_data(cb_comment="")
    await safe_edit_text(
        callback.message,
        f"📋 <b>Проверьте запись</b>\n\n"
        f"👩‍💼 Специалист: <b>{esc(master.display_name)}</b>\n"
        f"💼 Услуга: <b>{esc(svc.name)}</b> — {svc.price} ₽ ({svc.duration_min} мин)\n"
        f"📅 Дата и время: <b>{target_date.strftime('%d.%m.%Y')} в {hhmm}</b>\n"
        f"📞 Телефон: <code>{esc(client.phone)}</code>",
        reply_markup=client_confirm_kb(master.id, svc.id, callback_data.arg),
    )
    await callback.answer()


@router.message(ClientBookingFSM.phone_and_comment)
async def msg_client_phone_comment(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    assert message.from_user is not None
    data = await state.get_data()
    if "cb_master_id" not in data:
        await state.clear()
        return
    master = await repo.get_master_by_id(data["cb_master_id"])
    svc = await repo.get_service(data["cb_service_id"], data["cb_master_id"])
    if master is None or svc is None:
        await state.clear()
        return

    raw = sanitize_text(message.text, max_len=300, multiline=True)
    phone = ""
    comment = ""
    if raw not in ("-", ""):
        # If looks like phone digits, save to client.phone; otherwise save as comment
        digits = "".join(ch for ch in raw if ch.isdigit())
        if len(digits) >= 7:
            phone = raw[:30]
        else:
            mod = check_text(raw, field_label="Комментарий к записи", allow_links=False)
            if not mod.allowed:
                await repo.log_moderation_event(
                    message.from_user.id, master_id=master.id,
                    source="bot_booking_comment", field_name="Комментарий к записи",
                    category=mod.category, snippet=mod.matched,
                )
                await message.answer(f"⚠️ {esc(mod.reason)}. Отправьте другой комментарий или <code>-</code>:")
                return
            comment = raw[:300]

    client, _ = await repo.get_or_create_client_by_tg(
        master.id,
        tg_user_id=message.from_user.id,
        tg_username=message.from_user.username,
        name=message.from_user.full_name or "Клиент",
        phone=phone,
    )
    await state.set_state(None)
    await state.update_data(cb_comment=comment)

    slot_arg = data["cb_slot_arg"]
    date_part, _, time_part = slot_arg.partition("_")
    target_date = date(int(date_part[:4]), int(date_part[4:6]), int(date_part[6:8]))
    hhmm = f"{time_part[:2]}:{time_part[2:]}"

    await message.answer(
        f"📋 <b>Проверьте запись</b>\n\n"
        f"👩‍💼 Специалист: <b>{esc(master.display_name)}</b>\n"
        f"💼 Услуга: <b>{esc(svc.name)}</b> — {svc.price} ₽ ({svc.duration_min} мин)\n"
        f"📅 Дата и время: <b>{target_date.strftime('%d.%m.%Y')} в {hhmm}</b>"
        + (f"\n📞 Телефон: <code>{esc(client.phone)}</code>" if client.phone else "")
        + (f"\n💭 Комментарий: {esc(comment)}" if comment else ""),
        reply_markup=client_confirm_kb(master.id, svc.id, slot_arg),
    )


def _client_apple_ics_url(appt_id: int, settings: Settings) -> str:
    if not settings.webapp_url:
        return ""
    secret = settings.bot_token or "ritm-demo-secret"
    sig = sign_event_ics_token(appt_id, secret)
    return f"{settings.webapp_url.rstrip('/')}/cal/event/{appt_id}.ics?sig={sig}"


@router.callback_query(ClientFlowCB.filter(F.action == "go"))
async def cb_client_confirm_booking(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_id(callback_data.m_id)
    svc = await repo.get_service(callback_data.s_id, callback_data.m_id)
    if master is None or svc is None:
        await callback.answer("Не найдено", show_alert=True)
        return

    data = await state.get_data()
    reschedule_appt_id = data.get("reschedule_appt_id")
    comment = data.get("cb_comment", "")

    # Check Freemium client limit (for new client) and monthly booking limit (unless rescheduling)
    existing_clients = await repo.list_clients(master.id)
    already_client = any(c.client.tg_user_id == callback.from_user.id for c in existing_clients)
    if not already_client:
        cli_gate = await plan_guard.can_add_client(master)
        if not cli_gate.allowed:
            await safe_edit_text(
                callback.message,
                "😔 К сожалению, онлайн-запись к этому специалисту временно приостановлена. Свяжитесь с мастером напрямую.",
            )
            await safe_send_message(
                callback.bot,
                master.tg_user_id,
                f"⚠️ <b>Новый клиент не смог записаться!</b>\n"
                f"Достигнут лимит базы клиентов на тарифе Free ({cli_gate.limit}).\n"
                f"Перейдите на Pro, чтобы принимать новых клиентов без ограничений!",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")]]
                ),
            )
            await callback.answer()
            return

    if not reschedule_appt_id:
        bk_gate = await plan_guard.can_create_booking(master)
        if not bk_gate.allowed:
            await safe_edit_text(
                callback.message,
                "😔 К сожалению, онлайн-запись к этому специалисту на этот месяц временно недоступна.",
            )
            await safe_send_message(
                callback.bot,
                master.tg_user_id,
                f"⚠️ <b>Клиент пытался записаться, но лимит записей Free ({bk_gate.limit}/мес) исчерпан!</b>\n"
                f"Подключите Pro в 1 клик, чтобы открыть безлимитную запись.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")]]
                ),
            )
            await callback.answer()
            return

    client, _ = await repo.get_or_create_client_by_tg(
        master.id,
        tg_user_id=callback.from_user.id,
        tg_username=callback.from_user.username,
        name=callback.from_user.full_name or "Клиент",
    )

    date_part, _, time_part = callback_data.arg.partition("_")
    target_date = date(int(date_part[:4]), int(date_part[4:6]), int(date_part[6:8]))
    hhmm = f"{time_part[:2]}:{time_part[2:]}"
    start_utc = local_to_utc(target_date, hhmm, master.timezone)
    end_utc = start_utc + timedelta(minutes=svc.duration_min)
    status = "confirmed" if master.auto_confirm else "pending"

    ext_conflicts = await repo.list_external_calendar_events(
        master.id,
        start_from_utc=start_utc,
        start_to_utc=end_utc,
    )
    if ext_conflicts:
        await callback.answer("Ой! Это время уже занято в календаре мастера. Выберите другое окно.", show_alert=True)
        await _show_client_dates(callback, master_id=master.id, service_id=svc.id, repo=repo)
        return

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
            status=status,
            client_comment=comment,
            buffer_min=master.buffer_min,
            exclude_appointment_id=reschedule_appt_id,
        )
    except SlotConflictError:
        await callback.answer("Ой! Это время только что заняли. Выберите другое окно.", show_alert=True)
        await _show_client_dates(callback, master_id=master.id, service_id=svc.id, repo=repo)
        return

    if reschedule_appt_id:
        await repo.update_appointment_status(reschedule_appt_id, "cancelled_client")

    await state.clear()
    detail = await repo.get_appointment_detail(appt.id)
    assert detail is not None

    dt_str = format_local_dt(appt.start_utc, master.timezone)
    if reschedule_appt_id:
        master_msg = (
            f"🔄 <b>Клиент перенёс запись!</b>\n\n"
            f"👤 {esc(client.name)}\n"
            f"💼 {esc(svc.name)} — {svc.price} ₽\n"
            f"🕒 Новое время: <b>{dt_str}</b>"
        )
    else:
        master_msg = (
            f"🔔 <b>Новая онлайн-запись!</b>\n\n"
            f"👤 {esc(client.name)}" + (f" (@{esc(client.tg_username)})" if client.tg_username else "") + "\n"
            f"💼 {esc(svc.name)} — {svc.price} ₽\n"
            f"🕒 {dt_str}\n"
            f"📍 Статус: {'подтверждена автоматически' if status == 'confirmed' else 'ожидает подтверждения'}"
        )
    await safe_send_message(
        callback.bot,
        master.tg_user_id,
        master_msg,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="📋 Открыть запись", callback_data=f"bk:view:{appt.id}:today")]]
        ),
    )

    client_status_txt = (
        "🎉 <b>Вы успешно записаны!</b>"
        if status == "confirmed"
        else "⏳ <b>Заявка отправлена мастеру!</b> Мы сообщим, как только он подтвердит время."
    )
    gcal_url = build_google_calendar_event_url(detail)
    apple_url = _client_apple_ics_url(appt.id, settings)
    confirm_rows: list[list[InlineKeyboardButton]] = []
    cal_row = [InlineKeyboardButton(text="📅 Google Календарь", url=gcal_url)]
    if apple_url:
        cal_row.append(InlineKeyboardButton(text="🍏 Apple Календарь", url=apple_url))
    confirm_rows.append(cal_row)
    confirm_rows.append([InlineKeyboardButton(text="📅 Мои записи", callback_data="cf:my:0:0:")])
    await safe_edit_text(
        callback.message,
        client_status_txt + "\n\n" + format_appointment_card_for_client(detail),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=confirm_rows),
    )
    await callback.answer("Запись оформлена!")


# ------------------------------------------------------------------
# Client 'My Bookings'
# ------------------------------------------------------------------


@router.callback_query(ClientFlowCB.filter(F.action == "my"), StateFilter("*"))
async def cb_client_my_bookings(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    assert callback.message is not None
    tg_id = callback.from_user.id
    upcoming = await repo.list_client_appointments(tg_id, upcoming_only=True)
    masters = await repo.list_client_masters(tg_id)
    own_master = await repo.get_master_by_tg_id(tg_id)

    if upcoming:
        text = "📅 <b>Ваши предстоящие записи:</b>\nНажмите на запись, чтобы посмотреть детали, перенести или отменить."
    elif masters:
        text = "📅 У вас пока нет предстоящих записей.\nВы можете записаться повторно к своему мастеру ниже:"
    else:
        text = (
            "📅 У вас пока нет записей.\n"
            "Чтобы записаться к мастеру или репетитору, перейдите по его персональной ссылке!"
        )
    await safe_edit_text(
        callback.message,
        text,
        reply_markup=client_my_bookings_kb(
            upcoming,
            masters,
            is_master_user=own_master is not None,
            webapp_url=settings.webapp_url,
        ),
    )
    await callback.answer()


@router.callback_query(ClientFlowCB.filter(F.action == "view"))
async def cb_client_view_booking(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    appt_id = int(callback_data.arg)
    detail = await repo.get_appointment_detail(appt_id)
    if detail is None or detail.client_tg_user_id != callback.from_user.id:
        await callback.answer("Запись не найдена", show_alert=True)
        return
    master = await repo.get_master_by_id(detail.appointment.master_id)
    limit_hours = master.cancel_limit_hours if master else 3
    can_cancel = parse_utc(detail.appointment.start_utc) - utc_now() >= timedelta(hours=limit_hours)
    text = format_appointment_card_for_client(detail)
    if not can_cancel and detail.appointment.status in ("pending", "confirmed"):
        text += f"\n\nℹ️ <i>Отмена/перенос онлайн закрыты менее чем за {limit_hours} ч до визита — напишите мастеру лично.</i>"
    gcal_url = build_google_calendar_event_url(detail) if detail.appointment.status in ("pending", "confirmed") else ""
    apple_url = _client_apple_ics_url(appt_id, settings) if detail.appointment.status in ("pending", "confirmed") else ""
    await safe_edit_text(
        callback.message,
        text,
        reply_markup=client_booking_detail_kb(
            detail,
            can_cancel=can_cancel,
            google_cal_url=gcal_url,
            apple_cal_url=apple_url,
        ),
    )
    await callback.answer()


@router.callback_query(ClientFlowCB.filter(F.action == "can"))
async def cb_client_cancel_booking(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    assert callback.from_user is not None
    appt_id = int(callback_data.arg)
    detail = await repo.get_appointment_detail(appt_id)
    if detail is None or detail.client_tg_user_id != callback.from_user.id:
        await callback.answer("Запись не найдена", show_alert=True)
        return
    master = await repo.get_master_by_id(detail.appointment.master_id)
    limit_hours = master.cancel_limit_hours if master else 3
    if parse_utc(detail.appointment.start_utc) - utc_now() < timedelta(hours=limit_hours):
        await callback.answer(f"Нельзя отменить менее чем за {limit_hours} ч", show_alert=True)
        return
    updated = await repo.update_appointment_status(appt_id, "cancelled_client")
    assert updated is not None
    dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
    await safe_send_message(
        callback.bot,
        updated.master_tg_user_id,
        f"❌ <b>Клиент отменил запись</b>\n\n"
        f"👤 {esc(updated.client_name)}\n"
        f"💼 {esc(updated.appointment.service_name)} · {dt_str}",
    )
    await callback.answer("Запись отменена")
    await cb_client_view_booking(callback, callback_data, repo, settings)


@router.callback_query(ClientFlowCB.filter(F.action == "resch"))
async def cb_client_reschedule(
    callback: CallbackQuery,
    callback_data: ClientFlowCB,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    assert callback.from_user is not None
    appt_id = int(callback_data.arg)
    detail = await repo.get_appointment_detail(appt_id)
    if detail is None or detail.client_tg_user_id != callback.from_user.id:
        await callback.answer("Запись не найдена", show_alert=True)
        return
    await state.update_data(reschedule_appt_id=appt_id)
    await _show_client_dates(
        callback,
        master_id=detail.appointment.master_id,
        service_id=detail.appointment.service_id,
        repo=repo,
    )
    await callback.answer("Выберите новую дату")
