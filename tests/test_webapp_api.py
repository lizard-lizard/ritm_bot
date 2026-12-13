"""Tests for Telegram Mini App authentication, REST API, Freemium gates, and static assets."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode
from aiohttp.test_utils import TestClient, TestServer
import pytest
import pytest_asyncio

from bot.config import Settings
from bot.db.repository import CRMRepository
from bot.services.freemium import FREE_MAX_SERVICES, PlanGuard
from bot.web.api import create_web_app
from bot.web.auth import AuthError, verify_telegram_init_data
from bot.web.demo_seed import seed_demo_data


def _sign_init_data(user: dict, bot_token: str, auth_date: int | None = None, start_param: str | None = None) -> str:
    params: dict[str, str] = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, separators=(",", ":"), ensure_ascii=False),
    }
    if start_param:
        params["start_param"] = start_param
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(params)


def test_verify_telegram_init_data_valid_tampered_and_expired() -> None:
    token = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
    user = {"id": 555001, "first_name": "Анна", "username": "anna_m"}
    now = 1_700_000_000

    init_data = _sign_init_data(user, token, auth_date=now - 60, start_param="m_anna")
    parsed = verify_telegram_init_data(init_data, token, now_ts=now)
    assert parsed.tg_user_id == 555001
    assert parsed.first_name == "Анна"
    assert parsed.username == "anna_m"
    assert parsed.start_param == "m_anna"

    # Tampered hash fails
    with pytest.raises(AuthError):
        verify_telegram_init_data(init_data.replace("555001", "555002"), token, now_ts=now)

    # Expired auth_date fails
    expired = _sign_init_data(user, token, auth_date=now - 90000)
    with pytest.raises(AuthError):
        verify_telegram_init_data(expired, token, max_age_sec=86400, now_ts=now)


@pytest_asyncio.fixture
async def web_client(repo: CRMRepository, plan_guard: PlanGuard, settings: Settings):
    demo_settings = settings.model_copy(update={"demo_mode": True})
    await seed_demo_data(repo, plan_guard)
    app = create_web_app(repo=repo, settings=demo_settings, plan_guard=plan_guard, bot=None)
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    yield client
    await client.close()


async def test_static_assets_and_bootstrap(web_client: TestClient, monkeypatch) -> None:
    from bot.config import Settings

    monkeypatch.delenv("WEBAPP_PORT", raising=False)
    monkeypatch.setenv("PORT", "9091")
    assert Settings(_env_file=None).webapp_port == 9091

    monkeypatch.setenv("WEBAPP_URL", "")
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "ritm.up.railway.app")
    assert Settings(_env_file=None).webapp_url == "https://ritm.up.railway.app"

    monkeypatch.setenv("WEBAPP_URL", "ritm.up.railway.app/")
    assert Settings(_env_file=None).webapp_url == "https://ritm.up.railway.app"

    r_health = await web_client.get("/health")
    assert r_health.status == 200
    assert (await r_health.json()) == {"status": "ok"}

    r_fav = await web_client.get("/favicon.ico")
    assert r_fav.status == 204

    r_index = await web_client.get("/", headers={"Accept-Encoding": "gzip"})
    assert r_index.status == 200
    assert "Ритм" in await r_index.text()

    r_css = await web_client.get("/static/styles.css", headers={"Accept-Encoding": "gzip"})
    assert r_css.status == 200

    r_js = await web_client.get("/static/js/app.js", headers={"Accept-Encoding": "gzip"})
    assert r_js.status == 200

    r_master_js = await web_client.get("/static/js/views/master.js", headers={"Accept-Encoding": "gzip"})
    assert r_master_js.status == 200

    r_boot = await web_client.get(
        "/api/bootstrap",
        headers={"X-Demo-Role": "master", "Accept-Encoding": "gzip"},
    )
    assert r_boot.status == 200
    data = await r_boot.json()
    assert data["demo_mode"] is True
    assert data["master"]["slug"] == "anna_nails"
    assert data["usage"]["services"]["limit"] == FREE_MAX_SERVICES


async def test_master_services_schedule_clients_and_freemium_gates(web_client: TestClient) -> None:
    h_master = {"X-Demo-Role": "master"}

    # Demo starts with 4 services; adding 5th succeeds, 6th returns 402 LIMIT_REACHED
    r5 = await web_client.post(
        "/api/master/services",
        headers=h_master,
        json={"name": "Педикюр", "duration_min": 90, "price": 2400},
    )
    assert r5.status == 201

    r6 = await web_client.post(
        "/api/master/services",
        headers=h_master,
        json={"name": "Снятие", "duration_min": 30, "price": 500},
    )
    assert r6.status == 402
    assert (await r6.json())["code"] == "LIMIT_REACHED"

    # Pro-gated client tags return 402 on Free
    cli_list = await (await web_client.get("/api/master/clients", headers=h_master)).json()
    first_cli_id = cli_list["clients"][0]["id"]
    r_tag = await web_client.patch(
        f"/api/master/clients/{first_cli_id}",
        headers=h_master,
        json={"tags": "VIP"},
    )
    assert r_tag.status == 402

    # Free analytics returns basic stats and pro=None
    r_an_free = await web_client.get("/api/master/analytics?days=30", headers=h_master)
    an_free = await r_an_free.json()
    assert an_free["is_pro"] is False
    assert an_free["basic"]["revenue"] > 0

    # Activate 14-day trial -> unlocks Pro analytics, CSV export, and tags
    r_trial = await web_client.post("/api/pro/trial", headers=h_master)
    assert r_trial.status == 200

    r_an_pro = await web_client.get("/api/master/analytics?days=30", headers=h_master)
    an_pro = await r_an_pro.json()
    assert an_pro["is_pro"] is True
    assert an_pro["pro"]["revenue"] > 0
    assert len(an_pro["daily_series"]) == 14

    r_csv = await web_client.get("/api/master/export/bookings", headers=h_master)
    assert r_csv.status == 200
    raw_csv = await r_csv.read()
    assert raw_csv.startswith(b"\xef\xbb\xbf")


async def test_client_booking_conflict_and_cancel_flow(web_client: TestClient) -> None:
    h_client = {"X-Demo-Role": "client"}

    r_pub = await web_client.get("/api/public/master/anna_nails", headers=h_client)
    assert r_pub.status == 200
    pub = await r_pub.json()
    svc_id = pub["services"][0]["id"]

    r_dates = await web_client.get(f"/api/public/master/anna_nails/dates?service_id={svc_id}", headers=h_client)
    dates = (await r_dates.json())["dates"]
    assert len(dates) > 0
    picked_date = dates[-1]["date"]

    r_slots = await web_client.get(
        f"/api/public/master/anna_nails/slots?service_id={svc_id}&date={picked_date}",
        headers=h_client,
    )
    slots = (await r_slots.json())["slots"]
    assert len(slots) > 0
    picked_slot = slots[0]

    # Book slot -> 201
    r_book = await web_client.post(
        "/api/public/master/anna_nails/book",
        headers=h_client,
        json={"service_id": svc_id, "date": picked_date, "time": picked_slot, "comment": "Тест"},
    )
    assert r_book.status == 201
    appt_id = (await r_book.json())["appointment"]["id"]

    # Double booking same slot -> 409 SLOT_CONFLICT
    r_dup = await web_client.post(
        "/api/public/master/anna_nails/book",
        headers=h_client,
        json={"service_id": svc_id, "date": picked_date, "time": picked_slot},
    )
    assert r_dup.status == 409

    # Appears in client My Bookings (upcoming) and NOT duplicated in history, and can be cancelled
    r_my = await web_client.get("/api/client/bookings", headers=h_client)
    my_data = await r_my.json()
    upcoming_ids = [x["id"] for x in my_data["upcoming"]]
    history_ids = [x["id"] for x in my_data["history"]]
    assert appt_id in upcoming_ids
    assert appt_id not in history_ids

    r_can = await web_client.post(f"/api/client/bookings/{appt_id}/cancel", headers=h_client)
    assert r_can.status == 200
    assert (await r_can.json())["appointment"]["status"] == "cancelled_client"


async def test_master_calendar_and_public_dates_35_days(web_client: TestClient) -> None:
    h_master = {"X-Demo-Role": "master"}
    r_cal = await web_client.get("/api/master/calendar", headers=h_master)
    assert r_cal.status == 200
    cal = await r_cal.json()
    assert len(cal["month"]) == 7
    assert cal["today"] in cal["days"]
    assert cal["days"][cal["today"]]["confirmed"] >= 1
    assert cal["days"][cal["today"]]["pending"] >= 1
    assert len(cal["pending_appointments"]) >= 1
    assert cal["month_revenue"] > 0

    # Specific month query works and invalid month returns 400
    r_bad = await web_client.get("/api/master/calendar?month=bad", headers=h_master)
    assert r_bad.status == 400

    # Public client dates with days=35 returns multi-week availability
    r_pub = await web_client.get("/api/public/master/anna_nails", headers={"X-Demo-Role": "client"})
    svc_id = (await r_pub.json())["services"][0]["id"]
    r_dates = await web_client.get(
        f"/api/public/master/anna_nails/dates?service_id={svc_id}&days=35",
        headers={"X-Demo-Role": "client"},
    )
    assert r_dates.status == 200
    dates = (await r_dates.json())["dates"]
    assert len(dates) >= 15


async def test_public_specialist_search_by_specialty_and_query(web_client: TestClient) -> None:
    h_client = {"X-Demo-Role": "client"}

    r_all = await web_client.get("/api/public/masters", headers=h_client)
    assert r_all.status == 200
    all_masters = (await r_all.json())["masters"]
    assert len(all_masters) >= 5

    # Filter by niche=tutor
    r_tutor = await web_client.get("/api/public/masters?niche=tutor", headers=h_client)
    tutors = (await r_tutor.json())["masters"]
    assert len(tutors) == 2
    assert all(m["niche"] == "tutor" for m in tutors)

    # Filter by Cyrillic query (case-insensitive)
    r_ege = await web_client.get("/api/public/masters?q=егэ", headers=h_client)
    ege_masters = (await r_ege.json())["masters"]
    assert len(ege_masters) >= 2
    assert all(m["min_price"] > 0 and m["services_count"] >= 2 for m in ege_masters)

    r_nails = await web_client.get("/api/public/masters?niche=beauty&q=маникюр", headers=h_client)
    nails = (await r_nails.json())["masters"]
    assert len(nails) == 1
    assert nails[0]["slug"] == "anna_nails"

    # Sort by price ascending returns cheapest first
    r_price = await web_client.get("/api/public/masters?sort=price", headers=h_client)
    by_price = (await r_price.json())["masters"]
    prices = [m["min_price"] for m in by_price]
    assert prices == sorted(prices)


async def test_reschedule_reviews_free_windows_and_validation(web_client: TestClient) -> None:
    h_master = {"X-Demo-Role": "master"}
    h_client = {"X-Demo-Role": "client"}

    # Free windows endpoint returns ready-to-share text and days
    r_fw = await web_client.get("/api/master/free-windows?days=7", headers=h_master)
    assert r_fw.status == 200
    fw = await r_fw.json()
    assert len(fw["days"]) > 0
    assert "Свободные окошки" in fw["text"]

    # Service validation rejects invalid duration/price with 400
    svcs = (await (await web_client.get("/api/master/services", headers=h_master)).json())["services"]
    r_bad_svc = await web_client.patch(
        f"/api/master/services/{svcs[0]['id']}",
        headers=h_master,
        json={"duration_min": 3},
    )
    assert r_bad_svc.status == 400

    # Broadcast preview (after activating trial)
    await web_client.post("/api/pro/trial", headers=h_master)
    r_bc = await web_client.get("/api/master/broadcast/preview?segment=all", headers=h_master)
    assert r_bc.status == 200
    assert (await r_bc.json())["count"] >= 1

    # Client delete: create offline client without appts -> delete succeeds; with appts -> 409
    r_cli = await web_client.post("/api/master/clients", headers=h_master, json={"name": "Временный"})
    tmp_id = (await r_cli.json())["client"]["id"]
    r_del_ok = await web_client.delete(f"/api/master/clients/{tmp_id}", headers=h_master)
    assert r_del_ok.status == 200

    # Client books two future slots, then reschedules one onto a free slot and verifies conflict on the other
    svc_id = svcs[0]["id"]
    dates = (await (await web_client.get(f"/api/public/master/anna_nails/dates?service_id={svc_id}&days=20", headers=h_client)).json())["dates"]
    d_target = dates[-1]["date"]
    slots = (await (await web_client.get(f"/api/public/master/anna_nails/slots?service_id={svc_id}&date={d_target}", headers=h_client)).json())["slots"]
    assert len(slots) >= 2

    b1 = await (await web_client.post(
        "/api/public/master/anna_nails/book",
        headers=h_client,
        json={"service_id": svc_id, "date": d_target, "time": slots[0]},
    )).json()
    b2 = await (await web_client.post(
        "/api/public/master/anna_nails/book",
        headers=h_client,
        json={"service_id": svc_id, "date": d_target, "time": slots[-1]},
    )).json()
    id1 = b1["appointment"]["id"]
    id2 = b2["appointment"]["id"]

    # Client reschedule onto occupied slots[0] fails with 409
    r_conf = await web_client.post(
        f"/api/client/bookings/{id2}/reschedule",
        headers=h_client,
        json={"date": d_target, "time": slots[0]},
    )
    assert r_conf.status == 409

    # Master reschedules id1 to another open day
    d_other = dates[-2]["date"]
    slots_other = (await (await web_client.get(f"/api/public/master/anna_nails/slots?service_id={svc_id}&date={d_other}", headers=h_client)).json())["slots"]
    r_move = await web_client.post(
        f"/api/master/appointments/{id1}/reschedule",
        headers=h_master,
        json={"date": d_other, "time": slots_other[0]},
    )
    assert r_move.status == 200
    assert (await r_move.json())["appointment"]["local_date"] == d_other

    # Verified post-visit review: non-completed returns 400; completed returns 201; duplicate returns 409
    r_rev_early = await web_client.post(
        f"/api/client/bookings/{id1}/review",
        headers=h_client,
        json={"rating": 5, "comment": "Рано"},
    )
    assert r_rev_early.status == 400

    my_hist = (await (await web_client.get("/api/client/bookings", headers=h_client)).json())["history"]
    reviewable = [x for x in my_hist if x["can_review"]]
    assert len(reviewable) >= 1
    rev_appt_id = reviewable[0]["id"]

    r_rev_ok = await web_client.post(
        f"/api/client/bookings/{rev_appt_id}/review",
        headers=h_client,
        json={"rating": 5, "comment": "Отличный сервис!"},
    )
    assert r_rev_ok.status == 201

    r_rev_dup = await web_client.post(
        f"/api/client/bookings/{rev_appt_id}/review",
        headers=h_client,
        json={"rating": 4, "comment": "Повтор"},
    )
    assert r_rev_dup.status == 409

    r_pub_revs = await web_client.get("/api/public/master/anna_nails/reviews", headers=h_client)
    assert r_pub_revs.status == 200
    pub_revs = await r_pub_revs.json()
    assert pub_revs["reviews_count"] >= 3
    assert any(r["comment"] == "Отличный сервис!" for r in pub_revs["reviews"])


async def test_database_migration_adds_lifecycle_columns(tmp_path) -> None:
    import aiosqlite
    from bot.db.database import Database

    db_file = tmp_path / "legacy.db"
    async with aiosqlite.connect(str(db_file)) as conn:
        await conn.execute(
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
            )
            """
        )
        await conn.commit()

    db = Database(str(db_file))
    await db.connect()
    try:
        cur = await db.conn.execute("PRAGMA table_info(masters)")
        cols = {row["name"] for row in await cur.fetchall()}
        assert {"is_accepting_bookings", "is_archived", "archived_at"}.issubset(cols)
    finally:
        await db.close()


