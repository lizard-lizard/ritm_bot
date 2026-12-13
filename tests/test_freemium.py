"""Tests for Freemium limits, trials, promos, and Pro expiration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bot.db.repository import CRMRepository
from bot.services.freemium import (
    FREE_MAX_CLIENTS,
    FREE_MAX_MONTHLY_BOOKINGS,
    FREE_MAX_SERVICES,
    PlanGuard,
    is_pro,
)


async def test_free_caps_enforced_and_unlocked_by_pro(repo: CRMRepository, plan_guard: PlanGuard) -> None:
    master = await repo.create_master(
        tg_user_id=101,
        display_name="Мария",
        business_title="Маникюр",
        niche="beauty",
        add_starter_services=False,
    )

    # 5 services allowed on Free, 6th blocked
    for i in range(FREE_MAX_SERVICES):
        assert (await plan_guard.can_add_service(master)).allowed is True
        await repo.create_service(master.id, name=f"Услуга {i}", duration_min=60, price=1000)
    svc_gate = await plan_guard.can_add_service(master)
    assert svc_gate.allowed is False
    assert svc_gate.current == FREE_MAX_SERVICES
    assert svc_gate.limit == FREE_MAX_SERVICES

    # Clients and bookings are unlimited even on Free (>30 clients, >25 monthly bookings allowed)
    for i in range(FREE_MAX_CLIENTS + 2):
        await repo.create_offline_client(master.id, name=f"Клиент {i}")
    cli_gate = await plan_guard.can_add_client(master)
    assert cli_gate.allowed is True
    assert cli_gate.limit is None
    assert cli_gate.current == FREE_MAX_CLIENTS + 2

    services = await repo.list_services(master.id)
    clients = await repo.list_clients(master.id)
    svc = services[0]
    cli = clients[0].client
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    for i in range(FREE_MAX_MONTHLY_BOOKINGS + 2):
        start = now + timedelta(hours=i * 2)
        await repo.create_appointment(
            master_id=master.id,
            client_id=cli.id,
            service_id=svc.id,
            service_name=svc.name,
            price=svc.price,
            duration_min=30,
            start_utc=start,
            end_utc=start + timedelta(minutes=30),
        )
    bk_gate = await plan_guard.can_create_booking(master, now)
    assert bk_gate.allowed is True
    assert bk_gate.limit is None
    assert bk_gate.current == FREE_MAX_MONTHLY_BOOKINGS + 2

    # Activate 14-day trial -> unlocks all caps and Pro features
    ok, _, pro_master = await plan_guard.activate_trial(master, now_utc=now)
    assert ok is True
    assert is_pro(pro_master, now) is True
    assert (await plan_guard.can_add_service(pro_master, now)).allowed is True
    assert (await plan_guard.can_add_client(pro_master, now)).allowed is True
    assert (await plan_guard.can_create_booking(pro_master, now)).allowed is True
    assert plan_guard.can_broadcast(pro_master, now) is True
    assert plan_guard.show_branding(pro_master, now) is False

    # Trial cannot be activated a second time
    ok2, _, _ = await plan_guard.activate_trial(pro_master, now_utc=now)
    assert ok2 is False

    # After 15 days, Pro expires cleanly back to Free behavior
    future = now + timedelta(days=15)
    assert is_pro(pro_master, future) is False
    assert (await plan_guard.can_add_service(pro_master, future)).allowed is False
    assert plan_guard.show_branding(pro_master, future) is True


async def test_promo_code_redemption_and_duplicate_guard(repo: CRMRepository, plan_guard: PlanGuard) -> None:
    master = await repo.create_master(
        tg_user_id=102,
        display_name="Иван",
        business_title="Репетитор",
        niche="tutor",
    )
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)

    ok_bad, _, _ = await plan_guard.redeem_promo_code(master, "INVALID", now_utc=now)
    assert ok_bad is False

    ok, _, updated = await plan_guard.redeem_promo_code(master, "startpro", now_utc=now)
    assert ok is True
    assert is_pro(updated, now + timedelta(days=29)) is True
    assert is_pro(updated, now + timedelta(days=31)) is False

    # Same promo code cannot be reused
    ok_dup, _, _ = await plan_guard.redeem_promo_code(updated, "STARTPRO", now_utc=now)
    assert ok_dup is False
