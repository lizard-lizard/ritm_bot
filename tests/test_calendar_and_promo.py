"""Tests for Apple/Google Calendar iCal sync, SSRF protection, client calendar buttons, promo landing, and attribution."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer
import aiosqlite
import pytest

from bot.config import Settings
from bot.db.database import Database
from bot.db.models import ExternalCalendarEvent
from bot.db.repository import CRMRepository, format_utc
from bot.services.calendar_sync import (
    build_client_event_ics,
    build_google_calendar_event_url,
    build_master_ics_feed,
    normalize_ics_url,
    parse_ics_busy_events,
    sign_event_ics_token,
    sync_master_external_calendar,
    validate_public_ics_host,
    verify_event_ics_token,
)
from bot.services.freemium import PlanGuard
from bot.services.scheduler import ReminderScheduler
from bot.services.slots import get_available_slots, local_to_utc
from bot.web.api import create_web_app
from bot.web.demo_seed import seed_demo_data


def _sign_init_data(user: dict, bot_token: str, *, start_param: str | None = None) -> str:
    params: dict[str, str] = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, separators=(",", ":"), ensure_ascii=False),
    }
    if start_param:
        params["start_param"] = start_param
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(params)


async def test_migration_backfills_calendar_token_and_creates_table(tmp_path) -> None:
    db_file = tmp_path / "legacy.db"
    conn = await aiosqlite.connect(str(db_file))
    await conn.executescript(
        """
        CREATE TABLE masters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_user_id INTEGER NOT NULL UNIQUE,
            slug TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            business_title TEXT NOT NULL,
            niche TEXT NOT NULL DEFAULT 'other',
            bio TEXT NOT NULL DEFAULT '',
            timezone TEXT NOT NULL DEFAULT 'Europe/Moscow',
            slot_step_min INTEGER NOT NULL DEFAULT 30,
            buffer_min INTEGER NOT NULL DEFAULT 15,
            auto_confirm INTEGER NOT NULL DEFAULT 1,
            cancel_limit_hours INTEGER NOT NULL DEFAULT 3,
            plan TEXT NOT NULL DEFAULT 'free',
            pro_until TEXT NULL,
            trial_used INTEGER NOT NULL DEFAULT 0,
            morning_digest_hour INTEGER NOT NULL DEFAULT 8,
            last_digest_date TEXT NULL,
            created_at TEXT NOT NULL
        );
        INSERT INTO masters (tg_user_id, slug, display_name, business_title, created_at)
        VALUES (1001, 'old_master', 'Старый Мастер', 'Маникюр', '2026-12-01T00:00:00Z');
        """
    )
    await conn.commit()
    await conn.close()

    db = Database(str(db_file))
    await db.connect()
    try:
        repo = CRMRepository(db.conn)
        m = await repo.get_master_by_slug("old_master")
        assert m is not None
        assert len(m.calendar_token) >= 20
        assert await repo.count_external_calendar_events(m.id) == 0
    finally:
        await db.close()


def test_normalize_and_ssrf_validation() -> None:
    ok, norm, _ = normalize_ics_url("webcal://calendar.google.com/calendar/ical/test/basic.ics")
    assert ok is True
    assert norm == "https://calendar.google.com/calendar/ical/test/basic.ics"

    for bad in (
        "",
        "http://example.com/cal.ics",
        "file:///etc/passwd",
        "https://user:pass@example.com/cal.ics",
        "ftp://example.com/cal.ics",
    ):
        ok_b, _, _ = normalize_ics_url(bad)
        assert ok_b is False, f"Expected reject for {bad}"


async def test_ssrf_blocks_private_and_loopback_hosts() -> None:
    for blocked in (
        "https://127.0.0.1/cal.ics",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/cal.ics",
        "https://192.168.1.1/cal.ics",
        "https://localhost/cal.ics",
    ):
        ok, _ = await validate_public_ics_host(blocked)
        assert ok is False, f"SSRF check should block {blocked}"


def test_parse_ics_busy_events_variants() -> None:
    now_utc = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    ics = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "X-WR-TIMEZONE:Europe/Moscow",
            "BEGIN:VEVENT",
            "UID:utc-1",
            "SUMMARY:Встреча с поставщиком",
            "DTSTART:20261215T090000Z",
            "DTEND:20261215T100000Z",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:Nested alarm text",
            "TRIGGER:-PT15M",
            "END:VALARM",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:win-tz",
            "SUMMARY:Врач",
            "DTSTART;TZID=Russian Standard Time:20261216T140000",
            "DTEND;TZID=Russian Standard Time:20261216T153000",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:all-day-1",
            "SUMMARY:Выходной",
            "DTSTART;VALUE=DATE:20261217",
            "DTEND;VALUE=DATE:20261218",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:weekly-1",
            "SUMMARY:Учёба",
            "DTSTART;TZID=Europe/Moscow:20261215T160000",
            "DTEND;TZID=Europe/Moscow:20261215T170000",
            "RRULE:FREQ=WEEKLY;BYDAY=TU,TH;COUNT=3",
            "EXDATE;TZID=Europe/Moscow:20261217T160000",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:daily-1",
            "SUMMARY:Обед",
            "DTSTART:20261215T100000Z",
            "DURATION:PT30M",
            "RRULE:FREQ=DAILY;COUNT=2",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:cancelled-1",
            "SUMMARY:Отменено",
            "STATUS:CANCELLED",
            "DTSTART:20261215T110000Z",
            "DTEND:20261215T120000Z",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:free-1",
            "SUMMARY:Свободно",
            "TRANSP:TRANSPARENT",
            "DTSTART:20261215T120000Z",
            "DTEND:20261215T130000Z",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    events = parse_ics_busy_events(
        ics,
        default_tz="Europe/Moscow",
        window_start_utc=now_utc - timedelta(days=1),
        window_end_utc=now_utc + timedelta(days=14),
    )
    uids = [e[0] for e in events]
    assert "cancelled-1" not in uids
    assert "free-1" not in uids
    assert "utc-1" in uids
    assert "win-tz" in uids
    assert "all-day-1" in uids
    # RRULE weekly Tue/Thu count=3 with Thu 17.12 excluded -> 2 occurrences (15.12 and 22.12)
    weekly = [e for e in events if e[0] == "weekly-1"]
    assert len(weekly) == 2
    assert weekly[0][2] == "2026-12-15T13:00:00Z"
    assert weekly[1][2] == "2026-12-22T13:00:00Z"
    # Daily count=2
    daily = [e for e in events if e[0] == "daily-1"]
    assert len(daily) == 2
    # Russian Standard Time == UTC+3
    win = next(e for e in events if e[0] == "win-tz")
    assert win[2] == "2026-12-16T11:00:00Z"
    assert win[3] == "2026-12-16T12:30:00Z"
    # All-day flag set
    all_day = next(e for e in events if e[0] == "all-day-1")
    assert all_day[4] is True


async def test_master_feed_client_event_and_external_slot_blocking(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    prod_settings = settings.model_copy(
        update={
            "demo_mode": False,
            "bot_token": "999:calendar-test-secret",
            "webapp_url": "https://ritm.example.com",
        }
    )
    await seed_demo_data(repo, plan_guard)
    master = await repo.get_master_by_slug("anna_nails")
    assert master is not None
    assert master.calendar_token

    svcs = await repo.list_services(master.id, active_only=True)
    svc = svcs[0]

    # Pick a future Monday-Friday date at 12:00 MSK
    target_date = date.today() + timedelta(days=3)
    while target_date.weekday() >= 5:
        target_date += timedelta(days=1)

    # Seed an external busy event 12:00-14:00 MSK on target_date
    ev_start = local_to_utc(target_date, "12:00", master.timezone)
    ev_end = local_to_utc(target_date, "14:00", master.timezone)
    await repo.replace_external_calendar_events(
        master.id,
        [("ext-1", "Личная встреча", format_utc(ev_start), format_utc(ev_end), False)],
        synced_at_iso=format_utc(datetime.now(timezone.utc)),
    )

    class FakeBot:
        async def get_me(self):
            return SimpleNamespace(username="ritm_crmbot")

        async def send_message(self, **_kwargs):
            return None

    app = create_web_app(repo=repo, settings=prod_settings, plan_guard=plan_guard, bot=FakeBot())  # type: ignore[arg-type]
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        # 1. Master .ics feed works with valid token
        r_ics = await client.get(f"/cal/{master.calendar_token}.ics")
        assert r_ics.status == 200
        assert "text/calendar" in r_ics.headers.get("Content-Type", "")
        ics_text = await r_ics.text()
        assert "BEGIN:VCALENDAR" in ics_text
        assert "X-WR-CALNAME:" in ics_text

        # Subscribe HTML trampoline page
        r_sub = await client.get(f"/cal/{master.calendar_token}/subscribe")
        assert r_sub.status == 200
        sub_html = await r_sub.text()
        assert "webcal://" in sub_html

        # 2. Rotate token -> old token returns 404, new works
        init_master = _sign_init_data({"id": master.tg_user_id, "first_name": "Анна"}, prod_settings.bot_token)
        h_master = {"X-Telegram-Init-Data": init_master}
        r_rot = await client.post("/api/master/calendar/token/rotate", headers=h_master)
        assert r_rot.status == 200
        new_https = (await r_rot.json())["export"]["https_url"]
        assert master.calendar_token not in new_https
        assert (await client.get(f"/cal/{master.calendar_token}.ics")).status == 404
        new_token = new_https.rsplit("/", 1)[1].removesuffix(".ics")
        assert (await client.get(f"/cal/{new_token}.ics")).status == 200

        # 3. External busy event blocks 12:00 slot in public slots & rejects booking with 409
        init_client = _sign_init_data({"id": 888444, "first_name": "Ольга"}, prod_settings.bot_token)
        h_client = {"X-Telegram-Init-Data": init_client}
        r_slots = await client.get(
            f"/api/public/master/{master.slug}/slots?service_id={svc.id}&date={target_date.isoformat()}",
            headers=h_client,
        )
        assert r_slots.status == 200
        slots = (await r_slots.json())["slots"]
        assert "12:00" not in slots

        r_conflict = await client.post(
            f"/api/public/master/{master.slug}/book",
            headers=h_client,
            json={"service_id": svc.id, "date": target_date.isoformat(), "time": "12:00"},
        )
        assert r_conflict.status == 409

        # Pick first actually free slot and book it -> returns Google & Apple Calendar URLs
        free_time = slots[0]
        r_book = await client.post(
            f"/api/public/master/{master.slug}/book",
            headers=h_client,
            json={"service_id": svc.id, "date": target_date.isoformat(), "time": free_time},
        )
        assert r_book.status == 201
        appt_data = (await r_book.json())["appointment"]
        assert appt_data["calendar_google_url"].startswith("https://calendar.google.com/calendar/render?")
        assert "/cal/event/" in appt_data["calendar_ics_url"]

        # 4. Signed client .ics endpoint succeeds; tampered sig fails 403
        ics_path = appt_data["calendar_ics_url"].replace("https://ritm.example.com", "")
        r_ev_ok = await client.get(ics_path)
        assert r_ev_ok.status == 200
        ev_text = await r_ev_ok.text()
        assert "BEGIN:VEVENT" in ev_text
        assert "VALARM" in ev_text

        bad_path = ics_path.rsplit("sig=", 1)[0] + "sig=000000000000000000000000"
        assert (await client.get(bad_path)).status == 403

        # 5. Free windows excludes 12:00 on target_date
        r_fw = await client.get(f"/api/master/free-windows?service_id={svc.id}&days=10", headers=h_master)
        assert r_fw.status == 200
        fw_days = (await r_fw.json())["days"]
        day_bucket = next((d for d in fw_days if d["date"] == target_date.isoformat()), None)
        if day_bucket:
            assert "12:00" not in day_bucket["slots"]

        # 6. Promo landing page + campaign attribution
        r_promo = await client.get("/promo?src=reels_test")
        assert r_promo.status == 200
        promo_html = await r_promo.text()
        assert "og:title" in promo_html
        assert "<svg" in promo_html
        assert "https://t.me/ritm_crmbot?start=src_reels_test" in promo_html

        init_new = _sign_init_data(
            {"id": 991122, "first_name": "Светлана"},
            prod_settings.bot_token,
            start_param="src_tg_beauty",
        )
        r_boot = await client.get("/api/bootstrap", headers={"X-Telegram-Init-Data": init_new})
        assert (await r_boot.json())["acquisition_source"] == "tg_beauty"
        r_onb = await client.post(
            "/api/master/onboard",
            headers={"X-Telegram-Init-Data": init_new},
            json={"niche": "beauty", "display_name": "Светлана", "business_title": "Брови", "acquisition_source": "tg_beauty"},
        )
        assert r_onb.status == 201
        new_m = await repo.get_master_by_tg_id(991122)
        assert new_m is not None
        assert new_m.acquisition_source == "tg_beauty"

        analytics = await repo.get_platform_analytics(days=30)
        assert any(s["source"] == "tg_beauty" and s["count"] == 1 for s in analytics["acquisition_sources"])

        # 7. Banned master calendar feed returns 404
        await repo.set_master_ban(master.id, banned=True, reason="test")
        assert (await client.get(f"/cal/{new_token}.ics")).status == 404
    finally:
        await client.close()


async def test_scheduler_syncs_due_external_calendar(
    repo: CRMRepository, plan_guard: PlanGuard
) -> None:
    master = await repo.create_master(
        tg_user_id=500999,
        display_name="Иван",
        business_title="Репетитор",
        niche="tutor",
    )
    await repo.update_master_external_ics(master.id, url="https://example.com/busy.ics", clear_synced=True)
    m_fresh = await repo.get_master_by_id(master.id)
    assert m_fresh is not None

    sample_ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:s1\r\n"
        "SUMMARY:Занято\r\nDTSTART:20261220T100000Z\r\nDTEND:20261220T110000Z\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )

    async def fake_fetch(_url: str) -> str:
        return sample_ics

    ok, cnt, err = await sync_master_external_calendar(
        repo,
        m_fresh,
        fetcher=fake_fetch,
        now_utc=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc),
    )
    assert ok is True
    assert err == ""
    assert cnt == 1
    assert await repo.count_external_calendar_events(master.id) == 1

    # Sign/verify client token
    sig = sign_event_ics_token(42, "secret-key")
    assert verify_event_ics_token(42, sig, "secret-key") is True
    assert verify_event_ics_token(43, sig, "secret-key") is False