async def test_master_lifecycle_pause_change_niche_archive_and_restore(web_client: TestClient) -> None:
    h_master = {"X-Demo-Role": "master"}
    h_client = {"X-Demo-Role": "client"}

    # 1. Pause new bookings -> hidden from search, public dates empty, booking returns 403 BOOKING_PAUSED
    r_pause = await web_client.patch(
        "/api/master/profile",
        headers=h_master,
        json={"is_accepting_bookings": False},
    )
    assert r_pause.status == 200
    assert (await r_pause.json())["master"]["is_accepting_bookings"] is False

    search_paused = await (await web_client.get("/api/public/masters?niche=all", headers=h_client)).json()
    assert not any(m["slug"] == "anna_nails" for m in search_paused["masters"])

    svcs = (await (await web_client.get("/api/master/services", headers=h_master)).json())["services"]
    svc_id = svcs[0]["id"]
    dates_paused = await (
        await web_client.get(f"/api/public/master/anna_nails/dates?service_id={svc_id}&days=14", headers=h_client)
    ).json()
    assert dates_paused["dates"] == []

    r_book_paused = await web_client.post(
        "/api/public/master/anna_nails/book",
        headers=h_client,
        json={"service_id": svc_id, "date": "2099-01-10", "time": "12:00"},
    )
    assert r_book_paused.status == 403
    assert (await r_book_paused.json())["code"] == "BOOKING_PAUSED"

    # Resume bookings
    r_resume = await web_client.patch(
        "/api/master/profile",
        headers=h_master,
        json={"is_accepting_bookings": True},
    )
    assert r_resume.status == 200
    assert (await r_resume.json())["master"]["is_accepting_bookings"] is True

    # 2. Change niche to tutor with service replacement -> old services soft-archived, tutor catalog active
    r_niche = await web_client.post(
        "/api/master/change-niche",
        headers=h_master,
        json={
            "niche": "tutor",
            "business_title": "Репетитор по математике",
            "bio": "Подготовка к ЕГЭ и ОГЭ онлайн",
            "replace_services": True,
        },
    )
    assert r_niche.status == 200
    niche_data = await r_niche.json()
    assert niche_data["master"]["niche"] == "tutor"
    assert niche_data["master"]["business_title"] == "Репетитор по математике"
    assert any("урок" in s["name"].lower() or "занятие" in s["name"].lower() for s in niche_data["services"])

    search_tutor = await (await web_client.get("/api/public/masters?niche=tutor", headers=h_client)).json()
    assert any(m["slug"] == "anna_nails" for m in search_tutor["masters"])

    # 3. Book an upcoming slot, then archive cabinet with cancel_upcoming=True
    new_svc_id = niche_data["services"][0]["id"]
    avail_dates = (
        await (await web_client.get(f"/api/public/master/anna_nails/dates?service_id={new_svc_id}&days=14", headers=h_client)).json()
    )["dates"]
    d_target = avail_dates[0]["date"]
    avail_slots = (
        await (await web_client.get(f"/api/public/master/anna_nails/slots?service_id={new_svc_id}&date={d_target}", headers=h_client)).json()
    )["slots"]
    r_bk = await web_client.post(
        "/api/public/master/anna_nails/book",
        headers=h_client,
        json={"service_id": new_svc_id, "date": d_target, "time": avail_slots[0]},
    )
    assert r_bk.status == 201
    created_appt_id = (await r_bk.json())["appointment"]["id"]

    r_arch = await web_client.post(
        "/api/master/archive",
        headers=h_master,
        json={"cancel_upcoming": True},
    )
    assert r_arch.status == 200
    arch_payload = await r_arch.json()
    assert arch_payload["archived"] is True
    assert arch_payload["cancelled_count"] >= 1
    assert arch_payload["archived_master"]["is_archived"] is True

    # Bootstrap now has master=None and archived_master populated; public profile returns 404
    boot_after = await (await web_client.get("/api/bootstrap", headers=h_master)).json()
    assert boot_after["master"] is None
    assert boot_after["archived_master"] is not None
    assert boot_after["archived_master"]["slug"] == "anna_nails"

    r_pub_404 = await web_client.get("/api/public/master/anna_nails", headers=h_client)
    assert r_pub_404.status == 404

    client_bk = await (await web_client.get("/api/client/bookings", headers=h_client)).json()
    assert any(a["id"] == created_appt_id and a["status"] == "cancelled_master" for a in client_bk["history"])

    # 4. Restore cabinet into a new niche ('beauty')
    r_restore = await web_client.post(
        "/api/master/restore",
        headers=h_master,
        json={
            "niche": "beauty",
            "business_title": "Мастер маникюра",
            "bio": "Вернулась в студию",
            "replace_services": True,
        },
    )
    assert r_restore.status == 200
    restored = (await r_restore.json())["master"]
    assert restored["is_archived"] is False
    assert restored["is_accepting_bookings"] is True
    assert restored["niche"] == "beauty"

    r_pub_ok = await web_client.get("/api/public/master/anna_nails", headers=h_client)
    assert r_pub_ok.status == 200


