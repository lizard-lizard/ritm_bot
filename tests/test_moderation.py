"""Tests for content censorship, anti-obfuscation, Scunthorpe safety, rate limiting, bans, reports, and moderation console proxies."""

from __future__ import annotations

import aiosqlite
from aiohttp.test_utils import TestClient, TestServer
import pytest

from analytics_site.server import create_analytics_app
from bot.config import Settings
from bot.db.database import Database
from bot.db.repository import CRMRepository
from bot.services.freemium import PlanGuard
from bot.services.moderation import check_slug_moderation, check_text, sanitize_text
from bot.services.rate_limit import SlidingWindowLimiter
from bot.web.api import create_web_app
from bot.web.auth import DEMO_CLIENT_TG_ID
from bot.web.demo_seed import seed_demo_data


def test_sanitize_strips_invisible_and_zalgo_keeps_russian_letters() -> None:
    raw = "Йо\u200bга\u0301\u0308 и\ufeff ёжик   на дому"
    cleaned = sanitize_text(raw, max_len=100)
    assert "\u200b" not in cleaned
    assert "\ufeff" not in cleaned
    assert "ёжик" in cleaned
    assert "Йо" in cleaned


@pytest.mark.parametrize(
    "bad_text,expected_category",
    [
        ("пошёл на хуй", "profanity"),
        ("ты х*й", "profanity"),
        ("п1зда полная", "profanity"),
        ("xуйня какая-то", "profanity"),
        ("б л я т ь", "profanity"),
        ("е6ать как дорого", "profanity"),
        ("полный пидор", "profanity"),
        ("fuck you asshole", "profanity"),
        ("bitch please", "profanity"),
        ("эскорт услуги круглосуточно", "adult_illegal"),
        ("интим массаж", "adult_illegal"),
        ("купить мефедрон", "adult_illegal"),
        ("лучшее онлайн-казино", "adult_illegal"),
        ("раскрутка счёта быстро", "adult_illegal"),
        ("заходи на https://t.me/spam", "spam_links"),
        ("подпишись @mychannel", "spam_links"),
        ("сайт casino.ru лучший", "spam_links"),
        ("аааааааааа скидки", "spam_flood"),
        ("СРОЧНО ЗАПИСЫВАЙТЕСЬ ПРЯМО СЕЙЧАС И ПОЛУЧИТЕ ОГРОМНУЮ СКИДКУ", "spam_flood"),
    ],
)
def test_moderation_blocks_bad_content(bad_text: str, expected_category: str) -> None:
    res = check_text(bad_text, field_label="Тест", allow_links=False)
    assert res.allowed is False, f"Expected block for {bad_text!r}"
    assert res.category == expected_category


def test_moderation_bio_allows_normal_link_blocks_shorteners() -> None:
    assert check_text("Портфолио: https://instagram.com/anna_nails", field_label="Описание", allow_links=True).allowed
    assert not check_text("Бонусы тут https://bit.ly/free_money", field_label="Описание", allow_links=True).allowed
    assert not check_text("Вступай https://t.me/+abcdef123", field_label="Описание", allow_links=True).allowed


@pytest.mark.parametrize(
    "safe_text",
    [
        "Педикюр + гель-лак",
        "Репетитор для ребёнка, учебники включены",
        "Расслабляющий массаж и программа похудения",
        "Команда мастеров · Художественная роспись",
        "Депиляция бикини / шугаринг",
        "Классический и антицеллюлитный массаж",
        "Страхование и консультация",
        "Хлеб и выпечка на заказ",
        "страх уйти от старых привычек",
        "Небесный дизайн с блёстками",
        "Английский язык: подготовка к ЕГЭ и дебаты",
    ],
)
def test_moderation_allows_legitimate_russian_text(safe_text: str) -> None:
    res = check_text(safe_text, field_label="Услуга", allow_links=False)
    assert res.allowed is True, f"False positive for {safe_text!r}: {res}"


def test_slug_moderation_rules() -> None:
    assert check_slug_moderation("anna_nails").allowed is True
    assert check_slug_moderation("elena-tutor-2").allowed is True
    assert check_slug_moderation("admin").allowed is False
    assert check_slug_moderation("ritm").allowed is False
    assert check_slug_moderation("xuy_master").allowed is False
    assert check_slug_moderation("porno_studio").allowed is False
    assert check_slug_moderation("sex_club").allowed is False


