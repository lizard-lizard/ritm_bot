"""Tests for repository isolation, slot conflicts, client LTV, and sleeping segment."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from bot.db.repository import CRMRepository, SlotConflictError


async def test_multi_tenant_isolation_and_conflict_check(repo: CRMRepository) -> None:
    m1 = await repo.create_master(tg_user_id=201, display_name="Ольга", business_title="Ногти", niche="beauty")
    m2 = await repo.create_master(tg_user_id=202, display_name="Дмитрий", business_title="Репетитор", niche="tutor")

    s1 = (await repo.list_services(m1.id))[0]
    s2 = (await repo.list_services(m2.id))[0]
    c1, _ = await repo.get_or_create_client_by_tg(m1.id, tg_user_id=500, tg_username="alice", name="Алиса")
    c2, _ = await repo.get_or_create_client_by_tg(m2.id, tg_user_id=500, tg_username="alice", name="Алиса")
    assert c1.id != c2.id

    start = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(minutes=60)

    await repo.create_appointment(
        master_id=m1.id, client_id=c1.id, service_id=s1.id, service_name=s1.name,
        price=s1.price, duration_min=60, start_utc=start, end_utc=end, buffer_min=15,
    )

    # Same master overlapping booking (even within 15m buffer) raises SlotConflictError
    with pytest.raises(SlotConflictError):
        await repo.create_appointment(
            master_id=m1.id, client_id=c1.id, service_id=s1.id, service_name=s1.name,
            price=s1.price, duration_min=60,
            start_utc=end + timedelta(minutes=5),
            end_utc=end + timedelta(minutes=65),
            buffer_min=15,
        )

    # Second master can book the exact same time without conflict
    appt_m2 = await repo.create_appointment(
        master_id=m2.id, client_id=c2.id, service_id=s2.id, service_name=s2.name,
        price=s2.price, duration_min=60, start_utc=start, end_utc=end, buffer_min=15,
    )
    assert appt_m2.master_id == m2.id
    assert len(await repo.list_clients(m1.id)) == 1
    assert len(await repo.list_clients(m2.id)) == 1


async def test_client_stats_ltv_tags_and_sleeping_filter(repo: CRMRepository) -> None:
    master = await repo.create_master(tg_user_id=203, display_name="Елена", business_title="Мастер", niche="beauty")
    svc = (await repo.list_services(master.id))[0]

    vip_cli = await repo.create_offline_client(master.id, name="Светлана", phone="+79990001122")
    await repo.update_client_tags(vip_cli.id, master.id, "VIP, Постоянный")

    sleeping_cli = await repo.create_offline_client(master.id, name="Оксана")

    now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    # VIP had a recent visit 5 days ago (paid 2500) + 1 no_show
    a1 = await repo.create_appointment(
        master_id=master.id, client_id=vip_cli.id, service_id=svc.id, service_name=svc.name,
        price=2000, duration_min=60,
        start_utc=now - timedelta(days=5), end_utc=now - timedelta(days=5) + timedelta(hours=1),
    )
    await repo.complete_and_pay_appointment(a1.id, payment_method="card", paid_amount=2500)
    a2 = await repo.create_appointment(
        master_id=master.id, client_id=vip_cli.id, service_id=svc.id, service_name=svc.name,
        price=2000, duration_min=60,
        start_utc=now - timedelta(days=2), end_utc=now - timedelta(days=2) + timedelta(hours=1),
    )
    await repo.update_appointment_status(a2.id, "no_show")

    # Sleeping client last visited 40 days ago
    a3 = await repo.create_appointment(
        master_id=master.id, client_id=sleeping_cli.id, service_id=svc.id, service_name=svc.name,
        price=1500, duration_min=60,
        start_utc=now - timedelta(days=40), end_utc=now - timedelta(days=40) + timedelta(hours=1),
    )
    await repo.complete_and_pay_appointment(a3.id, payment_method="cash", paid_amount=1500)

    vip_stats = await repo.get_client_with_stats(vip_cli.id, master.id, now_utc=now)
    assert vip_stats is not None
    assert vip_stats.visits_count == 1
    assert vip_stats.no_shows_count == 1
    assert vip_stats.ltv == 2500

    vip_only = await repo.list_clients(master.id, filter_mode="vip", now_utc=now)
    assert [x.client.id for x in vip_only] == [vip_cli.id]

    sleeping_only = await repo.list_clients(master.id, filter_mode="sleeping", now_utc=now)
    assert [x.client.id for x in sleeping_only] == [sleeping_cli.id]


async def test_reschedule_appointment_and_delete_client(repo: CRMRepository) -> None:
    master = await repo.create_master(tg_user_id=204, display_name="Кира", business_title="Мастер", niche="beauty")
    svc = (await repo.list_services(master.id))[0]
    cli_with_appt = await repo.create_offline_client(master.id, name="Аня")
    cli_empty = await repo.create_offline_client(master.id, name="Вика")

    t1 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    a1 = await repo.create_appointment(
        master_id=master.id, client_id=cli_with_appt.id, service_id=svc.id, service_name=svc.name,
        price=svc.price, duration_min=60, start_utc=t1, end_utc=t1 + timedelta(hours=1),
    )
    await repo.mark_reminded(a1.id, kind="24h")
    await repo.create_appointment(
        master_id=master.id, client_id=cli_with_appt.id, service_id=svc.id, service_name=svc.name,
        price=svc.price, duration_min=60, start_utc=t2, end_utc=t2 + timedelta(hours=1),
    )

    # Reschedule onto occupied t2 raises SlotConflictError
    with pytest.raises(SlotConflictError):
        await repo.reschedule_appointment(
            a1.id, master.id, new_start_utc=t2, new_end_utc=t2 + timedelta(hours=1), buffer_min=15
        )

    # Reschedule to free t3 succeeds and resets reminder flags
    t3 = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    moved = await repo.reschedule_appointment(
        a1.id, master.id, new_start_utc=t3, new_end_utc=t3 + timedelta(hours=1), buffer_min=15
    )
    assert moved is not None
    assert moved.appointment.reminded_24h is False
    assert moved.appointment.start_utc == "2026-12-21T12:00:00Z"

    # Client with appointments cannot be deleted; empty client can
    assert await repo.delete_client(cli_with_appt.id, master.id) is False
    assert await repo.delete_client(cli_empty.id, master.id) is True
    assert await repo.get_client(cli_empty.id, master.id) is None
