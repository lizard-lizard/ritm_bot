"""Pro-only client broadcast feature with segment targeting and throttling."""

from __future__ import annotations

import asyncio
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.db.repository import CRMRepository
from bot.handlers.helpers import build_master_booking_link, render_master_dashboard
from bot.keyboards.callbacks import BroadcastCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import broadcast_confirm_kb, broadcast_segment_kb
from bot.services.freemium import PlanGuard
from bot.services.moderation import check_text, sanitize_text
from bot.services.notifications import esc, safe_edit_text, safe_send_message
from bot.states.forms import BroadcastFSM

router = Router(name="master_broadcast")


async def _get_recipients(repo: CRMRepository, master_id: int, seg: str):
    items = await repo.list_clients(master_id, filter_mode=seg)
    return [i.client for i in items if i.client.tg_user_id is not None]


@router.callback_query(BroadcastCB.filter(F.action == "menu"))
async def cb_broadcast_menu(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    if master.is_banned:
        await callback.answer("Профиль ограничен модерацией", show_alert=True)
        return
    if not plan_guard.can_broadcast(master):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")],
                [InlineKeyboardButton(text="◀️ В кабинет", callback_data="nav:master:")],
            ]
        )
        await safe_edit_text(
            callback.message,
            "🔒 <b>Рассылка по клиентам доступна в тарифе Pro</b>\n\n"
            "Напоминайте о свободных окошках, акциях и возвращайте «спящих» клиентов в пару кликов.",
            reply_markup=kb,
        )
        await callback.answer()
        return

    await safe_edit_text(
        callback.message,
        "📣 <b>Рассылка клиентам</b>\nВыберите сегмент получателей (отправляется клиентам, которые запускали бота):",
        reply_markup=broadcast_segment_kb(),
    )
    await callback.answer()


@router.callback_query(BroadcastCB.filter(F.action == "seg"))
async def cb_broadcast_pick_segment(
    callback: CallbackQuery,
    callback_data: BroadcastCB,
    state: FSMContext,
    repo: CRMRepository,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    recipients = await _get_recipients(repo, master.id, callback_data.seg)
    if not recipients:
        await callback.answer("В этом сегменте нет клиентов с Telegram", show_alert=True)
        return
    await state.update_data(bc_seg=callback_data.seg, bc_count=len(recipients))
    await state.set_state(BroadcastFSM.compose_text)
    await safe_edit_text(
        callback.message,
        f"📣 Получателей в сегменте: <b>{len(recipients)}</b>\n\n"
        f"Отправьте текст сообщения для рассылки (до 1500 символов). В конце автоматически добавится кнопка/ссылка на запись к вам:",
        reply_markup=cancel_fsm_kb("bc:menu:"),
    )
    await callback.answer()


@router.message(BroadcastFSM.compose_text)
async def msg_broadcast_preview(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    text = sanitize_text(message.text, max_len=1500, multiline=True)
    if len(text) < 3 or len(text) > 1500:
        await message.answer("Текст должен быть от 3 до 1500 символов:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master and master.is_banned:
        await state.clear()
        await message.answer("⛔ Ваш профиль специалиста ограничен модерацией.")
        return
    mod = check_text(text, field_label="Текст рассылки", allow_links=True)
    if not mod.allowed:
        await repo.log_moderation_event(
            message.from_user.id, master_id=master.id if master else None,
            source="bot_broadcast", field_name="Текст рассылки", category=mod.category, snippet=mod.matched,
        )
        await message.answer(f"⚠️ {esc(mod.reason)}. Исправьте текст и отправьте заново:")
        return
    data = await state.get_data()
    await state.update_data(bc_text=text)
    await state.set_state(None)
    await message.answer(
        f"👀 <b>Предпросмотр рассылки</b> (получателей: {data['bc_count']}):\n\n"
        f"<blockquote>{esc(text)}</blockquote>\n\n"
        f"Подтвердить отправку?",
        reply_markup=broadcast_confirm_kb(data["bc_seg"]),
    )


@router.callback_query(BroadcastCB.filter(F.action == "cancel"))
async def cb_broadcast_cancel(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master:
        await render_master_dashboard(callback, master=master, repo=repo, plan_guard=plan_guard)
    await callback.answer("Отменено")


@router.callback_query(BroadcastCB.filter(F.action == "send"))
async def cb_broadcast_send(
    callback: CallbackQuery,
    callback_data: BroadcastCB,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    data = await state.get_data()
    await state.clear()
    if master is None or not plan_guard.can_broadcast(master) or "bc_text" not in data:
        await callback.answer("Не удалось запустить рассылку", show_alert=True)
        return

    recipients = await _get_recipients(repo, master.id, callback_data.seg or data["bc_seg"])
    link = await build_master_booking_link(callback.bot, master)
    payload_text = (
        f"💌 <b>Сообщение от {esc(master.display_name)}</b> ({esc(master.business_title)})\n\n"
        f"{esc(data['bc_text'])}\n\n"
        f"👉 <a href=\"{link}\">Записаться онлайн</a>"
    )
    await safe_edit_text(callback.message, f"⏳ Отправляем рассылку ({len(recipients)} чел.)...")
    await callback.answer()

    sent = 0
    failed = 0
    for client in recipients:
        assert client.tg_user_id is not None
        ok = await safe_send_message(callback.bot, client.tg_user_id, payload_text)
        if ok:
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="◀️ В кабинет", callback_data="nav:master:")]]
    )
    await safe_edit_text(
        callback.message,
        f"✅ <b>Рассылка завершена!</b>\n\n"
        f"📬 Доставлено: <b>{sent}</b>\n"
        f"⚠️ Не доставлено (бот заблокирован): <b>{failed}</b>",
        reply_markup=kb,
    )
