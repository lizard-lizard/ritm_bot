"""Tests for analytics calculations and UTF-8-BOM CSV exports."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bot.db.repository import CRMRepository
from bot.services.analytics import (
    export_appointments_csv,
    export_clients_csv,
    get_basic_stats,
    get_pro_stats,
)


async def test_analytics_and_csv_exports(repo: CRMRepository) -> None:
    master = await repo.create_master(tg_user_id=301, display_name="Дарья", business_title="Репетитор", niche="tutor")
    services = await repo.list_services(master.id)
    svc1, svc2 = services[0], services[1]
    c1, _ = await repo.get_or_create_client_by_tg(master.id, tg_user_id=701, tg_username="u1", name="Максим")
    c2 = await repo.create_offline_client(master.id, name="Полина", phone="+79112223344")

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    # c1 completes 2 visits (repeat client)
    for idx, price in enumerate((1000, 1500)):
        st = now - timedelta(days=idx + 1)
        a = await repo.create_appointment(
            master_id=master.id, client_id=c1.id, service_id=svc2.id, service_name=svc2.name,
            price=price, duration_min=60, start_utc=st, end_utc=st + timedelta(hours=1),
        )
        await repo.complete_and_pay_appointment(a.id, payment_method="transfer", paid_amount=price)

    # c2 completes 1 visit + 1 no_show
    st3 = now - timedelta(days=3)
    a3 = await repo.create_appointment(
        master_id=master.id, client_id=c2.id, service_id=svc1.id, service_name=svc1.name,
        price=800, duration_min=45, start_utc=st3, end_utc=st3 + timedelta(minutes=45),
    )
    await repo.complete_and_pay_appointment(a3.id, payment_method="cash", paid_amount=800)

    st4 = now - timedelta(days=4)
    a4 = await repo.create_appointment(
        master_id=master.id, client_id=c2.id, service_id=svc1.id, service_name=svc1.name,
        price=800, duration_min=45, start_utc=st4, end_utc=st4 + timedelta(minutes=45),
    )
    await repo.update_appointment_status(a4.id, "no_show")

    # Add one upcoming confirmed appointment in the same month -> counts toward expected_revenue
    st5 = now + timedelta(days=2)
    await repo.create_appointment(
        master_id=master.id, client_id=c1.id, service_id=svc2.id, service_name=svc2.name,
        price=1500, duration_min=60, start_utc=st5, end_utc=st5 + timedelta(hours=1),
        status="confirmed",
    )

    basic = await get_basic_stats(repo, master, now_utc=now)
    assert basic.total_bookings == 5
    assert basic.completed_count == 3
    assert basic.revenue == 3300
    assert basic.expected_revenue == 1500

    pro = await get_pro_stats(repo, master, period_days=30, now_utc=now)
    assert pro.revenue == 3300
    assert pro.avg_check == 1100
    assert pro.unique_clients == 2
    assert pro.repeat_clients == 1
    assert pro.repeat_rate_pct == 50
    assert pro.no_show_count == 1
    assert pro.no_show_rate_pct == 25
    assert pro.top_services[0][0] == svc2.name
    assert pro.payment_breakdown["transfer"] == 2500
    assert pro.payment_breakdown["cash"] == 800

    bk_csv = await export_appointments_csv(repo, master)
    assert bk_csv.startswith(b"\xef\xbb\xbf")
    bk_text = bk_csv.decode("utf-8-sig")
    assert "Максим" in bk_text
    assert svc2.name in bk_text

    cl_csv = await export_clients_csv(repo, master)
    assert cl_csv.startswith(b"\xef\xbb\xbf")
    assert "Полина" in cl_csv.decode("utf-8-sig")
