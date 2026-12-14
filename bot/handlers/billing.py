"""Freemium plan overview, 14-day trial, Telegram Stars & card payments, promo codes, admin grant."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from bot.config import Settings
from bot.db.models import Master
from bot.db.repository import CRMRepository
from bot.keyboards.callbacks import ProCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import pro_menu_kb
from bot.services.freemium import (
    FREE_MAX_CLIENTS,
    FREE_MAX_MONTHLY_BOOKINGS,
    FREE_MAX_SERVICES,
    PlanGuard,
    is_pro,
    pro_until_str,
)
from bot.services.moderation import REPORT_REASONS, sanitize_text
from bot.services.notifications import esc, safe_edit_text, safe_send_message
from bot.states.forms import PromoFSM

router = Router(name="billing")


async def _render_pro_screen(
    target: CallbackQuery | Message,
    *,
    master: Master,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    pro_active = is_pro(master)
    usage = await plan_guard.get_usage_summary(master)
    svc_c, svc_l = usage["services"]
    cli_c, cli_l = usage["clients"]
    bk_c, bk_l = usage["bookings"]

    status_line = (
        f"💎 <b>Ваш тариф: Pro</b> (активен до <b>{pro_until_str(master)}</b>)"
        if pro_active
        else "🆓 <b>Ваш тариф: Free</b>"
    )
    usage_line = (
        f"• Услуги: <b>{svc_c}</b> / {'∞' if svc_l is None else svc_l}\n"
        f"• Клиенты: <b>{cli_c}</b> / {'∞' if cli_l is None else cli_l}\n"
        f"• Записи в этом месяце: <b>{bk_c}</b> / {'∞' if bk_l is None else bk_l}"
    )

    text = (
        f"{status_line}\n\n"
        f"📊 <b>Текущее использование:</b>\n{usage_line}\n\n"
        f"<b>Сравнение тарифов:</b>\n"
        f"🆓 <b>Free (0 ₽):</b> безлимит клиентов и записей, до {FREE_MAX_SERVICES} услуг, "
        f"напоминание за 24ч, базовая сводка.\n\n"
        f"💎 <b>Pro ({settings.pro_price_stars} ⭐ / {settings.pro_duration_days} дн.):</b>\n"
        f"✅ Безлимит услуг (свыше {FREE_MAX_SERVICES})\n"
        f"✅ Напоминания за 24ч <b>+ за 2ч</b> (меньше неявок)\n"
        f"✅ Утренняя сводка расписания мастеру\n"
        f"✅ Теги клиентов (VIP) и фильтр «Спящие»\n"
        f"✅ Полная аналитика + выгрузка в Excel (CSV)\n"
        f"✅ Массовые рассылки по клиентской базе\n"
        f"✅ Карточка записи без брендинга бота"
    )
    kb = pro_menu_kb(
        is_pro_active=pro_active,
        trial_available=not master.trial_used,
        stars_price=settings.pro_price_stars,
        rub_price=settings.pro_price_rub,
        has_provider_token=bool(settings.payment_provider_token),
    )
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.message(Command("pro"))
async def cmd_pro(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    await state.clear()
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is None:
        await message.answer("Тариф Pro предназначен для мастеров и репетиторов. Нажмите /start, чтобы создать свою CRM.")
        return
    await _render_pro_screen(message, master=master, plan_guard=plan_guard, settings=settings)


@router.callback_query(ProCB.filter(F.action == "menu"), StateFilter("*"))
async def cb_pro_menu(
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
    await _render_pro_screen(callback, master=master, plan_guard=plan_guard, settings=settings)
    await callback.answer()


@router.callback_query(ProCB.filter(F.action == "trial"))
async def cb_pro_trial(
    callback: CallbackQuery,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    ok, msg_txt, updated = await plan_guard.activate_trial(master)
    await callback.answer(msg_txt, show_alert=not ok)
    await _render_pro_screen(callback, master=updated, plan_guard=plan_guard, settings=settings)


@router.callback_query(ProCB.filter(F.action == "promo"))
async def cb_pro_promo_ask(callback: CallbackQuery, state: FSMContext) -> None:
    assert callback.message is not None
    await state.set_state(PromoFSM.enter_code)
    await safe_edit_text(
        callback.message,
        "🎟 Введите промокод для активации или продления Pro (например: <code>STARTPRO</code>):",
        reply_markup=cancel_fsm_kb("pro:menu"),
    )
    await callback.answer()


@router.message(PromoFSM.enter_code)
async def msg_pro_promo_redeem(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    await state.clear()
    if master is None:
        return
    ok, msg_txt, updated = await plan_guard.redeem_promo_code(master, message.text or "")
    await message.answer(("✅ " if ok else "❌ ") + msg_txt)
    await _render_pro_screen(message, master=updated, plan_guard=plan_guard, settings=settings)


@router.callback_query(ProCB.filter(F.action == "stars"))
async def cb_pro_pay_stars(callback: CallbackQuery, repo: CRMRepository, settings: Settings) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    payload = f"pro_stars:{master.id}:{settings.pro_duration_days}"
    await callback.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=f"Ритм Pro на {settings.pro_duration_days} дней",
        description="Безлимитные услуги, клиенты и записи, напоминания за 2ч, утренняя сводка, аналитика, CSV и рассылки.",
        payload=payload,
        provider_token="",  # Empty string required for Telegram Stars (XTR)
        currency="XTR",
        prices=[LabeledPrice(label=f"Pro ({settings.pro_duration_days} дн.)", amount=settings.pro_price_stars)],
    )
    await callback.answer()


@router.callback_query(ProCB.filter(F.action == "rub"))
async def cb_pro_pay_rub(callback: CallbackQuery, repo: CRMRepository, settings: Settings) -> None:
    assert callback.from_user is not None
    if not settings.payment_provider_token:
        await callback.answer("Оплата картой не настроена", show_alert=True)
        return
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    payload = f"pro_rub:{master.id}:{settings.pro_duration_days}"
    await callback.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=f"Ритм Pro на {settings.pro_duration_days} дней",
        description="Безлимитные услуги, клиенты и записи, напоминания за 2ч, утренняя сводка, аналитика, CSV и рассылки.",
        payload=payload,
        provider_token=settings.payment_provider_token,
        currency="RUB",
        prices=[LabeledPrice(label=f"Pro ({settings.pro_duration_days} дн.)", amount=settings.pro_price_rub * 100)],
    )
    await callback.answer()


@router.pre_checkout_query(StateFilter("*"))
async def handle_pre_checkout(pre_checkout: PreCheckoutQuery) -> None:
    """Approve Telegram Stars and card pre-checkout queries."""
    await pre_checkout.answer(ok=True)


@router.message(F.successful_payment, StateFilter("*"))
async def handle_successful_payment(
    message: Message,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    """Grant Pro subscription upon successful Telegram payment."""
    assert message.from_user is not None
    payment = message.successful_payment
    assert payment is not None

    parts = payment.invoice_payload.split(":")
    master_id: int | None = None
    days = settings.pro_duration_days
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        master_id = int(parts[1])
        days = int(parts[2])
    else:
        m = await repo.get_master_by_tg_id(message.from_user.id)
        if m:
            master_id = m.id

    if master_id is None:
        await message.answer("Платёж получен, но профиль мастера не найден. Обратитесь в поддержку.")
        return

    provider = "telegram_stars" if payment.currency == "XTR" else "telegram_card"
    updated = await plan_guard.grant_pro(
        master_id,
        days,
        provider=provider,
        amount=payment.total_amount,
        currency=payment.currency,
        payload=payment.invoice_payload,
        telegram_charge_id=payment.telegram_payment_charge_id,
    )
    await message.answer(
        f"🎉 <b>Оплата прошла успешно!</b>\n"
        f"Тариф <b>Pro</b> активирован до <b>{pro_until_str(updated)}</b>."
    )
    await _render_pro_screen(message, master=updated, plan_guard=plan_guard, settings=settings)


@router.message(Command("grant_pro"))
async def cmd_admin_grant_pro(
    message: Message,
    command: CommandObject,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    """Admin command: /grant_pro <tg_user_id> <days>."""
    assert message.from_user is not None
    if message.from_user.id not in settings.admin_ids:
        return
    args = (command.args or "").split()
    if len(args) != 2 or not args[0].lstrip("-").isdigit() or not args[1].isdigit():
        await message.answer("Использование: <code>/grant_pro &lt;tg_user_id&gt; &lt;days&gt;</code>")
        return

    target_tg_id = int(args[0])
    days = int(args[1])
    master = await repo.get_master_by_tg_id(target_tg_id)
    if master is None:
        await message.answer("Мастер с таким Telegram ID не найден.")
        return

    updated = await plan_guard.grant_pro(
        master.id,
        days,
        provider="admin_grant",
        amount=0,
        currency="ADMIN",
        payload=f"admin:{message.from_user.id}",
    )
    await message.answer(
        f"✅ Выдан Pro на {days} дн. мастеру {esc(updated.display_name)} (до {pro_until_str(updated)})."
    )
    await safe_send_message(
        message.bot,
        updated.tg_user_id,
        f"🎁 Вам выдан тариф <b>Pro</b> на {days} дн. (активен до {pro_until_str(updated)})!",
    )


async def _find_master_by_arg(repo: CRMRepository, ref: str):
    if ref.lstrip("-").isdigit():
        return await repo.get_master_by_tg_id(int(ref), include_archived=True)
    return await repo.get_master_by_slug(ref.strip().lower())


@router.message(Command("ban_master"))
async def cmd_admin_ban_master(
    message: Message,
    command: CommandObject,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    """Admin command: /ban_master <tg_id_or_slug> [причина]."""
    assert message.from_user is not None
    if message.from_user.id not in settings.admin_ids:
        return
    raw_args = (command.args or "").strip()
    if not raw_args:
        await message.answer("Использование: <code>/ban_master &lt;tg_id_или_slug&gt; [причина]</code>")
        return
    parts = raw_args.split(maxsplit=1)
    ref = parts[0]
    reason = sanitize_text(parts[1], max_len=240) if len(parts) > 1 else "Нарушение правил платформы"
    master = await _find_master_by_arg(repo, ref)
    if master is None:
        await message.answer("Мастер не найден.")
        return
    updated = await repo.set_master_ban(master.id, banned=True, reason=reason)
    assert updated is not None
    await repo.log_moderation_event(
        updated.tg_user_id,
        master_id=updated.id,
        source="bot_admin",
        field_name="account",
        category="admin_ban",
        snippet=reason,
        action="banned",
    )
    await message.answer(
        f"⛔ Мастер <b>{esc(updated.display_name)}</b> (/{esc(updated.slug)}) заблокирован.\nПричина: {esc(reason)}"
    )
    await safe_send_message(
        message.bot,
        updated.tg_user_id,
        f"⛔ <b>Ваш профиль специалиста в Ритм ограничен модерацией.</b>\nПричина: {esc(reason)}",
    )


@router.message(Command("unban_master"))
async def cmd_admin_unban_master(
    message: Message,
    command: CommandObject,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    """Admin command: /unban_master <tg_id_or_slug>."""
    assert message.from_user is not None
    if message.from_user.id not in settings.admin_ids:
        return
    ref = (command.args or "").strip()
    if not ref:
        await message.answer("Использование: <code>/unban_master &lt;tg_id_или_slug&gt;</code>")
        return
    master = await _find_master_by_arg(repo, ref)
    if master is None:
        await message.answer("Мастер не найден.")
        return
    updated = await repo.set_master_ban(master.id, banned=False)
    assert updated is not None
    await repo.log_moderation_event(
        updated.tg_user_id,
        master_id=updated.id,
        source="bot_admin",
        field_name="account",
        category="admin_unban",
        snippet="Разблокировка через /unban_master",
        action="unbanned",
    )
    await message.answer(f"✅ Блокировка снята с <b>{esc(updated.display_name)}</b> (/{esc(updated.slug)}).")
    await safe_send_message(
        message.bot,
        updated.tg_user_id,
        "✅ <b>Ограничение с вашего профиля специалиста в Ритм снято.</b>",
    )


@router.message(Command("reports"))
async def cmd_admin_reports(
    message: Message,
    repo: CRMRepository,
    settings: Settings,
) -> None:
    """Admin command: list open moderation reports."""
    assert message.from_user is not None
    if message.from_user.id not in settings.admin_ids:
        return
    reports = await repo.list_reports(status="open", limit=15)
    if not reports:
        await message.answer("✅ Открытых жалоб нет.")
        return
    lines = [f"🚩 <b>Открытые жалобы ({len(reports)}):</b>\n"]
    for rp in reports:
        reason_lbl = REPORT_REASONS.get(str(rp["reason"]), str(rp["reason"]))
        target_lbl = f"отзыв #{rp['target_id']}" if rp["target_type"] == "review" else f"/{rp['master_slug']}"
        snippet_txt = str(rp["review_comment"] or rp["details"])[:90]
        lines.append(
            f"• <b>#{rp['id']}</b> · {esc(target_lbl)} · {esc(reason_lbl)}"
            + (f"\n  «{esc(snippet_txt)}»" if snippet_txt else "")
        )
    lines.append("\nДля обработки откройте сайт аналитики и модерации.")
    await message.answer("\n".join(lines))
