"""Master services CRUD with Freemium limit enforcement."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.db.models import Master
from bot.db.repository import CRMRepository
from bot.handlers.helpers import send_master_link_with_qr
from bot.keyboards.callbacks import ServiceCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import service_detail_kb, services_list_kb
from bot.services.freemium import PlanGuard, is_pro
from bot.services.moderation import check_text, sanitize_text
from bot.services.notifications import esc, safe_edit_text
from bot.states.forms import ServiceFormFSM

router = Router(name="master_services")


async def _show_services_list(
    target: CallbackQuery | Message,
    master: Master,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    services = await repo.list_services(master.id)
    active_cnt = sum(1 for s in services if s.is_active)
    lim_txt = "безлимит (Pro)" if is_pro(master) else f"{active_cnt}/5 (Free)"
    text = (
        f"💼 <b>Ваши услуги</b> · Активных: <b>{lim_txt}</b>\n\n"
        f"Нажмите на услугу для редактирования или добавьте новую:"
    )
    kb = services_list_kb(services)
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.callback_query(ServiceCB.filter(F.action == "list"))
async def cb_services_list(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    await _show_services_list(callback, master, repo, plan_guard)
    await callback.answer()


@router.callback_query(ServiceCB.filter(F.action == "view"))
async def cb_service_view(callback: CallbackQuery, callback_data: ServiceCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    svc = await repo.get_service(callback_data.id, master.id)
    if svc is None:
        await callback.answer("Услуга не найдена", show_alert=True)
        return
    status_txt = "✅ Активна (видна клиентам)" if svc.is_active else "⏸ Скрыта"
    text = (
        f"💼 <b>{esc(svc.name)}</b>\n\n"
        f"💰 <b>Цена:</b> {svc.price} ₽\n"
        f"⏱ <b>Длительность:</b> {svc.duration_min} мин\n"
        f"📍 <b>Статус:</b> {status_txt}"
    )
    await safe_edit_text(callback.message, text, reply_markup=service_detail_kb(svc))
    await callback.answer()


@router.callback_query(ServiceCB.filter(F.action == "qr"))
async def cb_service_qr(
    callback: CallbackQuery,
    callback_data: ServiceCB,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    svc = await repo.get_service(callback_data.id, master.id)
    if svc is None:
        await callback.answer("Услуга не найдена", show_alert=True)
        return
    await send_master_link_with_qr(
        callback.message,
        master=master,
        repo=repo,
        settings=settings,
        service_id=svc.id,
    )
    await callback.answer()


@router.callback_query(ServiceCB.filter(F.action == "add"))
async def cb_service_add(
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

    gate = await plan_guard.can_add_service(master)
    if not gate.allowed:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")],
                [InlineKeyboardButton(text="◀️ К услугам", callback_data="svc:list:0")],
            ]
        )
        await safe_edit_text(callback.message, f"🔒 {gate.reason}", reply_markup=kb)
        await callback.answer()
        return

    await state.set_state(ServiceFormFSM.add_name)
    await safe_edit_text(
        callback.message,
        "➕ <b>Новая услуга (1/3)</b>\nВведите название услуги:",
        reply_markup=cancel_fsm_kb("svc:list:0"),
    )
    await callback.answer()


@router.message(ServiceFormFSM.add_name)
async def msg_service_add_name(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    name = sanitize_text(message.text, max_len=80)
    if len(name) < 2 or len(name) > 80:
        await message.answer("Название должно быть от 2 до 80 символов:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master and master.is_banned:
        await state.clear()
        await message.answer("⛔ Ваш профиль специалиста ограничен модерацией.")
        return
    mod = check_text(name, field_label="Название услуги", allow_links=False)
    if not mod.allowed:
        await repo.log_moderation_event(
            message.from_user.id, master_id=master.id if master else None,
            source="bot_service", field_name="Название услуги", category=mod.category, snippet=mod.matched,
        )
        await message.answer(f"⚠️ {esc(mod.reason)}. Введите другое название:")
        return
    await state.update_data(name=name)
    await state.set_state(ServiceFormFSM.add_duration)
    await message.answer(
        "➕ <b>Новая услуга (2/3)</b>\nВведите длительность в минутах (например: <code>60</code>):",
        reply_markup=cancel_fsm_kb("svc:list:0"),
    )


@router.message(ServiceFormFSM.add_duration)
async def msg_service_add_duration(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or not (10 <= int(raw) <= 600):
        await message.answer("Введите число минут от 10 до 600:")
        return
    await state.update_data(duration_min=int(raw))
    await state.set_state(ServiceFormFSM.add_price)
    await message.answer(
        "➕ <b>Новая услуга (3/3)</b>\nВведите стоимость в рублях (например: <code>2000</code>):",
        reply_markup=cancel_fsm_kb("svc:list:0"),
    )


@router.message(ServiceFormFSM.add_price)
async def msg_service_add_price(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert message.from_user is not None
    raw = (message.text or "").strip()
    if not raw.isdigit() or not (0 <= int(raw) <= 1_000_000):
        await message.answer("Введите корректную цену (целое число от 0):")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        await state.clear()
        return

    gate = await plan_guard.can_add_service(master)
    if not gate.allowed:
        await state.clear()
        await message.answer(f"🔒 {gate.reason}")
        return

    data = await state.get_data()
    await repo.create_service(
        master.id,
        name=data["name"],
        duration_min=data["duration_min"],
        price=int(raw),
    )
    await state.clear()
    await message.answer("✅ Услуга добавлена!")
    await _show_services_list(message, master, repo, plan_guard)


@router.callback_query(ServiceCB.filter(F.action == "toggle"))
async def cb_service_toggle(
    callback: CallbackQuery,
    callback_data: ServiceCB,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    svc = await repo.get_service(callback_data.id, master.id)
    if svc is None:
        await callback.answer("Не найдено", show_alert=True)
        return
    if not svc.is_active:
        gate = await plan_guard.can_add_service(master)
        if not gate.allowed:
            await callback.answer(gate.reason, show_alert=True)
            return
    updated = await repo.toggle_service(svc.id, master.id)
    assert updated is not None
    await cb_service_view(callback, ServiceCB(action="view", id=updated.id), repo)


@router.callback_query(ServiceCB.filter(F.action == "del"))
async def cb_service_delete(
    callback: CallbackQuery,
    callback_data: ServiceCB,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    deleted = await repo.delete_service(callback_data.id, master.id)
    await callback.answer("Услуга удалена" if deleted else "Услуга скрыта (по ней уже были записи)")
    await _show_services_list(callback, master, repo, plan_guard)


@router.callback_query(ServiceCB.filter(F.action.in_({"edit_n", "edit_p", "edit_d"})))
async def cb_service_edit_start(callback: CallbackQuery, callback_data: ServiceCB, state: FSMContext) -> None:
    assert callback.message is not None
    await state.update_data(edit_service_id=callback_data.id)
    if callback_data.action == "edit_n":
        await state.set_state(ServiceFormFSM.edit_name)
        prompt = "✏️ Введите новое название услуги:"
    elif callback_data.action == "edit_p":
        await state.set_state(ServiceFormFSM.edit_price)
        prompt = "💰 Введите новую цену (в рублях):"
    else:
        await state.set_state(ServiceFormFSM.edit_duration)
        prompt = "⏱ Введите новую длительность (в минутах):"
    await safe_edit_text(callback.message, prompt, reply_markup=cancel_fsm_kb(f"svc:view:{callback_data.id}"))
    await callback.answer()


@router.message(ServiceFormFSM.edit_name)
async def msg_service_edit_name(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    val = sanitize_text(message.text, max_len=80)
    if len(val) < 2 or len(val) > 80:
        await message.answer("Название должно быть от 2 до 80 символов:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    if master:
        if master.is_banned:
            await state.clear()
            await message.answer("⛔ Ваш профиль специалиста ограничен модерацией.")
            return
        mod = check_text(val, field_label="Название услуги", allow_links=False)
        if not mod.allowed:
            await repo.log_moderation_event(
                message.from_user.id, master_id=master.id,
                source="bot_service", field_name="Название услуги", category=mod.category, snippet=mod.matched,
            )
            await message.answer(f"⚠️ {esc(mod.reason)}. Введите другое название:")
            return
        svc = await repo.update_service(data["edit_service_id"], master.id, name=val)
        await state.clear()
        if svc:
            await message.answer("✅ Название обновлено.", reply_markup=service_detail_kb(svc))


@router.message(ServiceFormFSM.edit_price)
async def msg_service_edit_price(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 0:
        await message.answer("Введите целое число >= 0:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    if master:
        svc = await repo.update_service(data["edit_service_id"], master.id, price=int(raw))
        await state.clear()
        if svc:
            await message.answer("✅ Цена обновлена.", reply_markup=service_detail_kb(svc))


@router.message(ServiceFormFSM.edit_duration)
async def msg_service_edit_duration(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    raw = (message.text or "").strip()
    if not raw.isdigit() or not (10 <= int(raw) <= 600):
        await message.answer("Введите число минут от 10 до 600:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    if master:
        svc = await repo.update_service(data["edit_service_id"], master.id, duration_min=int(raw))
        await state.clear()
        if svc:
            await message.answer("✅ Длительность обновлена.", reply_markup=service_detail_kb(svc))
