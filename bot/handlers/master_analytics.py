"""Master analytics dashboard (Free summary vs Pro full dashboard + CSV export)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

from bot.db.models import PAYMENT_METHOD_LABELS
from bot.db.repository import CRMRepository
from bot.keyboards.callbacks import AnalyticsCB
from bot.keyboards.master_kb import analytics_kb
from bot.services.analytics import (
    export_appointments_csv,
    export_clients_csv,
    get_basic_stats,
    get_pro_stats,
)
from bot.services.freemium import PlanGuard
from bot.services.notifications import esc, safe_edit_text

router = Router(name="master_analytics")


@router.callback_query(AnalyticsCB.filter(F.action == "view"))
async def cb_analytics_view(
    callback: CallbackQuery,
    callback_data: AnalyticsCB,
    repo: CRMRepository,
    plan_guard: PlanGuard,
) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return

    pro_active = plan_guard.can_use_pro_analytics(master)
    if not pro_active:
        basic = await get_basic_stats(repo, master)
        text = (
            "📊 <b>Аналитика (тариф Free · текущий месяц)</b>\n\n"
            f"📅 Всего записей: <b>{basic.total_bookings}</b>\n"
            f"✅ Завершено визитов: <b>{basic.completed_count}</b>\n"
            f"💰 Выручка: <b>{basic.revenue} ₽</b>\n\n"
            "🔒 <i>В тарифе Pro доступны: средний чек, процент повторных клиентов, "
            "отмены/неявки, топ услуг, разбивка по оплатам и выгрузка в Excel (CSV).</i>"
        )
        await safe_edit_text(callback.message, text, reply_markup=analytics_kb(False, 30))
        await callback.answer()
        return

    days = None if callback_data.days == 0 else callback_data.days
    stats = await get_pro_stats(repo, master, period_days=days)
    lines = [
        f"📊 <b>Pro-аналитика ({stats.period_label})</b>\n",
        f"💰 <b>Выручка:</b> {stats.revenue} ₽",
        f"🧾 <b>Средний чек:</b> {stats.avg_check} ₽",
        f"✅ <b>Завершено визитов:</b> {stats.completed_count} (всего записей: {stats.total_bookings})",
        f"❌ <b>Отмен:</b> {stats.cancelled_count} · 👻 <b>Неявок:</b> {stats.no_show_count} ({stats.no_show_rate_pct}%)",
        f"🔁 <b>Повторные клиенты:</b> {stats.repeat_clients} из {stats.unique_clients} ({stats.repeat_rate_pct}%)",
    ]
    if stats.top_services:
        lines.append("\n🏆 <b>Топ услуг по выручке:</b>")
        for idx, (s_name, cnt, rev) in enumerate(stats.top_services, start=1):
            lines.append(f"{idx}. {esc(s_name)} — {cnt} шт. · <b>{rev} ₽</b>")
    if stats.payment_breakdown:
        lines.append("\n💳 <b>Оплаты по способам:</b>")
        for method, rev in stats.payment_breakdown.items():
            lbl = PAYMENT_METHOD_LABELS.get(method, method)
            lines.append(f"• {lbl}: <b>{rev} ₽</b>")

    await safe_edit_text(callback.message, "\n".join(lines), reply_markup=analytics_kb(True, callback_data.days))
    await callback.answer()


@router.callback_query(AnalyticsCB.filter(F.action == "csv_bk"))
async def cb_export_bookings_csv(callback: CallbackQuery, repo: CRMRepository, plan_guard: PlanGuard) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    if not plan_guard.can_export_csv(master):
        await callback.answer("Экспорт в CSV доступен только в Pro", show_alert=True)
        return
    data = await export_appointments_csv(repo, master)
    doc = BufferedInputFile(data, filename=f"bookings_{master.slug}.csv")
    await callback.message.answer_document(doc, caption="📥 Выгрузка всех записей (CSV, разделитель `;`, UTF-8).")
    await callback.answer()


@router.callback_query(AnalyticsCB.filter(F.action == "csv_cl"))
async def cb_export_clients_csv(callback: CallbackQuery, repo: CRMRepository, plan_guard: PlanGuard) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    if not plan_guard.can_export_csv(master):
        await callback.answer("Экспорт в CSV доступен только в Pro", show_alert=True)
        return
    data = await export_clients_csv(repo, master)
    doc = BufferedInputFile(data, filename=f"clients_{master.slug}.csv")
    await callback.message.answer_document(doc, caption="📥 Выгрузка базы клиентов (CSV, разделитель `;`, UTF-8).")
    await callback.answer()
