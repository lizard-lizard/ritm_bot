"""Master dashboard navigation, profile settings, and booking link sharing."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.db.repository import CRMRepository
from bot.handlers.helpers import render_master_dashboard, send_master_link_with_qr
from bot.keyboards.callbacks import NavCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import master_settings_kb, timezone_picker_kb
from bot.services.freemium import PlanGuard
from bot.services.moderation import check_text, sanitize_text
from bot.services.notifications import esc, safe_edit_text
from bot.services.qr_service import is_link_request_text
from bot.states.forms import ProfileEditFSM

router = Router(name="master_menu")


@router.callback_query(NavCB.filter(F.action == "master"), StateFilter("*"))
async def cb_master_dashboard(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer("Сначала создайте профиль мастера", show_alert=True)
        return
    await render_master_dashboard(callback, master=master, repo=repo, plan_guard=plan_guard, settings=settings)
    await callback.answer()


@router.message(Command("link", "qr"), StateFilter("*"))
async def cmd_booking_link(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    await state.clear()
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        await message.answer("Сначала создайте профиль специалиста через /start, чтобы получить ссылку и QR-код.")
        return
    await send_master_link_with_qr(message, master=master, repo=repo, settings=settings)


@router.message(StateFilter(None), F.text.func(is_link_request_text))
async def msg_booking_link_request(
    message: Message,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        await message.answer("Сначала создайте профиль специалиста через /start, чтобы получить ссылку и QR-код.")
        return
    await send_master_link_with_qr(message, master=master, repo=repo, settings=settings)


@router.callback_query(NavCB.filter(F.action == "link"), StateFilter("*"))
async def cb_booking_link(
    callback: CallbackQuery,
    callback_data: NavCB,
    state: FSMContext,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer("Сначала создайте профиль мастера", show_alert=True)
        return
    extra = (callback_data.extra or "").strip()
    service_id = int(extra) if extra.isdigit() and int(extra) > 0 else None
    await send_master_link_with_qr(
        callback.message,
        master=master,
        repo=repo,
        settings=settings,
        service_id=service_id,
    )
    await callback.answer()


async def _render_settings(callback: CallbackQuery, master) -> None:
    assert callback.message is not None
    text = (
        f"⚙️ <b>Настройки профиля</b>\n\n"
        f"👤 <b>Имя:</b> {esc(master.display_name)}\n"
        f"🏷 <b>Специализация:</b> {esc(master.business_title)}\n"
        f"📝 <b>Описание:</b> {esc(master.bio) or '—'}\n"
        f"🌍 <b>Часовой пояс:</b> <code>{esc(master.timezone)}</code>\n"
        f"⏱ <b>Шаг сетки слотов:</b> {master.slot_step_min} мин\n"
        f"☕ <b>Перерыв между записями:</b> {master.buffer_min} мин\n"
        f"📋 <b>Подтверждение записей:</b> {'автоматически' if master.auto_confirm else 'вручную мастером'}"
    )
    await safe_edit_text(callback.message, text, reply_markup=master_settings_kb(master))


@router.callback_query(NavCB.filter(F.action == "settings"))
async def cb_settings(callback: CallbackQuery, state: FSMContext, repo: CRMRepository) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await _render_settings(callback, master)
    await callback.answer()


@router.callback_query(NavCB.filter(F.action == "tog_auto"))
async def cb_toggle_auto_confirm(callback: CallbackQuery, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    updated = await repo.update_master_settings(master.id, auto_confirm=not master.auto_confirm)
    assert updated is not None
    await _render_settings(callback, updated)
    await callback.answer("Сохранено")


@router.callback_query(NavCB.filter(F.action == "cyc_step"))
async def cb_cycle_step(callback: CallbackQuery, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    steps = [15, 30, 45, 60]
    next_step = steps[(steps.index(master.slot_step_min) + 1) % len(steps)] if master.slot_step_min in steps else 30
    updated = await repo.update_master_settings(master.id, slot_step_min=next_step)
    assert updated is not None
    await _render_settings(callback, updated)
    await callback.answer(f"Шаг слотов: {next_step} мин")


@router.callback_query(NavCB.filter(F.action == "cyc_buf"))
async def cb_cycle_buffer(callback: CallbackQuery, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    bufs = [0, 10, 15, 30]
    next_buf = bufs[(bufs.index(master.buffer_min) + 1) % len(bufs)] if master.buffer_min in bufs else 15
    updated = await repo.update_master_settings(master.id, buffer_min=next_buf)
    assert updated is not None
    await _render_settings(callback, updated)
    await callback.answer(f"Перерыв между записями: {next_buf} мин")


@router.callback_query(NavCB.filter(F.action == "set_tz"))
async def cb_set_tz(callback: CallbackQuery) -> None:
    assert callback.message is not None
    await safe_edit_text(
        callback.message,
        "🌍 Выберите ваш часовой пояс:",
        reply_markup=timezone_picker_kb(),
    )
    await callback.answer()


@router.callback_query(NavCB.filter(F.action == "pick_tz"))
async def cb_pick_tz(callback: CallbackQuery, callback_data: NavCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    updated = await repo.update_master_profile(master.id, timezone_name=callback_data.extra)
    assert updated is not None
    await _render_settings(callback, updated)
    await callback.answer("Часовой пояс обновлён")


@router.callback_query(NavCB.filter(F.action == "set_name"))
async def cb_ask_name(callback: CallbackQuery, state: FSMContext) -> None:
    assert callback.message is not None
    await state.set_state(ProfileEditFSM.display_name)
    await safe_edit_text(
        callback.message,
        "✏️ Введите новое имя мастера:",
        reply_markup=cancel_fsm_kb("nav:settings:"),
    )
    await callback.answer()


@router.message(ProfileEditFSM.display_name)
async def msg_save_name(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        return
    if master.is_banned:
        await state.clear()
        await message.answer("⛔ Ваш профиль специалиста ограничен модерацией.")
        return
    val = sanitize_text(message.text, max_len=60)
    if len(val) < 2 or len(val) > 60:
        await message.answer("Имя должно быть от 2 до 60 символов:")
        return
    mod = check_text(val, field_label="Имя мастера", allow_links=False)
    if not mod.allowed:
        await repo.log_moderation_event(
            message.from_user.id, master_id=master.id, source="bot_profile", field_name="Имя мастера",
            category=mod.category, snippet=mod.matched,
        )
        await message.answer(f"⚠️ {esc(mod.reason)}. Попробуйте ещё раз:")
        return
    updated = await repo.update_master_profile(master.id, display_name=val)
    await state.clear()
    await message.answer("✅ Имя обновлено.", reply_markup=master_settings_kb(updated))


@router.callback_query(NavCB.filter(F.action == "set_title"))
async def cb_ask_title(callback: CallbackQuery, state: FSMContext) -> None:
    assert callback.message is not None
    await state.set_state(ProfileEditFSM.business_title)
    await safe_edit_text(
        callback.message,
        "🏷 Введите новую специализацию (например: <i>Мастер маникюра</i> или <i>Репетитор по математике</i>):",
        reply_markup=cancel_fsm_kb("nav:settings:"),
    )
    await callback.answer()


@router.message(ProfileEditFSM.business_title)
async def msg_save_title(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        return
    if master.is_banned:
        await state.clear()
        await message.answer("⛔ Ваш профиль специалиста ограничен модерацией.")
        return
    val = sanitize_text(message.text, max_len=80)
    if len(val) < 2 or len(val) > 80:
        await message.answer("Специализация должна быть от 2 до 80 символов:")
        return
    mod = check_text(val, field_label="Специализация", allow_links=False)
    if not mod.allowed:
        await repo.log_moderation_event(
            message.from_user.id, master_id=master.id, source="bot_profile", field_name="Специализация",
            category=mod.category, snippet=mod.matched,
        )
        await message.answer(f"⚠️ {esc(mod.reason)}. Попробуйте ещё раз:")
        return
    updated = await repo.update_master_profile(master.id, business_title=val)
    await state.clear()
    await message.answer("✅ Специализация обновлена.", reply_markup=master_settings_kb(updated))


@router.callback_query(NavCB.filter(F.action == "set_bio"))
async def cb_ask_bio(callback: CallbackQuery, state: FSMContext) -> None:
    assert callback.message is not None
    await state.set_state(ProfileEditFSM.bio)
    await safe_edit_text(
        callback.message,
        "📝 Введите описание профиля / адрес приёма / ссылки (до 400 символов):",
        reply_markup=cancel_fsm_kb("nav:settings:"),
    )
    await callback.answer()


@router.message(ProfileEditFSM.bio)
async def msg_save_bio(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        return
    if master.is_banned:
        await state.clear()
        await message.answer("⛔ Ваш профиль специалиста ограничен модерацией.")
        return
    val = sanitize_text(message.text, max_len=400, multiline=True)
    mod = check_text(val, field_label="Описание", allow_links=True)
    if not mod.allowed:
        await repo.log_moderation_event(
            message.from_user.id, master_id=master.id, source="bot_profile", field_name="Описание",
            category=mod.category, snippet=mod.matched,
        )
        await message.answer(f"⚠️ {esc(mod.reason)}. Попробуйте ещё раз:")
        return
    updated = await repo.update_master_profile(master.id, bio=val)
    await state.clear()
    await message.answer("✅ Описание обновлено.", reply_markup=master_settings_kb(updated))
