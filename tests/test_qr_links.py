"""Tests for instant QR generation, deep-linking, custom slug updates, and chat QR delivery."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer
import pytest

from bot.config import Settings
from bot.db.repository import CRMRepository
from bot.services.freemium import PlanGuard
from bot.services.qr_service import (
    make_qr_matrix,
    parse_booking_start_param,
    render_qr_png,
    render_qr_svg,
)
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


def test_parse_booking_start_param_variants() -> None:
    assert parse_booking_start_param(None) == (None, None)
    assert parse_booking_start_param("") == (None, None)
    assert parse_booking_start_param("other") == (None, None)
    assert parse_booking_start_param("m_") == (None, None)
    assert parse_booking_start_param("m_anna") == ("anna", None)
    assert parse_booking_start_param("m_anna_nails") == ("anna_nails", None)
    assert parse_booking_start_param("m_anna_nails__s_7") == ("anna_nails", 7)
    assert parse_booking_start_param("m_anna__s_0") == ("anna__s_0", None)


def test_render_qr_svg_and_png() -> None:
    url = "https://t.me/ritm_crmbot?start=m_anna_nails"
    matrix = make_qr_matrix(url)
    assert len(matrix) >= 25
    assert all(len(row) == len(matrix) for row in matrix)

    svg_rounded = render_qr_svg(url, style="rounded", include_brand=True)
    assert svg_rounded.startswith("<svg")
    assert "</svg>" in svg_rounded
    assert "<path" in svg_rounded

    svg_dots = render_qr_svg(url, style="dots", include_brand=False)
    assert "<circle" in svg_dots
    assert "<path" not in svg_dots

    svg_classic = render_qr_svg(url, style="classic", include_brand=True)
    assert "<rect" in svg_classic

    png_bytes = render_qr_png(url, scale=8, border=3)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png_bytes) > 500


async def test_master_links_and_qr_endpoints(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    demo_settings = settings.model_copy(update={"demo_mode": True})
    await seed_demo_data(repo, plan_guard)
    app = create_web_app(repo=repo, settings=demo_settings, plan_guard=plan_guard, bot=None)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        h_master = {"X-Demo-Role": "master"}

        r_dash = await client.get("/api/master/dashboard", headers=h_master)
        assert r_dash.status == 200
        dash = await r_dash.json()
        assert dash["links"]["primary"]
        assert isinstance(dash["qr_matrix"], list) and len(dash["qr_matrix"]) >= 21

        r_links = await client.get("/api/master/links", headers=h_master)
        assert r_links.status == 200
        links_data = await r_links.json()
        assert links_data["master"]["slug"] == "anna_nails"
        assert links_data["links"]["webapp"].endswith("/?slug=anna_nails")
        assert isinstance(links_data["qr_matrices"]["webapp"], list)
        assert len(links_data["templates"]) == 3
        assert len(links_data["services"]) >= 1

        svc_id = links_data["services"][0]["id"]
        assert f"service_id={svc_id}" in links_data["services"][0]["links"]["webapp"]
        assert isinstance(links_data["services"][0]["qr_matrices"]["webapp"], list)

        r_svg = await client.get(
            f"/api/master/qr?format=svg&style=dots&brand=0&service_id={svc_id}",
            headers=h_master,
        )
        assert r_svg.status == 200
        assert "image/svg+xml" in r_svg.headers.get("Content-Type", "")
        svg_text = await r_svg.text()
        assert "<circle" in svg_text

        r_png = await client.get("/api/master/qr?format=png&download=1", headers=h_master)
        assert r_png.status == 200
        assert "image/png" in r_png.headers.get("Content-Type", "")
        assert "attachment" in r_png.headers.get("Content-Disposition", "")
        assert (await r_png.read()).startswith(b"\x89PNG\r\n\x1a\n")

        r_bad_svc = await client.get("/api/master/qr?service_id=999999", headers=h_master)
        assert r_bad_svc.status == 404
    finally:
        await client.close()


async def test_master_slug_validation_and_uniqueness(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    demo_settings = settings.model_copy(update={"demo_mode": True})
    await seed_demo_data(repo, plan_guard)
    other = await repo.create_master(
        tg_user_id=777111,
        display_name="Елена Репетитор",
        business_title="Математика",
        niche="tutor",
    )
    app = create_web_app(repo=repo, settings=demo_settings, plan_guard=plan_guard, bot=None)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        h_master = {"X-Demo-Role": "master"}

        r_short = await client.patch("/api/master/slug", headers=h_master, json={"slug": "ab"})
        assert r_short.status == 400
        assert (await r_short.json())["code"] == "INVALID_SLUG"

        r_bad_chars = await client.patch("/api/master/slug", headers=h_master, json={"slug": "bad slug!"})
        assert r_bad_chars.status == 400

        r_reserved = await client.patch("/api/master/slug", headers=h_master, json={"slug": "foo__s_1"})
        assert r_reserved.status == 400

        r_taken = await client.patch("/api/master/slug", headers=h_master, json={"slug": other.slug})
        assert r_taken.status == 409
        assert (await r_taken.json())["code"] == "SLUG_TAKEN"

        r_ok = await client.patch("/api/master/slug", headers=h_master, json={"slug": "Anna-Studio_2"})
        assert r_ok.status == 200
        payload = await r_ok.json()
        assert payload["master"]["slug"] == "anna-studio_2"
        assert "anna-studio_2" in payload["links"]["webapp"]

        r_links = await client.get("/api/master/links", headers=h_master)
        assert r_links.status == 200
        assert (await r_links.json())["master"]["slug"] == "anna-studio_2"
    finally:
        await client.close()


async def test_qr_send_and_bootstrap_service_deep_link(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    await seed_demo_data(repo, plan_guard)
    master = await repo.get_master_by_slug("anna_nails")
    assert master is not None
    svcs = await repo.list_services(master.id, active_only=True)
    svc_id = svcs[0].id

    sent_photos: list[dict] = []

    class FakeBot:
        async def get_me(self):
            return SimpleNamespace(username="ritm_testbot")

        async def send_photo(self, *, chat_id, photo, caption):
            sent_photos.append({"chat_id": chat_id, "photo": photo, "caption": caption})

    prod_settings = settings.model_copy(
        update={
            "demo_mode": False,
            "bot_token": "999:test-secret-token",
            "webapp_url": "https://ritm.example.com",
        }
    )
    app = create_web_app(repo=repo, settings=prod_settings, plan_guard=plan_guard, bot=FakeBot())  # type: ignore[arg-type]
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        init_master = _sign_init_data(
            {"id": master.tg_user_id, "first_name": "Анна"},
            prod_settings.bot_token,
        )
        h_master = {"X-Telegram-Init-Data": init_master}

        r_bad_b64 = await client.post(
            "/api/master/qr/send",
            headers=h_master,
            json={"image_base64": "not-valid-base64!!!"},
        )
        assert r_bad_b64.status == 400

        non_png = base64.b64encode(b"NOT_A_PNG_IMAGE").decode("ascii")
        r_bad_magic = await client.post(
            "/api/master/qr/send",
            headers=h_master,
            json={"image_base64": non_png},
        )
        assert r_bad_magic.status == 400

        valid_png = base64.b64encode(render_qr_png("https://t.me/ritm_testbot?start=m_anna_nails")).decode("ascii")
        r_send = await client.post(
            "/api/master/qr/send",
            headers=h_master,
            json={"service_id": svc_id, "target": "bot", "image_base64": f"data:image/png;base64,{valid_png}"},
        )
        assert r_send.status == 200
        assert (await r_send.json())["sent"] is True
        assert len(sent_photos) == 1
        assert sent_photos[0]["chat_id"] == master.tg_user_id
        assert f"m_anna_nails__s_{svc_id}" in sent_photos[0]["caption"]

        # Verify bootstrap parses m_<slug>__s_<service_id> start_param
        init_client = _sign_init_data(
            {"id": 555777, "first_name": "Гость"},
            prod_settings.bot_token,
            start_param=f"m_anna_nails__s_{svc_id}",
        )
        r_boot = await client.get("/api/bootstrap", headers={"X-Telegram-Init-Data": init_client})
        assert r_boot.status == 200
        boot = await r_boot.json()
        assert boot["target_slug"] == "anna_nails"
        assert boot["target_service_id"] == svc_id
    finally:
        await client.close()
