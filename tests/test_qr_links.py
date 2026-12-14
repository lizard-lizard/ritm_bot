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
from bot.handlers.helpers import send_master_link_with_qr
from bot.handlers.master_menu import cb_booking_link, cmd_booking_link, msg_booking_link_request
from bot.handlers.master_services import cb_service_qr
from bot.handlers.start import msg_onboard_title
from bot.keyboards.callbacks import NavCB, ServiceCB
from bot.services.freemium import PlanGuard
from bot.services.qr_service import (
    is_link_request_text,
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


def test_is_link_request_text() -> None:
    positives = [
        "ссылка",
        "Моя ссылка!",
        "дай ссылку",
        "  Скинь ссылку? ",
        "ссылка для записи",
        "QR",
        "мой qr-код",
        "кьюар код",
        "link",
        "my link.",
    ]
    for phrase in positives:
        assert is_link_request_text(phrase), f"Expected True for {phrase!r}"

    negatives = [
        None,
        "",
        "привет",
        "хочу записаться по ссылке завтра",
        "ссылка не работает, помогите пожалуйста мне",
        "отменить запись",
        "цена маникюра",
        "12345",
    ]
    for phrase in negatives:
        assert not is_link_request_text(phrase), f"Expected False for {phrase!r}"


class _FakeState:
    def __init__(self, data: dict | None = None) -> None:
        self._data = dict(data or {})
        self.cleared = False

    async def clear(self) -> None:
        self.cleared = True
        self._data.clear()

    async def get_data(self) -> dict:
        return dict(self._data)


class _FakeBot:
    username = "ritm_testbot"

    async def get_me(self):
        return SimpleNamespace(username=self.username)


class _FakeMessage:
    def __init__(self, tg_user_id: int, text: str = "", bot: _FakeBot | None = None) -> None:
        self.from_user = SimpleNamespace(id=tg_user_id, first_name="Анна", full_name="Анна", username="anna")
        self.text = text
        self.bot = bot or _FakeBot()
        self.photos: list[dict] = []
        self.texts: list[dict] = []

    async def answer_photo(self, photo, *, caption: str = "", reply_markup=None) -> None:
        self.photos.append({"photo": photo, "caption": caption, "reply_markup": reply_markup})

    async def answer(self, text: str, *, reply_markup=None) -> None:
        self.texts.append({"text": text, "reply_markup": reply_markup})


class _FakeCallback:
    def __init__(self, tg_user_id: int, message: _FakeMessage) -> None:
        self.from_user = SimpleNamespace(id=tg_user_id)
        self.message = message
        self.bot = message.bot
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text: str | None = None, show_alert: bool = False) -> None:
        self.answers.append((text, show_alert))


def _assert_markup_callbacks_valid(markup) -> None:
    assert markup is not None
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data is not None:
                assert 0 < len(btn.callback_data.encode("utf-8")) <= 64


