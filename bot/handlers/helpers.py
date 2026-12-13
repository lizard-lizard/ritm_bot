"""Shared handler rendering and lookup helpers."""

from __future__ import annotations

from datetime import timedelta
from aiogram import Bot
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.db.models import Master
from bot.db.repository import CRMRepository, utc_now
from bot.keyboards.client_kb import client_master_card_kb
from bot.keyboards.master_kb import master_dashboard_kb
from bot.services.freemium import PlanGuard, is_pro, pro_until_str
from bot.services.notifications import esc, safe_edit_text
from bot.services.slots import day_bounds_utc, get_zone


async def render_master_dashboard(
    target: Message | CallbackQuery,
    *,
    master: Master,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings | None = None,
    edit: bool = False,
) -> None:
    """Render the main Master CRM dashboard."""
    now_dt = utc_now()
    local_today = now_dt.astimezone(get_zone(master.timezone)).date()
    day_start, day_end = day_bounds_utc(local_today, master.timezone)
    today_appts = await repo.list_master_appointments(
        master.id,
        start_from_utc=day_start,
        start_to_utc=day_end,
        statuses=("pending", "confirmed", "completed"),
    )
    pending_appts = await repo.list_master_appointments(
        master.id,
        start_from_utc=now_dt - timedelta(days=1),
        statuses=("pending",),
    )
    usage = await plan_guard.get_usage_summary(master, now_dt)
    pro_active = is_pro(master, now_dt)
    plan_badge = f"💎 Pro (до {pro_until_str(master)})" if pro_active else "🆓 Free"

    svc_cur, svc_lim = usage["services"]
    cli_cur, cli_lim = usage["clients"]
    bk_cur, bk_lim = usage["bookings"]
    limits_line = (
        f"Услуги: <b>{svc_cur}</b> · Клиенты: <b>{cli_cur}</b> · Записи/мес: <b>{bk_cur}</b>"
        if pro_active
        else f"Услуги: <b>{svc_cur}/{svc_lim}</b> · Клиенты: <b>{cli_cur} (∞)</b> · Записи/мес: <b>{bk_cur} (∞)</b>"
    )

    text = (
        f"💼 <b>Кабинет мастера: {esc(master.display_name)}</b>\n"
        f"🏷 {esc(master.business_title)} · {plan_badge}\n\n"
        f"📅 Записей на сегодня: <b>{len(today_appts)}</b>\n"
        f"⏳ Ждут подтверждения: <b>{len(pending_appts)}</b>\n"
        f"📊 {limits_line}"
    )
    kb = master_dashboard_kb(pro_active, webapp_url=settings.webapp_url if settings else "")
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, text, reply_markup=kb)
    elif edit:
        await safe_edit_text(target, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


async def render_client_master_card(
    target: Message | CallbackQuery,
    *,
    master: Master,
    viewer_tg_id: int,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings | None = None,
    edit: bool = False,
    highlight_service_id: int | None = None,
) -> None:
    """Render public booking card of a master for a client."""
    services = await repo.list_services(master.id, active_only=True)
    own_master = await repo.get_master_by_tg_id(viewer_tg_id)
    show_master_return = own_master is not None
    highlighted = next((s for s in services if s.id == highlight_service_id), None) if highlight_service_id else None

    lines = [
        f"✨ <b>{esc(master.display_name)}</b>",
        f"🏷 {esc(master.business_title)}",
    ]
    if master.bio:
        lines.append(f"\n{esc(master.bio)}")
    if highlighted is not None:
        lines.append(
            f"\n💼 <b>Выбранная услуга:</b> {esc(highlighted.name)} — "
            f"{highlighted.price} ₽ ({highlighted.duration_min} мин)"
        )
    if services:
        lines.append("\n👇 <b>Выберите услугу для онлайн-записи:</b>")
    else:
        lines.append("\n⚠️ Мастер ещё не добавил активные услуги.")

    if plan_guard.show_branding(master):
        lines.append("\n<i>Онлайн-запись работает на Ритм</i>")

    text = "\n".join(lines)
    kb = client_master_card_kb(
        master.id,
        services,
        show_master_return,
        webapp_url=settings.webapp_url if settings else "",
        master_slug=master.slug,
        service_id=highlighted.id if highlighted else None,
    )
    if isinstance(target, CallbackQuery):
        assert target.message is not None
        await safe_edit_text(target.message, text, reply_markup=kb)
    elif edit:
        await safe_edit_text(target, text, reply_markup=kb)
    else:
        await target.answer(text, reply_markup=kb)


async def build_master_booking_link(bot: Bot, master: Master, service_id: int | None = None) -> str:
    """Build Telegram deep link for client self-booking (whole profile or specific service)."""
    me = await bot.get_me()
    start_arg = f"m_{master.slug}__s_{service_id}" if service_id else f"m_{master.slug}"
    return f"https://t.me/{me.username}?start={start_arg}"