async def test_admin_analytics_api_auth_and_metrics(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    await seed_demo_data(repo, plan_guard)

    # 1. Production mode without ADMIN_API_SECRET disables admin endpoints (503)
    unconfigured_settings = settings.model_copy(update={"demo_mode": False, "admin_api_secret": ""})
    app_disabled = create_web_app(repo=repo, settings=unconfigured_settings, plan_guard=plan_guard, bot=None)
    client_disabled = TestClient(TestServer(app_disabled))
    await client_disabled.start_server()
    try:
        r_503 = await client_disabled.get("/api/admin/overview")
        assert r_503.status == 503
        assert (await r_503.json())["code"] == "ADMIN_DISABLED"
    finally:
        await client_disabled.close()

    # 2. Configured secret enforces Bearer auth and returns platform analytics + grants Pro
    prod_settings = settings.model_copy(update={"demo_mode": False, "admin_api_secret": "super-secret-xyz"})
    app_prod = create_web_app(repo=repo, settings=prod_settings, plan_guard=plan_guard, bot=None)
    client = TestClient(TestServer(app_prod))
    await client.start_server()
    try:
        assert (await client.get("/api/admin/overview")).status == 401
        assert (
            await client.get("/api/admin/overview", headers={"Authorization": "Bearer wrong-token"})
        ).status == 401

        auth_headers = {"Authorization": "Bearer super-secret-xyz"}
        r_ok = await client.get("/api/admin/overview?days=14", headers=auth_headers)
        assert r_ok.status == 200
        data = await r_ok.json()
        assert data["days"] == 14
        assert len(data["daily_series"]) == 14
        assert data["kpis"]["total_masters"] >= 1
        assert data["kpis"]["total_bookings"] >= 1
        assert len(data["funnel"]) == 5
        assert len(data["niche_breakdown"]) >= 3
        assert len(data["masters"]) >= 1

        # Grant Pro via admin API to a master
        target_master_id = data["masters"][0]["id"]
        r_grant = await client.post(
            f"/api/admin/masters/{target_master_id}/grant-pro",
            headers=auth_headers,
            json={"days": 45},
        )
        assert r_grant.status == 200
        grant_payload = await r_grant.json()
        assert grant_payload["days"] == 45
        assert grant_payload["master"]["is_pro"] is True

        # Confirm event is reflected in overview
        r_after = await client.get("/api/admin/overview?days=14", headers=auth_headers)
        after_data = await r_after.json()
        assert any(p["provider"] == "admin_dashboard" and p["days_granted"] == 45 for p in after_data["recent_payments"])
    finally:
        await client.close()


async def test_standalone_analytics_site_auth_and_proxy(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    from analytics_site.server import create_analytics_app

    await seed_demo_data(repo, plan_guard)
    bot_settings = settings.model_copy(update={"demo_mode": False, "admin_api_secret": "proxy-secret-123"})
    bot_app = create_web_app(repo=repo, settings=bot_settings, plan_guard=plan_guard, bot=None)
    bot_server = TestServer(bot_app)
    await bot_server.start_server()

    analytics_app = create_analytics_app(
        upstream_url=str(bot_server.make_url("")).rstrip("/"),
        admin_api_secret="proxy-secret-123",
        dashboard_password="owner-pass-789",
    )
    client = TestClient(TestServer(analytics_app))
    await client.start_server()
    try:
        r_home = await client.get("/")
        assert r_home.status == 200
        assert "Ритм" in await r_home.text()

        r_health = await client.get("/health")
        assert r_health.status == 200
        assert (await r_health.json())["service"] == "ritm_analytics"

        r_me_unauth = await client.get("/api/auth/me")
        assert (await r_me_unauth.json())["authenticated"] is False

        assert (await client.get("/api/analytics")).status == 401

        r_bad_login = await client.post("/api/auth/login", json={"password": "wrong"})
        assert r_bad_login.status == 401

        r_login = await client.post("/api/auth/login", json={"password": "owner-pass-789"})
        assert r_login.status == 200

        r_me_auth = await client.get("/api/auth/me")
        assert (await r_me_auth.json())["authenticated"] is True

        r_data = await client.get("/api/analytics?days=7")
        assert r_data.status == 200
        payload = await r_data.json()
        assert payload["days"] == 7
        assert len(payload["daily_series"]) == 7
        assert payload["kpis"]["total_masters"] >= 1

        target_id = payload["masters"][0]["id"]
        r_grant = await client.post(f"/api/masters/{target_id}/grant-pro", json={"days": 14})
        assert r_grant.status == 200
        assert (await r_grant.json())["master"]["is_pro"] is True

        r_logout = await client.post("/api/auth/logout", json={})
        assert r_logout.status == 200
        assert (await client.get("/api/analytics")).status == 401
    finally:
        await client.close()
        await bot_server.close()