def test_sliding_window_limiter() -> None:
    lim = SlidingWindowLimiter()
    assert lim.check_and_hit("report", 1, limit=2, window_sec=60, now_ts=10.0) == (True, 0)
    assert lim.check_and_hit("report", 1, limit=2, window_sec=60, now_ts=20.0) == (True, 0)
    allowed, retry = lim.check_and_hit("report", 1, limit=2, window_sec=60, now_ts=30.0)
    assert allowed is False and retry == 40
    assert lim.check_and_hit("report", 1, limit=2, window_sec=60, now_ts=71.0) == (True, 0)


async def test_migration_adds_ban_columns_and_tables(tmp_path) -> None:
    db_file = tmp_path / "legacy.db"
    async with aiosqlite.connect(str(db_file)) as conn:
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
            """
        )
        await conn.commit()

    db = Database(str(db_file))
    await db.connect()
    try:
        cur = await db.conn.execute("PRAGMA table_info(masters)")
        cols = {str(r["name"]) for r in await cur.fetchall()}
        assert {"is_banned", "ban_reason", "banned_at"} <= cols
        t_cur = await db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {str(r["name"]) for r in await t_cur.fetchall()}
        assert {"moderation_events", "reports"} <= tables
    finally:
        await db.close()


async def test_api_moderation_reports_bans_and_analytics_proxy(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    await seed_demo_data(repo, plan_guard)
    master = await repo.get_master_by_slug("anna_nails")
    assert master is not None

    bot_settings = settings.model_copy(update={"demo_mode": True, "admin_api_secret": "mod-secret-xyz"})
    bot_app = create_web_app(repo=repo, settings=bot_settings, plan_guard=plan_guard, bot=None)
    bot_server = TestServer(bot_app)
    await bot_server.start_server()
    bot_client = TestClient(bot_server)

    analytics_app = create_analytics_app(
        upstream_url=str(bot_server.make_url("")).rstrip("/"),
        admin_api_secret="mod-secret-xyz",
        dashboard_password="owner-mod-password",
    )
    admin_client = TestClient(TestServer(analytics_app))
    await admin_client.start_server()

    try:
        h_master = {"X-Demo-Role": "master"}
        h_client = {"X-Demo-Role": "client"}
        h_admin_api = {"Authorization": "Bearer mod-secret-xyz"}

        # 1. Profanity / links / reserved slug blocked with CONTENT_MODERATED
        r_prof = await bot_client.patch("/api/master/profile", headers=h_master, json={"display_name": "Анна х*й"})
        assert r_prof.status == 400
        assert (await r_prof.json())["code"] == "CONTENT_MODERATED"

        r_svc = await bot_client.post(
            "/api/master/services",
            headers=h_master,
            json={"name": "Интим массаж", "duration_min": 60, "price": 5000},
        )
        assert r_svc.status == 400
        assert (await r_svc.json())["code"] == "CONTENT_MODERATED"

        r_slug = await bot_client.patch("/api/master/slug", headers=h_master, json={"slug": "admin"})
        assert r_slug.status == 400
        assert (await r_slug.json())["code"] == "CONTENT_MODERATED"

        r_bc = await bot_client.post(
            "/api/master/broadcast",
            headers=h_master,
            json={"segment": "all", "text": "Заходите сюда https://bit.ly/free_cash"},
        )
        # Either 402 (free plan) or 400 (moderated); demo anna_nails is free or pro
        if r_bc.status == 400:
            assert (await r_bc.json())["code"] == "CONTENT_MODERATED"

        events = await repo.list_moderation_events(limit=10)
        assert len(events) >= 3

        # 2. Reports: self-report rejected, client report created, duplicate rejected
        r_self = await bot_client.post(
            "/api/public/report",
            headers=h_master,
            json={"target_type": "master", "target_id": master.id, "reason": "spam"},
        )
        assert r_self.status == 400
        assert (await r_self.json())["code"] == "SELF_REPORT"

        r_rep = await bot_client.post(
            "/api/public/report",
            headers=h_client,
            json={"target_type": "master", "target_id": master.id, "reason": "spam", "details": "Реклама в описании"},
        )
        assert r_rep.status == 201
        report_id = (await r_rep.json())["report_id"]

        r_dup = await bot_client.post(
            "/api/public/report",
            headers=h_client,
            json={"target_type": "master", "target_id": master.id, "reason": "spam"},
        )
        assert r_dup.status == 409
        assert (await r_dup.json())["code"] == "REPORT_EXISTS"

        # 3. Report on review + resolve via standalone analytics proxy deletes review
        reviews = await repo.list_master_reviews(master.id, limit=5)
        assert reviews
        target_rev_id = reviews[0].id
        r_rep_rev = await bot_client.post(
            "/api/public/report",
            headers=h_client,
            json={"target_type": "review", "target_id": target_rev_id, "reason": "profanity"},
        )
        assert r_rep_rev.status == 201
        rev_report_id = (await r_rep_rev.json())["report_id"]

        # Unauthenticated analytics_site moderation routes return 401
        assert (await admin_client.post(f"/api/masters/{master.id}/ban", json={"banned": True})).status == 401
        assert (await admin_client.post(f"/api/reports/{rev_report_id}/resolve", json={"status": "resolved"})).status == 401
        assert (await admin_client.delete(f"/api/reviews/{target_rev_id}")).status == 401

        # Login to standalone analytics_site
        assert (await admin_client.post("/api/auth/login", json={"password": "owner-mod-password"})).status == 200

        r_ov = await admin_client.get("/api/analytics?days=30")
        assert r_ov.status == 200
        ov = await r_ov.json()
        assert ov["moderation"]["open_reports_count"] == 2
        assert ov["kpis"]["blocked_events_period"] >= 3

        r_res_rev = await admin_client.post(
            f"/api/reports/{rev_report_id}/resolve",
            json={"status": "resolved", "delete_review": True},
        )
        assert r_res_rev.status == 200
        assert (await r_res_rev.json())["review_deleted"] is True
        assert await repo.get_review_by_id(target_rev_id) is None

        # 4. Ban master via standalone analytics_site -> hides from public catalog & blocks master writes
        r_ban = await admin_client.post(
            f"/api/masters/{master.id}/ban",
            json={"banned": True, "reason": "Тестовая блокировка"},
        )
        assert r_ban.status == 200
        assert (await r_ban.json())["master"]["is_banned"] is True

        pub_list = await (await bot_client.get("/api/public/masters", headers=h_client)).json()
        assert all(m["id"] != master.id for m in pub_list["masters"])
        assert (await bot_client.get("/api/public/master/anna_nails", headers=h_client)).status == 404

        r_blocked_edit = await bot_client.patch(
            "/api/master/profile", headers=h_master, json={"display_name": "Новое Имя"}
        )
        assert r_blocked_edit.status == 403
        assert (await r_blocked_edit.json())["code"] == "ACCOUNT_BANNED"

        # Unban restores visibility
        r_unban = await admin_client.post(
            f"/api/masters/{master.id}/ban",
            json={"banned": False, "reason": ""},
        )
        assert r_unban.status == 200
        assert (await bot_client.get("/api/public/master/anna_nails", headers=h_client)).status == 200

        # Resolve remaining report & verify rate limiting on /api/public/report (5 per 30 min; already hit 3)
        await bot_client.post(
            f"/api/admin/reports/{report_id}/resolve",
            headers=h_admin_api,
            json={"status": "dismissed"},
        )
        # 4th and 5th allowed (duplicate check returns 409/404, still increments rate window), 6th hits 429
        for _ in range(2):
            await bot_client.post(
                "/api/public/report",
                headers=h_client,
                json={"target_type": "master", "target_id": 999999, "reason": "spam"},
            )
        r_429 = await bot_client.post(
            "/api/public/report",
            headers=h_client,
            json={"target_type": "master", "target_id": master.id, "reason": "spam"},
        )
        assert r_429.status == 429
        assert (await r_429.json())["code"] == "RATE_LIMITED"
    finally:
        await admin_client.close()
        await bot_client.close()
        await bot_server.close()
