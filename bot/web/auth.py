"""Telegram Mini App initData HMAC-SHA256 verification and Demo Mode user resolution."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl
from aiohttp import web

from bot.config import Settings


DEMO_MASTER_TG_ID = 100001
DEMO_CLIENT_TG_ID = 200001


class AuthError(Exception):
    """Raised when Telegram Mini App initData is missing or invalid."""


@dataclass(frozen=True, slots=True)
class WebUser:
    """Authenticated Telegram Mini App user."""

    tg_user_id: int
    first_name: str
    last_name: str = ""
    username: str | None = None
    start_param: str | None = None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip() or "Пользователь"


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_sec: int = 86400,
    now_ts: int | None = None,
) -> WebUser:
    """Validate Telegram WebApp initData signature per Telegram Bot API spec."""
    if not init_data or not bot_token:
        raise AuthError("Missing initData or bot_token")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise AuthError("Missing hash in initData")

    auth_date_raw = pairs.get("auth_date")
    if not auth_date_raw or not auth_date_raw.isdigit():
        raise AuthError("Missing or invalid auth_date")

    current_ts = int(time.time()) if now_ts is None else now_ts
    if abs(current_ts - int(auth_date_raw)) > max_age_sec:
        raise AuthError("initData has expired")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise AuthError("Invalid initData signature")

    user_json = pairs.get("user")
    if not user_json:
        raise AuthError("Missing user object in initData")
    try:
        user_obj = json.loads(user_json)
        tg_id = int(user_obj["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise AuthError("Malformed user JSON") from exc

    return WebUser(
        tg_user_id=tg_id,
        first_name=str(user_obj.get("first_name", "")),
        last_name=str(user_obj.get("last_name", "")),
        username=user_obj.get("username"),
        start_param=pairs.get("start_param"),
    )


def resolve_request_user(request: web.Request, settings: Settings) -> WebUser:
    """Authenticate request via X-Telegram-Init-Data or DEMO_MODE fallback."""
    init_data = request.headers.get("X-Telegram-Init-Data", "").strip()
    if init_data and settings.bot_token and "YOUR_BOT_TOKEN" not in settings.bot_token:
        return verify_telegram_init_data(init_data, settings.bot_token)

    if settings.demo_mode:
        role = request.headers.get("X-Demo-Role", "master").strip().lower()
        if role == "client":
            return WebUser(
                tg_user_id=DEMO_CLIENT_TG_ID,
                first_name="Мария",
                last_name="Петрова",
                username="maria_client",
            )
        return WebUser(
            tg_user_id=DEMO_MASTER_TG_ID,
            first_name="Анна",
            last_name="Соколова",
            username="anna_nails",
        )

    raise AuthError("Требуется запуск внутри Telegram Mini App")
