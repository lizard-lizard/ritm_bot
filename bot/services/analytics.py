"""Analytics computation and UTF-8-BOM CSV export."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import io

from bot.db.models import PAYMENT_METHOD_LABELS, STATUS_LABELS, Master
from bot.db.repository import CRMRepository, utc_now
from bot.services.slots import month_bounds_utc, utc_to_local


@dataclass(slots=True)
class BasicStats:
    """Free-tier monthly summary."""

    total_bookings: int
    completed_count: int
    revenue: int
    expected_revenue: int = 0


@dataclass(slots=True)
class ProStats:
    """Pro-tier detailed analytics over a selected period."""

    period_label: str
    total_bookings: int
    completed_count: int
    cancelled_count: int
    no_show_count: int
    revenue: int
    avg_check: int
    unique_clients: int
    repeat_clients: int
    repeat_rate_pct: int
    no_show_rate_pct: int
    top_services: list[tuple[str, int, int]]  # (service_name, count, revenue)
    payment_breakdown: dict[str, int]


async def get_basic_stats(
    repo: CRMRepository,
    master: Master,
    now_utc: datetime | None = None,
) -> BasicStats:
    """Compute basic current-month bookings count and revenue."""
    now_dt = now_utc or utc_now()
    m_start, m_end = month_bounds_utc(now_dt, master.timezone)
    details = await repo.list_master_appointments(
        master.id,
        start_from_utc=m_start,
        start_to_utc=m_end,
    )
    active = [d.appointment for d in details if d.appointment.status in ("pending", "confirmed", "completed", "no_show")]
    completed = [a for a in active if a.status == "completed"]
    upcoming = [a for a in active if a.status in ("pending", "confirmed")]
    revenue = sum((a.paid_amount if a.paid_amount is not None else a.price) for a in completed)
    expected_revenue = sum(a.price for a in upcoming)
    return BasicStats(
        total_bookings=len(active),
        completed_count=len(completed),
        revenue=revenue,
        expected_revenue=expected_revenue,
    )


async def get_pro_stats(
    repo: CRMRepository,
    master: Master,
    *,
    period_days: int | None = 30,
    now_utc: datetime | None = None,
) -> ProStats:
    """Compute rich Pro analytics over period_days (or all time if None)."""
    now_dt = now_utc or utc_now()
    start_from = None if period_days is None else now_dt - timedelta(days=period_days)
    period_label = "За всё время" if period_days is None else f"За {period_days} дн."

    details = await repo.list_master_appointments(
        master.id,
        start_from_utc=start_from,
        start_to_utc=now_dt + timedelta(days=365) if start_from else None,
    )
    # Only include appointments whose start is <= now_dt for completion/no-show/cancel metrics,
    # or all in window for total_bookings
    if period_days is not None:
        details = [d for d in details if d.appointment.start_utc <= (now_dt + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")]

    completed = [d for d in details if d.appointment.status == "completed"]
    cancelled = [d for d in details if d.appointment.status in ("cancelled_client", "cancelled_master")]
    no_shows = [d for d in details if d.appointment.status == "no_show"]

    revenue = sum((d.appointment.paid_amount if d.appointment.paid_amount is not None else d.appointment.price) for d in completed)
    avg_check = round(revenue / len(completed)) if completed else 0

    client_visits: dict[int, int] = {}
    service_agg: dict[str, list[int]] = {}
    payment_agg: dict[str, int] = {}

    for d in completed:
        a = d.appointment
        paid = a.paid_amount if a.paid_amount is not None else a.price
        client_visits[a.client_id] = client_visits.get(a.client_id, 0) + 1
        bucket = service_agg.setdefault(a.service_name, [0, 0])
        bucket[0] += 1
        bucket[1] += paid
        method = a.payment_method or "cash"
        if paid > 0:
            payment_agg[method] = payment_agg.get(method, 0) + paid

    unique_clients = len(client_visits)
    repeat_clients = sum(1 for c in client_visits.values() if c >= 2)
    repeat_rate_pct = round((repeat_clients / unique_clients) * 100) if unique_clients else 0

    denom = len(completed) + len(no_shows)
    no_show_rate_pct = round((len(no_shows) / denom) * 100) if denom else 0

    top_services = sorted(
        ((name, vals[0], vals[1]) for name, vals in service_agg.items()),
        key=lambda item: (item[2], item[1]),
        reverse=True,
    )[:5]

    return ProStats(
        period_label=period_label,
        total_bookings=len(details),
        completed_count=len(completed),
        cancelled_count=len(cancelled),
        no_show_count=len(no_shows),
        revenue=revenue,
        avg_check=avg_check,
        unique_clients=unique_clients,
        repeat_clients=repeat_clients,
        repeat_rate_pct=repeat_rate_pct,
        no_show_rate_pct=no_show_rate_pct,
        top_services=top_services,
        payment_breakdown=payment_agg,
    )


async def export_appointments_csv(repo: CRMRepository, master: Master) -> bytes:
    """Export all master appointments as UTF-8-BOM CSV bytes (Excel-friendly)."""
    details = await repo.list_master_appointments(master.id, descending=True)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "ID",
            "Дата",
            "Время",
            "Клиент",
            "Телефон",
            "Telegram",
            "Услуга",
            "Длительность (мин)",
            "Цена",
            "Оплачено",
            "Способ оплаты",
            "Статус",
            "Комментарий клиента",
            "Заметка мастера",
        ]
    )
    for d in details:
        a = d.appointment
        local_dt = utc_to_local(a.start_utc, master.timezone)
        writer.writerow(
            [
                a.id,
                local_dt.strftime("%Y-%m-%d"),
                local_dt.strftime("%H:%M"),
                d.client_name,
                d.client_phone,
                f"@{d.client_tg_username}" if d.client_tg_username else "",
                a.service_name,
                a.duration_min,
                a.price,
                a.paid_amount if a.paid_amount is not None else "",
                PAYMENT_METHOD_LABELS.get(a.payment_method or "", a.payment_method or ""),
                STATUS_LABELS.get(a.status, a.status),
                a.client_comment,
                a.master_note,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


async def export_clients_csv(repo: CRMRepository, master: Master) -> bytes:
    """Export all master clients with LTV/visit stats as UTF-8-BOM CSV bytes."""
    items = await repo.list_clients(master.id)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "ID",
            "Имя",
            "Телефон",
            "Telegram",
            "Теги",
            "Визиты",
            "Неявки",
            "LTV (руб)",
            "Последний визит",
            "Заметки",
        ]
    )
    for item in items:
        c = item.client
        last_visit = utc_to_local(item.last_visit_utc, master.timezone).strftime("%Y-%m-%d") if item.last_visit_utc else ""
        writer.writerow(
            [
                c.id,
                c.name,
                c.phone,
                f"@{c.tg_username}" if c.tg_username else "",
                c.tags,
                item.visits_count,
                item.no_shows_count,
                item.ltv,
                last_visit,
                c.notes,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")
