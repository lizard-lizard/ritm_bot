"""Standalone web server for Ritm Owner Analytics Dashboard (ritm_analytics)."""

from __future__ import annotations

import base64
from collections import defaultdict, deque
import hashlib
import hmac
import logging
import os
from pathlib import Path
import secrets
import time
from typing import Any

import aiohttp
from aiohttp import web

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SESSION_COOKIE_NAME = "ritm_admin_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_ATTEMPTS = 15
HTTP_SESSION_KEY: web.AppKey[aiohttp.ClientSession] = web.AppKey("http_session", aiohttp.ClientSession)

logger = logging.getLogger("ritm_analytics")


def _derive_session_secret(explicit_secret: str, admin_api_secret: str, dashboard_password: str) -> bytes:
    if explicit_secret.strip():
        return hashlib.sha256(explicit_secret.strip().encode("utf-8")).digest()
    seed = f"{admin_api_secret.strip()}:{dashboard_password.strip()}"
    if seed != ":":
        return hashlib.sha256(f"ritm-analytics-session-v1:{seed}".encode("utf-8")).digest()
    return secrets.token_bytes(32)


def _sign_session(secret_key: bytes, expires_at: int) -> str:
    nonce = secrets.token_urlsafe(12)
    payload = f"{expires_at}.{nonce}"
    sig = hmac.new(secret_key, payload.encode("utf-8"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{payload}.{sig_b64}"


def _verify_session(secret_key: bytes, token: str | None) -> bool:
    if not token:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    expires_raw, nonce, sig_b64 = parts
    if not nonce or not sig_b64:
        return False
    try:
        expires_at = int(expires_raw)
    except ValueError:
        return False
    if expires_at <= int(time.time()):
        return False
    payload = f"{expires_raw}.{nonce}"
    expected_sig = hmac.new(secret_key, payload.encode("utf-8"), hashlib.sha256).digest()
    expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
    return hmac.compare_digest(sig_b64.encode("ascii"), expected_b64.encode("ascii"))


def _is_https_request(request: web.Request) -> bool:
    proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    return request.scheme == "https"


def _client_ip(request: web.Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.remote or "unknown"


def create_analytics_app(
    *,
    upstream_url: str | None = None,
    fallback_url: str | None = None,
    admin_api_secret: str | None = None,
    dashboard_password: str | None = None,
    session_secret: str | None = None,
) -> web.Application:
    """Create the standalone owner analytics aiohttp application."""
    primary_upstream = (
        upstream_url if upstream_url is not None else os.environ.get("RITM_API_URL", "http://127.0.0.1:8080")
    ).rstrip("/")
    secondary_upstream = (
        fallback_url if fallback_url is not None else os.environ.get("RITM_API_FALLBACK_URL", "")
    ).rstrip("/")
    api_secret = (admin_api_secret if admin_api_secret is not None else os.environ.get("ADMIN_API_SECRET", "")).strip()
    pass_value = (
        dashboard_password if dashboard_password is not None else os.environ.get("ADMIN_DASHBOARD_PASSWORD", "")
    ).strip()
    sess_key = _derive_session_secret(
        session_secret if session_secret is not None else os.environ.get("SESSION_SECRET", ""),
        api_secret,
        pass_value,
    )

    login_attempts: dict[str, deque[float]] = defaultdict(deque)

    @web.middleware
    async def compression_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
        response = await handler(request)
        if not isinstance(response, web.Response):
            return response
        if "gzip" not in request.headers.get("Accept-Encoding", "").lower():
            return response
        if "Content-Encoding" in response.headers or response.status in (204, 304):
            return response
        ctype = (response.content_type or "").lower()
        if not (ctype.startswith("text/") or "javascript" in ctype or "json" in ctype or "svg" in ctype):
            return response
        body = response.body
        if body is None or len(body) < 1024:
            return response
        response.enable_compression(web.ContentCoding.gzip)
        return response

    app = web.Application(middlewares=[compression_middleware])

    async def on_startup(application: web.Application) -> None:
        timeout = aiohttp.ClientTimeout(total=15, connect=5)
        application[HTTP_SESSION_KEY] = aiohttp.ClientSession(timeout=timeout)

    async def on_cleanup(application: web.Application) -> None:
        session = application.get(HTTP_SESSION_KEY)
        if session is not None and not session.closed:
            await session.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    def _is_authenticated(request: web.Request) -> bool:
        if not pass_value:
            return False
        token = request.cookies.get(SESSION_COOKIE_NAME)
        return _verify_session(sess_key, token)

    async def _proxy_upstream(
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> web.Response:
        if not primary_upstream:
            return web.json_response({"error": "RITM_API_URL не задан"}, status=503)
        session = app.get(HTTP_SESSION_KEY)
        if session is None:
            return web.json_response({"error": "HTTP session not initialized"}, status=500)

        headers: dict[str, str] = {}
        if api_secret:
            headers["Authorization"] = f"Bearer {api_secret}"

        targets = [primary_upstream]
        if secondary_upstream and secondary_upstream != primary_upstream:
            targets.append(secondary_upstream)

        last_exc: Exception | None = None
        for base in targets:
            url = f"{base}{path}"
            try:
                async with session.request(method, url, params=params, json=json_body, headers=headers) as resp:
                    raw = await resp.read()
                    content_type = resp.headers.get("Content-Type", "application/json")
                    return web.Response(
                        body=raw,
                        status=resp.status,
                        content_type=content_type.split(";")[0].strip() or "application/json",
                        headers={"Cache-Control": "no-store"},
                    )
            except (aiohttp.ClientError, TimeoutError) as exc:
                last_exc = exc
                logger.warning("Upstream request failed for %s: %s", url, exc)

        return web.json_response(
            {"error": f"Не удалось подключиться к серверу Ритм ({last_exc})"},
            status=502,
            headers={"Cache-Control": "no-store"},
        )

    # ------------------------------------------------------------------
    # Health & Static
    # ------------------------------------------------------------------

    async def health(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "ritm_analytics"})

    async def favicon(_request: web.Request) -> web.Response:
        return web.Response(status=204)

    async def index_page(_request: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def api_auth_me(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "authenticated": _is_authenticated(request),
                "password_configured": bool(pass_value),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def api_auth_login(request: web.Request) -> web.Response:
        if not pass_value:
            return web.json_response(
                {"error": "ADMIN_DASHBOARD_PASSWORD не настроен на сервере"},
                status=503,
            )

        ip = _client_ip(request)
        now_ts = time.time()
        bucket = login_attempts[ip]
        while bucket and now_ts - bucket[0] > LOGIN_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= LOGIN_MAX_ATTEMPTS:
            return web.json_response(
                {"error": "Слишком много попыток входа. Попробуйте через 5 минут."},
                status=429,
            )

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Некорректный JSON"}, status=400)

        candidate = str(body.get("password") or "")
        if not candidate or not hmac.compare_digest(candidate.encode("utf-8"), pass_value.encode("utf-8")):
            bucket.append(now_ts)
            return web.json_response({"error": "Неверный пароль"}, status=401)

        bucket.clear()
        expires_at = int(now_ts) + SESSION_TTL_SECONDS
        token = _sign_session(sess_key, expires_at)
        resp = web.json_response({"ok": True, "authenticated": True}, headers={"Cache-Control": "no-store"})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="Lax",
            secure=_is_https_request(request),
            path="/",
        )
        return resp

    async def api_auth_logout(request: web.Request) -> web.Response:
        resp = web.json_response({"ok": True, "authenticated": False}, headers={"Cache-Control": "no-store"})
        resp.del_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    # ------------------------------------------------------------------
    # Protected Analytics Endpoints
    # ------------------------------------------------------------------

    async def api_analytics(request: web.Request) -> web.Response:
        if not _is_authenticated(request):
            return web.json_response({"error": "Требуется авторизация"}, status=401)
        raw_days = request.query.get("days", "30")
        try:
            days = max(7, min(int(raw_days), 90))
        except ValueError:
            days = 30
        return await _proxy_upstream("GET", "/api/admin/overview", params={"days": str(days)})

    async def api_grant_pro(request: web.Request) -> web.Response:
        if not _is_authenticated(request):
            return web.json_response({"error": "Требуется авторизация"}, status=401)
        try:
            master_id = int(request.match_info["id"])
        except ValueError:
            return web.json_response({"error": "Некорректный ID мастера"}, status=400)
        try:
            body = await request.json()
            days = int(body.get("days") or 30)
        except Exception:
            return web.json_response({"error": "Укажите корректный срок Pro в днях"}, status=400)
        if days < 1 or days > 3650:
            return web.json_response({"error": "Срок Pro должен быть от 1 до 3650 дней"}, status=400)
        return await _proxy_upstream("POST", f"/api/admin/masters/{master_id}/grant-pro", json_body={"days": days})

    async def api_ban_master(request: web.Request) -> web.Response:
        if not _is_authenticated(request):
            return web.json_response({"error": "Требуется авторизация"}, status=401)
        try:
            master_id = int(request.match_info["id"])
        except ValueError:
            return web.json_response({"error": "Некорректный ID мастера"}, status=400)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Некорректный JSON"}, status=400)
        return await _proxy_upstream(
            "POST",
            f"/api/admin/masters/{master_id}/ban",
            json_body={"banned": bool(body.get("banned", True)), "reason": str(body.get("reason") or "")[:240]},
        )

    async def api_resolve_report(request: web.Request) -> web.Response:
        if not _is_authenticated(request):
            return web.json_response({"error": "Требуется авторизация"}, status=401)
        try:
            report_id = int(request.match_info["id"])
        except ValueError:
            return web.json_response({"error": "Некорректный ID жалобы"}, status=400)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Некорректный JSON"}, status=400)
        return await _proxy_upstream(
            "POST",
            f"/api/admin/reports/{report_id}/resolve",
            json_body={
                "status": str(body.get("status") or "resolved"),
                "ban_master": bool(body.get("ban_master")),
                "delete_review": bool(body.get("delete_review")),
                "ban_reason": str(body.get("ban_reason") or "")[:240],
            },
        )

    async def api_delete_review(request: web.Request) -> web.Response:
        if not _is_authenticated(request):
            return web.json_response({"error": "Требуется авторизация"}, status=401)
        try:
            review_id = int(request.match_info["id"])
        except ValueError:
            return web.json_response({"error": "Некорректный ID отзыва"}, status=400)
        return await _proxy_upstream("DELETE", f"/api/admin/reviews/{review_id}")

    # Routes
    app.router.add_get("/health", health)
    app.router.add_get("/favicon.ico", favicon)
    app.router.add_get("/", index_page)
    app.router.add_get("/api/auth/me", api_auth_me)
    app.router.add_post("/api/auth/login", api_auth_login)
    app.router.add_post("/api/auth/logout", api_auth_logout)
    app.router.add_get("/api/analytics", api_analytics)
    app.router.add_post("/api/masters/{id}/grant-pro", api_grant_pro)
    app.router.add_post("/api/masters/{id}/ban", api_ban_master)
    app.router.add_post("/api/reports/{id}/resolve", api_resolve_report)
    app.router.add_delete("/api/reviews/{id}", api_delete_review)
    app.router.add_static("/static", STATIC_DIR, show_index=False)
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "8090"))
    host = os.environ.get("HOST", "0.0.0.0")
    app = create_analytics_app()
    logger.info("Starting ritm_analytics on %s:%s", host, port)
    web.run_app(app, host=host, port=port, access_log=None)


if __name__ == "__main__":
    main()
