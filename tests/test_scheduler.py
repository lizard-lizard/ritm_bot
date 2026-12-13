"""Tests for ReminderScheduler (24h Free/Pro, 2h Pro-only, morning digest Pro-only, idempotency)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bot.db.repository import CRMRepository
from bot.services.freemium import PlanGuard
from bot.services.scheduler import ReminderScheduler


class FakeBot:
    """Minimal Bot stub recording sent messages."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str, reply_markup=None) -> None:
        self.sent.append((chat_id, text))


async def test_scheduler_tiers_and_idempotency(repo: CRMRepository, plan_guard: PlanGuard) -> None:
    free_master = await repo.create_master(
        tg_user_id=401, display_name="ФриМастер", business_title="Ногти", niche="beauty", timezone_name="Europe/Moscow"
    )
    pro_master = await repo.create_master(
        tg_user_id=402, display_name="ПроМастер", business_title="Репетитор", niche="tutor", timezone_name="Europe/Moscow"
    )
    now = datetime(2026, 12, 10, 5, 15, tzinfo=timezone.utc)  # 08:15 Europe/Moscow (morning_digest_hour == 8)
    pro_master = await plan_guard.grant_pro(pro_master.id, 30, provider="test", now_utc=now)

    s_free = (await repo.list_services(free_master.id))[0]
    s_pro = (await repo.list_services(pro_master.id))[0]

    c_free, _ = await repo.get_or_create_client_by_tg(free_master.id, tg_user_id=801, tg_username=None, name="Клиент1")
    c_pro, _ = await repo.get_or_create_client_by_tg(pro_master.id, tg_user_id=802, tg_username=None, name="Клиент2")

    # 24h-away appointments for both Free and Pro
    for m, s, c in ((free_master, s_free, c_free), (pro_master, s_pro, c_pro)):
        st = now + timedelta(hours=24)
        await repo.create_appointment(
            master_id=m.id, client_id=c.id, service_id=s.id, service_name=s.name,
            price=s.price, duration_min=60, start_utc=st, end_utc=st + timedelta(hours=1),
        )

    # 2h-away appointments for both Free and Pro (only Pro should send 2h reminder!)
    for m, s, c in ((free_master, s_free, c_free), (pro_master, s_pro, c_pro)):
        st = now + timedelta(hours=2)
        await repo.create_appointment(
            master_id=m.id, client_id=c.id, service_id=s.id, service_name=s.name,
            price=s.price, duration_min=60, start_utc=st, end_utc=st + timedelta(hours=1),
        )

    fake_bot = FakeBot()
    scheduler = ReminderScheduler(bot=fake_bot, repo=repo, plan_guard=plan_guard)

    pass1 = await scheduler.run_once(now_utc=now)
    assert pass1.sent_24h == 2
    assert pass1.sent_2h == 1
    assert pass1.sent_digests == 1
    assert any(chat_id == pro_master.tg_user_id for chat_id, _ in fake_bot.sent)
    assert not any(chat_id == free_master.tg_user_id for chat_id, _ in fake_bot.sent)

    # Second pass at same moment must send zero duplicate notifications
    pass2 = await scheduler.run_once(now_utc=now + timedelta(minutes=1))
    assert pass2.sent_24h == 0
    assert pass2.sent_2h == 0
    assert pass2.sent_digests == 0
