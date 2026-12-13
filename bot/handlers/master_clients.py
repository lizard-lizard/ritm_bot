"""Master client base (list, search, segment filters, CRM card, notes, Pro tags)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.db.models import STATUS_LABELS, Master
from bot.db.repository import CRMRepository
from bot.handlers.master_bookings import start_manual_booking_for_client
from bot.keyboards.callbacks import ClientCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import client_detail_kb, clients_list_kb
from bot.services.freemium import PlanGuard, is_pro
from bot.services.notifications import esc, format_local_dt, safe_edit_text
from bot.states.forms import ClientFormFSM

router = Router(name="master_clients")


async def _show_clients_list(
    target: CallbackQuery | Message,
    *,
    master: Master,
    repo: CRMRepository,
    filter_mode: str = "all",
    page: int = 0,
    search: str = "",
) -> None:
    pro_active = is_pro(master)
    if filter_mode in ("vip", "sleeping") and not pro_active:
        if isinstance(target, CallbackQuery):
            await target.answer("Фильтры VIP и «Спящие» доступны в Pro", show_alert=True)
        return

    items = await repo.list_clients(master.id, search=search, filter_mode=filter_mode)
    total_cnt = await repo.count_clients(master.id)
    title_map = {"all": "Все клиенты", "vip": "⭐ VIP-клиенты", "sleeping": "😴 Спящие (>30 дней)"}
    header = f"👥 <b>{title_map.get(filter_mode, 'Клиенты')}</b> · В базе: <b>{total_cnt}</b>"
    if search:
        header += f"\n🔍 Поиск: <i>{esc(search)}</i>"
    if not items:
        header += "\n\nКлиенты не найдены."

    kb = clients_list_kb(items, filter_mode=filter_mode, page=page, is_pro_active=pro_active)
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, header, reply_markup=kb)
    else:
        await target.answer(header, reply_markup=kb)


async def _render_client_card(
    target: CallbackQuery | Message,
    *,
    master: Master,
    client_id: int,
    back_arg: str,
    repo: CRMRepository,
) -> None:
    stats = await repo.get_client_with_stats(client_id, master.id)
    if stats is None:
        if isinstance(target, CallbackQuery):
            await target.answer("Клиент не найден", show_alert=True)
        return
    c = stats.client
    pro_active = is_pro(master)
    last_v = format_local_dt(stats.last_visit_utc, master.timezone) if stats.last_visit_utc else "пока не было"
    tg_line = (
        f"@{esc(c.tg_username)}"
        if c.tg_username
        else (f'<a href="tg://user?id={c.tg_user_id}">открыть чат</a>' if c.tg_user_id else "оффлайн-клиент")
    )
    lines = [
        f"👤 <b>{esc(c.name)}</b>",
        f"📞 <b>Телефон:</b> {esc(c.phone) or 'не указан'}",
        f"💬 <b>Telegram:</b> {tg_line}",
        "",
        f"📊 <b>Визитов:</b> {stats.visits_count} (предстоит: {stats.upcoming_count}, неявок: {stats.no_shows_count})",
        f"💰 <b>Выручка (LTV):</b> {stats.ltv} ₽",
        f"🕒 <b>Последний визит:</b> {last_v}",
        f"🏷 <b>Теги:</b> {esc(c.tags) if c.tags else '—'}" + ("" if pro_active else " (Pro)"),
        f"📝 <b>Заметка:</b> {esc(c.notes) if c.notes else '—'}",
    ]
    kb = client_detail_kb(c.id, back_arg, pro_active)
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, "\n".join(lines), reply_markup=kb)
    else:
        await target.answer("\n".join(lines), reply_markup=kb)


@router.callback_query(ClientCB.filter(F.action == "list"))
async def cb_clients_list(callback: CallbackQuery, callback_data: ClientCB, state: FSMContext, repo: CRMRepository) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    filter_mode, _, page_s = callback_data.arg.partition("_")
    page = int(page_s) if page_s.isdigit() else 0
    await _show_clients_list(callback, master=master, repo=repo, filter_mode=filter_mode or "all", page=page)
    await callback.answer()


@router.callback_query(ClientCB.filter(F.action == "view"))
async def cb_client_view(callback: CallbackQuery, callback_data: ClientCB, state: FSMContext, repo: CRMRepository) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await _render_client_card(
        callback,
        master=master,
        client_id=callback_data.id,
        back_arg=callback_data.arg or "all_0",
        repo=repo,
    )
    await callback.answer()


@router.callback_query(ClientCB.filter(F.action == "search"))
async def cb_client_search_ask(callback: CallbackQuery, state: FSMContext) -> None:
    assert callback.message is not None
    await state.set_state(ClientFormFSM.search_query)
    await safe_edit_text(
        callback.message,
        "🔍 Введите имя, телефон или @username клиента для поиска:",
        reply_markup=cancel_fsm_kb(ClientCB(action="list", arg="all_0").pack()),
    )
    await callback.answer()


@router.message(ClientFormFSM.search_query)
async def msg_client_search_run(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    await state.clear()
    if master:
        await _show_clients_list(message, master=master, repo=repo, search=(message.text or "").strip())


@router.callback_query(ClientCB.filter(F.action == "add"))
async def cb_client_add_ask(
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
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")],
                [InlineKeyboardButton(text="◀️ К клиентам", callback_data=ClientCB(action="list", arg="all_0").pack())],
            ]
        )
        await safe_edit_text(callback.message, f"🔒 {gate.reason}", reply_markup=kb)
        await callback.answer()
        return

    await state.set_state(ClientFormFSM.add_name)
    await safe_edit_text(
        callback.message,
        "➕ <b>Новый клиент (1/2)</b>\nВведите имя клиента:",
        reply_markup=cancel_fsm_kb(ClientCB(action="list", arg="all_0").pack()),
    )
    await callback.answer()


@router.message(ClientFormFSM.add_name)
async def msg_client_add_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2 or len(name) > 60:
        await message.answer("Имя должно быть от 2 до 60 символов:")
        return
    await state.update_data(new_client_name=name)
    await state.set_state(ClientFormFSM.add_phone)
    await message.answer(
        "➕ <b>Новый клиент (2/2)</b>\nВведите телефон или отправьте <code>-</code>, чтобы пропустить:",
        reply_markup=cancel_fsm_kb(ClientCB(action="list", arg="all_0").pack()),
    )


@router.message(ClientFormFSM.add_phone)
async def msg_client_add_phone(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        await state.clear()
        return
    gate = await plan_guard.can_add_client(master)
    if not gate.allowed:
        await state.clear()
        await message.answer(f"🔒 {gate.reason}")
        return
    raw_phone = (message.text or "").strip()
    phone = "" if raw_phone == "-" else raw_phone[:30]
    data = await state.get_data()
    client = await repo.create_offline_client(master.id, name=data["new_client_name"], phone=phone)
    await state.clear()
    await message.answer("✅ Клиент добавлен в базу!")
    await _render_client_card(message, master=master, client_id=client.id, back_arg="all_0", repo=repo)


@router.callback_query(ClientCB.filter(F.action == "note"))
async def cb_client_note_ask(callback: CallbackQuery, callback_data: ClientCB, state: FSMContext) -> None:
    assert callback.message is not None
    await state.update_data(cli_id=callback_data.id, cli_back=callback_data.arg or "all_0")
    await state.set_state(ClientFormFSM.edit_note)
    await safe_edit_text(
        callback.message,
        "📝 Введите заметку о клиенте (предпочтения, аллергии, уровень знаний):",
        reply_markup=cancel_fsm_kb(ClientCB(action="view", id=callback_data.id, arg=callback_data.arg or "all_0").pack()),
    )
    await callback.answer()


@router.message(ClientFormFSM.edit_note)
async def msg_client_note_save(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    await state.clear()
    if master:
        await repo.update_client_notes(data["cli_id"], master.id, (message.text or "")[:500])
        await _render_client_card(
            message,
            master=master,
            client_id=data["cli_id"],
            back_arg=data["cli_back"],
            repo=repo,
        )


@router.callback_query(ClientCB.filter(F.action == "tags"))
async def cb_client_tags_ask(
    callback: CallbackQuery,
    callback_data: ClientCB,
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
    if not plan_guard.can_use_tags(master):
        await callback.answer("Теги клиентов (например VIP) доступны в Pro", show_alert=True)
        return
    await state.update_data(cli_id=callback_data.id, cli_back=callback_data.arg or "all_0")
    await state.set_state(ClientFormFSM.edit_tags)
    await safe_edit_text(
        callback.message,
        "🏷 Введите теги через запятую (например: <code>VIP, Постоянный</code> или <code>-</code> чтобы очистить):",
        reply_markup=cancel_fsm_kb(ClientCB(action="view", id=callback_data.id, arg=callback_data.arg or "all_0").pack()),
    )
    await callback.answer()


@router.message(ClientFormFSM.edit_tags)
async def msg_client_tags_save(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    await state.clear()
    raw = (message.text or "").strip()
    tags = "" if raw == "-" else raw[:120]
    if master:
        await repo.update_client_tags(data["cli_id"], master.id, tags)
        await _render_client_card(
            message,
            master=master,
            client_id=data["cli_id"],
            back_arg=data["cli_back"],
            repo=repo,
        )


@router.callback_query(ClientCB.filter(F.action == "edit_p"))
async def cb_client_phone_ask(callback: CallbackQuery, callback_data: ClientCB, state: FSMContext) -> None:
    assert callback.message is not None
    await state.update_data(cli_id=callback_data.id, cli_back=callback_data.arg or "all_0")
    await state.set_state(ClientFormFSM.edit_phone)
    await safe_edit_text(
        callback.message,
        "📞 Введите новый номер телефона клиента:",
        reply_markup=cancel_fsm_kb(ClientCB(action="view", id=callback_data.id, arg=callback_data.arg or "all_0").pack()),
    )
    await callback.answer()


@router.message(ClientFormFSM.edit_phone)
async def msg_client_phone_save(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    await state.clear()
    if master:
        await repo.update_client_contact(data["cli_id"], master.id, phone=(message.text or "")[:30])
        await _render_client_card(
            message,
            master=master,
            client_id=data["cli_id"],
            back_arg=data["cli_back"],
            repo=repo,
        )


@router.callback_query(ClientCB.filter(F.action == "hist"))
async def cb_client_history(callback: CallbackQuery, callback_data: ClientCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    appts = await repo.list_master_appointments(
        master.id,
        client_id=callback_data.id,
        descending=True,
        limit=12,
    )
    if not appts:
        text = "📜 История визитов пока пуста."
    else:
        rows = []
        for d in appts:
            a = d.appointment
            dt_str = format_local_dt(a.start_utc, master.timezone)
            st = STATUS_LABELS.get(a.status, a.status)
            rows.append(f"• {dt_str} — <b>{esc(a.service_name)}</b> ({a.price} ₽) · {st}")
        text = "📜 <b>Последние визиты клиента:</b>\n\n" + "\n".join(rows)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="◀️ К карточке клиента",
                    callback_data=ClientCB(action="view", id=callback_data.id, arg=callback_data.arg or "all_0").pack(),
                )
            ]
        ]
    )
    await safe_edit_text(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(ClientCB.filter(F.action == "book"))
async def cb_client_quick_book(callback: CallbackQuery, callback_data: ClientCB, state: FSMContext, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await start_manual_booking_for_client(
        callback,
        master=master,
        client_id=callback_data.id,
        state=state,
        repo=repo,
    )
    await callback.answer()