async def test_bot_auto_qr_all_entry_points(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    prod_settings = settings.model_copy(update={"webapp_url": "https://ritm.example.com"})
    master = await repo.create_master(
        tg_user_id=900101,
        display_name="Анна",
        business_title="Маникюр",
        niche="beauty",
        add_starter_services=True,
    )
    svcs = await repo.list_services(master.id, active_only=True)
    assert len(svcs) >= 1
    svc = svcs[0]

    # 1. Direct helper: general + service-specific
    msg = _FakeMessage(master.tg_user_id)
    link = await send_master_link_with_qr(msg, master=master, repo=repo, settings=prod_settings)
    assert link == f"https://t.me/ritm_testbot?start=m_{master.slug}"
    assert len(msg.photos) == 1
    p = msg.photos[0]
    assert p["photo"].data.startswith(b"\x89PNG\r\n\x1a\n")
    assert link in p["caption"]
    assert len(p["caption"]) <= 1024
    _assert_markup_callbacks_valid(p["reply_markup"])
    btn_urls = [b.web_app.url for r in p["reply_markup"].inline_keyboard for b in r if b.web_app]
    assert any("tab=links" in u for u in btn_urls)

    # 2. /link command
    cmd_msg = _FakeMessage(master.tg_user_id, "/link")
    cmd_state = _FakeState({"tmp": 1})
    await cmd_booking_link(cmd_msg, cmd_state, repo, prod_settings)  # type: ignore[arg-type]
    assert cmd_state.cleared is True
    assert len(cmd_msg.photos) == 1
    assert f"m_{master.slug}" in cmd_msg.photos[0]["caption"]

    # 3. Free-text link request
    txt_msg = _FakeMessage(master.tg_user_id, "дай ссылку")
    await msg_booking_link_request(txt_msg, repo, prod_settings)  # type: ignore[arg-type]
    assert len(txt_msg.photos) == 1
    assert txt_msg.photos[0]["photo"].data.startswith(b"\x89PNG\r\n\x1a\n")

    # 4. Non-master requesting link gets guidance instead of photo
    guest_msg = _FakeMessage(999888, "/qr")
    await cmd_booking_link(guest_msg, _FakeState(), repo, prod_settings)  # type: ignore[arg-type]
    assert len(guest_msg.photos) == 0
    assert len(guest_msg.texts) == 1

    # 5. Callback nav:link (general + service-specific)
    cb_msg = _FakeMessage(master.tg_user_id)
    cb = _FakeCallback(master.tg_user_id, cb_msg)
    await cb_booking_link(cb, NavCB(action="link", extra=str(svc.id)), _FakeState(), repo, prod_settings)  # type: ignore[arg-type]
    assert len(cb_msg.photos) == 1
    assert f"m_{master.slug}__s_{svc.id}" in cb_msg.photos[0]["caption"]
    _assert_markup_callbacks_valid(cb_msg.photos[0]["reply_markup"])
    cb_urls = [b.web_app.url for r in cb_msg.photos[0]["reply_markup"].inline_keyboard for b in r if b.web_app]
    assert any(f"service_id={svc.id}" in u for u in cb_urls)

    # 6. Service card QR button callback
    svc_cb_msg = _FakeMessage(master.tg_user_id)
    svc_cb = _FakeCallback(master.tg_user_id, svc_cb_msg)
    await cb_service_qr(svc_cb, ServiceCB(action="qr", id=svc.id), repo, prod_settings)  # type: ignore[arg-type]
    assert len(svc_cb_msg.photos) == 1
    assert f"m_{master.slug}__s_{svc.id}" in svc_cb_msg.photos[0]["caption"]

    # 7. Post-onboarding message sends QR photo automatically
    onb_msg = _FakeMessage(900202, "-")
    onb_state = _FakeState({"niche": "tutor", "display_name": "Ольга"})
    await msg_onboard_title(onb_msg, onb_state, repo, plan_guard, prod_settings)  # type: ignore[arg-type]
    assert onb_state.cleared is True
    assert len(onb_msg.photos) == 1
    assert onb_msg.photos[0]["photo"].data.startswith(b"\x89PNG\r\n\x1a\n")
    assert "CRM готова" in onb_msg.photos[0]["caption"]
    assert len(onb_msg.texts) >= 1  # dashboard follows

    # 8. Banned master cannot generate QR
    await repo.set_master_ban(master.id, banned=True, reason="spam")
    banned_master = await repo.get_master_by_id(master.id)
    assert banned_master is not None
    ban_msg = _FakeMessage(master.tg_user_id)
    res_link = await send_master_link_with_qr(ban_msg, master=banned_master, repo=repo, settings=prod_settings)
    assert res_link == ""
    assert len(ban_msg.photos) == 0
    assert len(ban_msg.texts) == 1


async def test_api_onboard_slug_and_free_windows_return_auto_qr(
    repo: CRMRepository, plan_guard: PlanGuard, settings: Settings
) -> None:
    prod_settings = settings.model_copy(
        update={
            "demo_mode": False,
            "bot_token": "999:test-secret-token",
            "webapp_url": "https://ritm.example.com",
        }
    )

    class FakeBot:
        async def get_me(self):
            return SimpleNamespace(username="ritm_testbot")

    app = create_web_app(repo=repo, settings=prod_settings, plan_guard=plan_guard, bot=FakeBot())  # type: ignore[arg-type]
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        init_new = _sign_init_data({"id": 777901, "first_name": "Мария"}, prod_settings.bot_token)
        headers = {"X-Telegram-Init-Data": init_new}

        # Onboard returns links + qr_matrix
        r_onb = await client.post(
            "/api/master/onboard",
            headers=headers,
            json={"niche": "beauty", "display_name": "Мария", "business_title": "Брови"},
        )
        assert r_onb.status == 201
        onb = await r_onb.json()
        assert onb["links"]["bot"].startswith("https://t.me/ritm_testbot?start=m_")
        assert isinstance(onb["qr_matrix"], list) and len(onb["qr_matrix"]) >= 25

        # Slug patch returns updated links + qr_matrix
        r_slug = await client.patch("/api/master/slug", headers=headers, json={"slug": "maria_brows"})
        assert r_slug.status == 200
        sp = await r_slug.json()
        assert sp["links"]["bot"] == "https://t.me/ritm_testbot?start=m_maria_brows"
        assert isinstance(sp["qr_matrix"], list) and len(sp["qr_matrix"]) >= 25

        # Free windows returns service-specific booking_link, links, service_price, qr_matrix
        svcs = (await (await client.get("/api/master/services", headers=headers)).json())["services"]
        assert len(svcs) >= 2
        svc0, svc1 = svcs[0], svcs[1]

        r_fw0 = await client.get(f"/api/master/free-windows?service_id={svc0['id']}&days=7", headers=headers)
        assert r_fw0.status == 200
        fw0 = await r_fw0.json()
        assert fw0["service_price"] == svc0["price"]
        assert fw0["booking_link"] == f"https://t.me/ritm_testbot?start=m_maria_brows__s_{svc0['id']}"
        assert fw0["links"]["bot"] == fw0["booking_link"]
        assert isinstance(fw0["qr_matrix"], list) and len(fw0["qr_matrix"]) >= 25

        r_fw1 = await client.get(f"/api/master/free-windows?service_id={svc1['id']}&days=7", headers=headers)
        assert r_fw1.status == 200
        fw1 = await r_fw1.json()
        assert fw1["booking_link"] == f"https://t.me/ritm_testbot?start=m_maria_brows__s_{svc1['id']}"
        assert fw1["qr_matrix"] != fw0["qr_matrix"]
    finally:
        await client.close()
