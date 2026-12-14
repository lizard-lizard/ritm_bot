"""REST API and static file server for the Solo-CRM Telegram Mini App."""

from __future__ import annotations

import asyncio
import base64
import calendar
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import hmac
import logging
from pathlib import Path
import re
from typing import Any
from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice
from aiohttp import web

from bot.config import Settings
from bot.db.models import NICHE_PRESETS, WEEKDAY_NAMES_SHORT, AppointmentDetail, Master
from bot.db.repository import CRMRepository, ReviewAlreadyExistsError, SlotConflictError, parse_utc, utc_now
from bot.services.analytics import (
    export_appointments_csv,
    export_clients_csv,
    get_basic_stats,
    get_pro_stats,
)
from bot.services.calendar_sync import (
    build_client_event_ics,
    build_google_calendar_event_url,
    build_master_calendar_urls,
    build_master_ics_feed,
    normalize_ics_url,
    sign_event_ics_token,
    sync_master_external_calendar,
    validate_public_ics_host,
    verify_event_ics_token,
)
from bot.services.freemium import PlanGuard, is_pro, pro_until_str
from bot.services.moderation import (
    REPORT_REASONS,
    check_fields,
    check_slug_moderation,
    sanitize_text,
)
from bot.services.notifications import esc, format_local_dt, safe_send_message
from bot.services.rate_limit import SlidingWindowLimiter
from bot.services.qr_service import (
    build_booking_links,
    build_share_templates,
    make_qr_matrix,
    parse_booking_start_param,
    render_qr_png,
    render_qr_svg,
)
from bot.services.slots import (
    POPULAR_TIMEZONES,
    day_bounds_utc,
    get_available_dates,
    get_available_slots,
    get_zone,
    local_to_utc,
    utc_to_local,
)
from bot.web.auth import AuthError, WebUser, resolve_request_user

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _json_error(message: str, status: int = 400, code: str = "BAD_REQUEST") -> web.Response:
    return web.json_response({"error": message, "code": code}, status=status)


def _serialize_master(m: Master) -> dict[str, Any]:
    now_dt = utc_now()
    return {
        "id": m.id,
        "tg_user_id": m.tg_user_id,
        "slug": m.slug,
        "display_name": m.display_name,
        "business_title": m.business_title,
        "niche": m.niche,
        "bio": m.bio,
        "timezone": m.timezone,
        "slot_step_min": m.slot_step_min,
        "buffer_min": m.buffer_min,
        "auto_confirm": m.auto_confirm,
        "cancel_limit_hours": m.cancel_limit_hours,
        "plan": m.plan,
        "is_pro": is_pro(m, now_dt),
        "pro_until": m.pro_until,
        "pro_until_label": pro_until_str(m),
        "trial_used": m.trial_used,
        "morning_digest_hour": m.morning_digest_hour,
        "is_accepting_bookings": m.is_accepting_bookings,
        "is_archived": m.is_archived,
        "archived_at": m.archived_at,
        "is_banned": m.is_banned,
        "ban_reason": m.ban_reason,
    }


def _serialize_appointment(detail: AppointmentDetail) -> dict[str, Any]:
    a = detail.appointment
    local_dt = utc_to_local(a.start_utc, detail.master_timezone)
    return {
        "id": a.id,
        "master_id": a.master_id,
        "client_id": a.client_id,
        "service_id": a.service_id,
        "service_name": a.service_name,
        "price": a.price,
        "duration_min": a.duration_min,
        "start_utc": a.start_utc,
        "end_utc": a.end_utc,
        "local_date": local_dt.date().isoformat(),
        "local_time": local_dt.strftime("%H:%M"),
        "local_label": format_local_dt(a.start_utc, detail.master_timezone),
        "status": a.status,
        "payment_method": a.payment_method,
        "paid_amount": a.paid_amount,
        "client_comment": a.client_comment,
        "master_note": a.master_note,
        "client_name": detail.client_name,
        "client_phone": detail.client_phone,
        "client_tg_username": detail.client_tg_username,
        "client_tg_user_id": detail.client_tg_user_id,
        "master_name": detail.master_name,
        "master_business_title": detail.master_business_title,
        "master_slug": detail.master_slug,
        "master_timezone": detail.master_timezone,
    }


async def _parse_json(request: web.Request) -> dict[str, Any]:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def create_web_app(
    *,
    repo: CRMRepository,
    settings: Settings,
    plan_guard: PlanGuard,
    bot: Bot | None = None,
) -> web.Application:
    """Build aiohttp.web.Application serving both Mini App static UI and JSON API."""

    @web.middleware
    async def error_middleware(request: web.Request, handler):
        try:
            return await handler(request)
        except AuthError as exc:
            return _json_error(str(exc), status=401, code="UNAUTHORIZED")
        except web.HTTPException:
            raise
        except Exception:
            logger.exception("Unhandled error in Mini App API")
            return _json_error("Внутренняя ошибка сервера", status=500, code="INTERNAL_ERROR")

    @web.middleware
    async def perf_middleware(request: web.Request, handler) -> web.StreamResponse:
        response = await handler(request)
        path = request.path
        if path == "/" or path == "/promo":
            response.headers["Cache-Control"] = "no-cache"
        elif path.startswith("/static/"):
            response.headers["Cache-Control"] = (
                "no-cache"
                if settings.demo_mode
                else "public, max-age=0, must-revalidate"
            )
        accept_enc = request.headers.get("Accept-Encoding", "").lower()
        ctype = (response.content_type or "").lower()
        if response.status == 200 and "gzip" in accept_enc and ctype != "image/png":
            if (
                path == "/"
                or path == "/promo"
                or path.startswith("/api/")
                or path.endswith((".js", ".css", ".html", ".svg", ".json"))
            ):
                response.enable_compression(web.ContentCoding.gzip)
        return response

    app = web.Application(middlewares=[error_middleware, perf_middleware])
    bot_username_cache: dict[str, str] = {"username": ""}
    limiter = SlidingWindowLimiter()

    def _check_rate(action: str, actor_id: int, limit: int, window_sec: int) -> web.Response | None:
        allowed, retry_after = limiter.check_and_hit(action, actor_id, limit=limit, window_sec=window_sec)
        if allowed:
            return None
        resp = _json_error(
            f"Слишком много запросов. Повторите через {retry_after} сек.",
            status=429,
            code="RATE_LIMITED",
        )
        resp.headers["Retry-After"] = str(retry_after)
        return resp

    def _check_not_banned(master: Master) -> web.Response | None:
        if not master.is_banned:
            return None
        suffix = f": {master.ban_reason}" if master.ban_reason else ""
        return _json_error(
            f"Ваш кабинет специалиста ограничен модерацией{suffix}",
            status=403,
            code="ACCOUNT_BANNED",
        )

    async def _moderate_or_error(
        user_id: int,
        *,
        master_id: int | None,
        source: str,
        fields: list[tuple[str, str | None, bool]],
    ) -> web.Response | None:
        mod = check_fields(fields)
        if mod.allowed:
            return None
        await repo.log_moderation_event(
            user_id,
            master_id=master_id,
            source=source,
            field_name=mod.field,
            category=mod.category,
            snippet=mod.matched,
            action="blocked",
        )
        return _json_error(mod.reason, status=400, code="CONTENT_MODERATED")

    async def _get_bot_username() -> str:
        if bot is None:
            return ""
        if not bot_username_cache["username"]:
            try:
                me = await bot.get_me()
                bot_username_cache["username"] = me.username or ""
            except Exception:
                return ""
        return bot_username_cache["username"]

    def _effective_webapp_base(request: web.Request) -> str:
        if settings.webapp_url:
            return settings.webapp_url.rstrip("/")
        proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() or request.scheme or "http"
        host = request.host
        return f"{proto}://{host}" if host else ""

    async def _require_master(request: web.Request) -> tuple[WebUser, Master]:
        user = resolve_request_user(request, settings)
        master = await repo.get_master_by_tg_id(user.tg_user_id)
        if master is None:
            raise web.HTTPNotFound(
                text='{"error":"Профиль мастера не найден","code":"MASTER_NOT_FOUND"}',
                content_type="application/json",
            )
        return user, master

    # ------------------------------------------------------------------
    # Static UI
    # ------------------------------------------------------------------

    def _calendar_secret() -> str:
        return settings.bot_token or "ritm-demo-secret"

    def _enrich_client_calendar_urls(item: dict[str, Any], detail: AppointmentDetail, request: web.Request) -> dict[str, Any]:
        if detail.appointment.status in ("pending", "confirmed"):
            base = _effective_webapp_base(request)
            sig = sign_event_ics_token(detail.appointment.id, _calendar_secret())
            item["calendar_google_url"] = build_google_calendar_event_url(detail)
            item["calendar_ics_url"] = f"{base}/cal/event/{detail.appointment.id}.ics?sig={sig}" if base else ""
        else:
            item["calendar_google_url"] = ""
            item["calendar_ics_url"] = ""
        return item

    async def index_page(_request: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def promo_page(request: web.Request) -> web.Response:
        raw_src = (request.query.get("src") or "promo").strip().lower()
        clean_src = re.sub(r"[^a-z0-9_-]+", "", raw_src)[:32] or "promo"
        bot_username = await _get_bot_username()
        base = _effective_webapp_base(request)
        if bot_username:
            cta_url = f"https://t.me/{bot_username}?start=src_{clean_src}"
        else:
            cta_url = f"{base}/?src={clean_src}" if base else f"/?src={clean_src}"
        canonical = f"{base}/promo" if base else "/promo"
        qr_svg = render_qr_svg(cta_url, style="rounded", include_brand=True)
        html_tpl = (STATIC_DIR / "promo.html").read_text(encoding="utf-8")
        rendered = (
            html_tpl.replace("{{CTA_URL}}", esc(cta_url))
            .replace("{{CANONICAL_URL}}", esc(canonical))
            .replace("{{QR_SVG}}", qr_svg)
        )
        return web.Response(text=rendered, content_type="text/html", charset="utf-8")

    async def cal_master_ics_feed(request: web.Request) -> web.Response:
        token = (request.match_info.get("token") or "").strip()
        master = await repo.get_master_by_calendar_token(token)
        if master is None:
            return web.Response(text="Calendar not found", status=404)
        now_dt = utc_now()
        appts = await repo.list_master_appointments(
            master.id,
            start_from_utc=now_dt - timedelta(days=30),
            start_to_utc=now_dt + timedelta(days=180),
            statuses=("pending", "confirmed", "completed"),
        )
        ics_body = build_master_ics_feed(master, appts)
        return web.Response(
            text=ics_body,
            headers={
                "Content-Type": "text/calendar; charset=utf-8",
                "Content-Disposition": f'inline; filename="ritm_{master.slug}.ics"',
                "Cache-Control": "no-cache, no-store, must-revalidate",
            },
        )

    async def cal_master_subscribe_page(request: web.Request) -> web.Response:
        token = (request.match_info.get("token") or "").strip()
        master = await repo.get_master_by_calendar_token(token)
        if master is None:
            return web.Response(text="Calendar not found", status=404)
        urls = build_master_calendar_urls(master, webapp_base=_effective_webapp_base(request))
        webcal_url = esc(urls["webcal_url"])
        google_url = esc(urls["google_add_url"])
        https_url = esc(urls["https_url"])
        page_html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Подключение календаря — Ритм</title>
  <style>
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif;
      background: #f5f5f7; color: #111113; display: flex; min-height: 100vh;
      align-items: center; justify-content: center; padding: 20px;
    }}
    .card {{
      background: #fff; border: 0.5px solid rgba(17,17,19,.1); border-radius: 18px;
      padding: 26px 22px; max-width: 390px; width: 100%; text-align: center;
      box-shadow: 0 8px 24px rgba(0,0,0,.05);
    }}
    h1 {{ margin: 0 0 8px; font-size: 20px; letter-spacing: -0.02em; }}
    p {{ margin: 0 0 18px; font-size: 14px; color: #6e6e73; line-height: 1.45; }}
    .btn {{
      display: block; text-decoration: none; padding: 12px 16px; border-radius: 11px;
      font-size: 15px; font-weight: 600; margin-bottom: 10px;
    }}
    .primary {{ background: #111113; color: #fff; }}
    .secondary {{ background: #f2f2f7; color: #111113; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Календарь Ритм</h1>
    <p>Подключение расписания <b>{esc(master.display_name)}</b> к Apple или Google Календарю.</p>
    <a class="btn primary" href="{webcal_url}">Открыть в Apple Календаре</a>
    <a class="btn secondary" href="{google_url}">Добавить в Google Календарь</a>
    <a class="btn secondary" href="{https_url}">Скачать .ics файл</a>
  </div>
  <script>
    setTimeout(function () {{
      if (/iPhone|iPad|iPod|Macintosh/i.test(navigator.userAgent)) {{
        window.location.href = "{webcal_url}";
      }}
    }}, 250);
  </script>
</body>
</html>"""
        return web.Response(text=page_html, content_type="text/html", charset="utf-8")

    async def cal_client_event_ics(request: web.Request) -> web.Response:
        raw_id = request.match_info.get("id") or ""
        if not raw_id.isdigit():
            return web.Response(text="Invalid event id", status=400)
        appt_id = int(raw_id)
        sig = (request.query.get("sig") or "").strip()
        if not verify_event_ics_token(appt_id, sig, _calendar_secret()):
            return web.Response(text="Forbidden", status=403)
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None:
            return web.Response(text="Event not found", status=404)
        ics_body = build_client_event_ics(detail)
        return web.Response(
            text=ics_body,
            headers={
                "Content-Type": "text/calendar; charset=utf-8",
                "Content-Disposition": f'inline; filename="ritm_visit_{appt_id}.ics"',
                "Cache-Control": "private, max-age=300",
            },
        )

    async def favicon_empty(_request: web.Request) -> web.Response:
        return web.Response(status=204)

    async def api_health(_request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    # ------------------------------------------------------------------
    # Bootstrap & Onboarding
    # ------------------------------------------------------------------

    async def api_bootstrap(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        raw_master = await repo.get_master_by_tg_id(user.tg_user_id, include_archived=True)
        master = raw_master if (raw_master is not None and not raw_master.is_archived) else None
        archived_master = raw_master if (raw_master is not None and raw_master.is_archived) else None
        client_masters = await repo.list_client_masters(user.tg_user_id)

        slug_param = (request.query.get("slug") or "").strip()
        service_id_param: int | None = None
        acquisition_source: str | None = None
        raw_svc_q = (request.query.get("service_id") or "").strip()
        if raw_svc_q.isdigit() and int(raw_svc_q) > 0:
            service_id_param = int(raw_svc_q)

        raw_src_q = (request.query.get("src") or "").strip().lower()
        if raw_src_q:
            acquisition_source = re.sub(r"[^a-z0-9_-]+", "", raw_src_q)[:32] or None

        if user.start_param:
            if user.start_param.startswith("src_"):
                cleaned_s = re.sub(r"[^a-z0-9_-]+", "", user.start_param[4:].strip().lower())[:32]
                if cleaned_s:
                    acquisition_source = cleaned_s
            else:
                p_slug, p_svc_id = parse_booking_start_param(user.start_param)
                if not slug_param and p_slug:
                    slug_param = p_slug
                if service_id_param is None and p_svc_id is not None:
                    service_id_param = p_svc_id

        usage = None
        if master is not None:
            raw_usage = await plan_guard.get_usage_summary(master)
            usage = {
                k: {"current": v[0], "limit": v[1]} for k, v in raw_usage.items()
            }

        bot_username = await _get_bot_username()
        return web.json_response(
            {
                "user": {
                    "tg_user_id": user.tg_user_id,
                    "full_name": user.full_name,
                    "username": user.username,
                },
                "master": _serialize_master(master) if master else None,
                "archived_master": _serialize_master(archived_master) if archived_master else None,
                "usage": usage,
                "client_masters": [_serialize_master(m) for m in client_masters],
                "target_slug": slug_param or None,
                "target_service_id": service_id_param,
                "acquisition_source": acquisition_source,
                "demo_mode": settings.demo_mode,
                "bot_username": bot_username,
                "webapp_url": settings.webapp_url,
                "timezones": [{"id": tz_id, "label": lbl} for tz_id, lbl in POPULAR_TIMEZONES],
                "niches": [
                    {
                        "key": p.key,
                        "label": p.label,
                        "default_title": p.default_title,
                        "default_bio": p.default_bio,
                        "starter_services": [
                            {"name": s.name, "duration_min": s.duration_min, "price": s.price}
                            for s in p.starter_services
                        ],
                    }
                    for p in NICHE_PRESETS.values()
                ],
                "pro_config": {
                    "price_stars": settings.pro_price_stars,
                    "price_rub": settings.pro_price_rub,
                    "duration_days": settings.pro_duration_days,
                    "trial_days": settings.trial_days,
                },
            }
        )

    async def api_onboard(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        existing_any = await repo.get_master_by_tg_id(user.tg_user_id, include_archived=True)
        if existing_any is not None and existing_any.is_banned:
            ban_err = _check_not_banned(existing_any)
            assert ban_err is not None
            return ban_err

        body = await _parse_json(request)
        niche = str(body.get("niche") or "other")
        if niche not in NICHE_PRESETS:
            niche = "other"
        display_name = sanitize_text(str(body.get("display_name") or user.full_name), max_len=60)
        if len(display_name) < 2:
            return _json_error("Имя должно содержать минимум 2 символа")
        business_title = sanitize_text(str(body.get("business_title") or ""), max_len=80)
        bio = sanitize_text(str(body.get("bio") or ""), max_len=400, multiline=True)
        tz_name = str(body.get("timezone") or "Europe/Moscow").strip()

        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=None,
            source="onboard",
            fields=[
                ("Имя мастера", display_name, False),
                ("Специализация", business_title, False),
                ("Описание", bio, True),
            ],
        )
        if mod_err is not None:
            return mod_err

        acquisition_source = str(body.get("acquisition_source") or "").strip().lower()[:32]
        master = await repo.create_master(
            tg_user_id=user.tg_user_id,
            display_name=display_name,
            business_title=business_title,
            niche=niche,
            bio=bio,
            timezone_name=tz_name,
            add_starter_services=True,
            acquisition_source=acquisition_source,
        )
        bot_username = await _get_bot_username()
        links = build_booking_links(
            master.slug,
            bot_username=bot_username,
            webapp_url=_effective_webapp_base(request),
        )
        return web.json_response(
            {
                "master": _serialize_master(master),
                "links": links,
                "qr_matrix": make_qr_matrix(links["primary"]),
            },
            status=201,
        )

    # ------------------------------------------------------------------
    # Master Dashboard & Profile
    # ------------------------------------------------------------------

    async def api_master_dashboard(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        now_dt = utc_now()
        local_today = now_dt.astimezone(get_zone(master.timezone)).date()
        day_start, day_end = day_bounds_utc(local_today, master.timezone)
        today_appts = await repo.list_master_appointments(
            master.id,
            start_from_utc=day_start,
            start_to_utc=day_end,
            statuses=("pending", "confirmed", "completed"),
        )
        pending_appts = await repo.list_master_appointments(
            master.id,
            start_from_utc=now_dt - timedelta(days=1),
            statuses=("pending",),
        )
        raw_usage = await plan_guard.get_usage_summary(master, now_dt)
        basic = await get_basic_stats(repo, master, now_dt)
        upcoming_count = await repo.count_master_upcoming_appointments(master.id, now_dt)
        rating_avg, reviews_count = await repo.get_master_rating_summary(master.id)
        bot_username = await _get_bot_username()
        links = build_booking_links(
            master.slug,
            bot_username=bot_username,
            webapp_url=_effective_webapp_base(request),
        )

        return web.json_response(
            {
                "master": _serialize_master(master),
                "today_count": len(today_appts),
                "pending_count": len(pending_appts),
                "upcoming_count": upcoming_count,
                "rating_avg": rating_avg,
                "reviews_count": reviews_count,
                "month_revenue": basic.revenue,
                "month_bookings": basic.total_bookings,
                "usage": {k: {"current": v[0], "limit": v[1]} for k, v in raw_usage.items()},
                "links": links,
                "qr_matrix": make_qr_matrix(links["primary"]),
            }
        )

    async def api_master_links(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        services = await repo.list_services(master.id, active_only=True)
        bot_username = await _get_bot_username()
        webapp_base = _effective_webapp_base(request)
        links = build_booking_links(master.slug, bot_username=bot_username, webapp_url=webapp_base)

        svc_items = []
        for svc in services:
            s_links = build_booking_links(
                master.slug,
                bot_username=bot_username,
                webapp_url=webapp_base,
                service_id=svc.id,
            )
            svc_items.append(
                {
                    "id": svc.id,
                    "name": svc.name,
                    "price": svc.price,
                    "duration_min": svc.duration_min,
                    "links": s_links,
                    "qr_matrices": {
                        "bot": make_qr_matrix(s_links["bot"]) if s_links["bot"] else None,
                        "webapp": make_qr_matrix(s_links["webapp"]),
                    },
                }
            )

        return web.json_response(
            {
                "master": _serialize_master(master),
                "bot_username": bot_username,
                "links": links,
                "qr_matrices": {
                    "bot": make_qr_matrix(links["bot"]) if links["bot"] else None,
                    "webapp": make_qr_matrix(links["webapp"]),
                },
                "services": svc_items,
                "templates": build_share_templates(master, url=links["primary"]),
                "can_send_to_chat": bot is not None,
                "show_branding": plan_guard.show_branding(master),
            }
        )

    async def api_master_qr(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        fmt = (request.query.get("format") or "svg").strip().lower()
        target = (request.query.get("target") or "").strip().lower()
        style = (request.query.get("style") or "rounded").strip().lower()
        brand = (request.query.get("brand") or "1").strip() != "0"
        download = (request.query.get("download") or "0").strip() == "1"
        raw_svc_id = (request.query.get("service_id") or "").strip()

        svc_id: int | None = None
        if raw_svc_id:
            try:
                svc_id = int(raw_svc_id)
            except ValueError:
                return _json_error("Некорректный ID услуги", status=400, code="BAD_REQUEST")
            svc = await repo.get_service(svc_id, master.id)
            if svc is None:
                return _json_error("Услуга не найдена", status=404, code="NOT_FOUND")

        bot_username = await _get_bot_username()
        links = build_booking_links(
            master.slug,
            bot_username=bot_username,
            webapp_url=_effective_webapp_base(request),
            service_id=svc_id,
        )
        url = links["webapp"] if (target == "webapp" or not links["bot"]) else links["bot"]
        suffix = f"_{svc_id}" if svc_id else ""
        headers: dict[str, str] = {"Cache-Control": "private, max-age=300"}

        if fmt == "png":
            png_bytes = render_qr_png(url, scale=12, border=4)
            if download:
                headers["Content-Disposition"] = f'attachment; filename="ritm_qr_{master.slug}{suffix}.png"'
            return web.Response(body=png_bytes, content_type="image/png", headers=headers)

        svg_text = render_qr_svg(url, style=style, include_brand=brand)
        if download:
            headers["Content-Disposition"] = f'attachment; filename="ritm_qr_{master.slug}{suffix}.svg"'
        return web.Response(text=svg_text, content_type="image/svg+xml", charset="utf-8", headers=headers)

    async def api_master_slug_patch(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        rate_err = _check_rate("profile_edit", user.tg_user_id, 30, 300)
        if rate_err is not None:
            return rate_err
        body = await _parse_json(request)
        raw_slug = str(body.get("slug") or "")
        slug_mod = check_slug_moderation(raw_slug)
        if not slug_mod.allowed:
            await repo.log_moderation_event(
                user.tg_user_id,
                master_id=master.id,
                source="slug",
                field_name="slug",
                category=slug_mod.category,
                snippet=slug_mod.matched,
                action="blocked",
            )
            return _json_error(slug_mod.reason, status=400, code="CONTENT_MODERATED")
        ok, err_msg, updated = await repo.update_master_slug(master.id, raw_slug)
        if not ok or updated is None:
            code = "SLUG_TAKEN" if "занят" in err_msg else "INVALID_SLUG"
            return _json_error(err_msg, status=409 if code == "SLUG_TAKEN" else 400, code=code)
        bot_username = await _get_bot_username()
        links = build_booking_links(
            updated.slug,
            bot_username=bot_username,
            webapp_url=_effective_webapp_base(request),
        )
        return web.json_response(
            {
                "master": _serialize_master(updated),
                "links": links,
                "qr_matrix": make_qr_matrix(links["primary"]),
            }
        )

    async def api_master_qr_send(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        body = await _parse_json(request)
        target = str(body.get("target") or "").strip().lower()
        raw_svc_id = body.get("service_id")

        svc = None
        if raw_svc_id is not None and raw_svc_id != "":
            try:
                svc_id = int(raw_svc_id)
            except (TypeError, ValueError):
                return _json_error("Некорректный ID услуги", status=400, code="BAD_REQUEST")
            svc = await repo.get_service(svc_id, master.id)
            if svc is None:
                return _json_error("Услуга не найдена", status=404, code="NOT_FOUND")

        bot_username = await _get_bot_username()
        links = build_booking_links(
            master.slug,
            bot_username=bot_username,
            webapp_url=_effective_webapp_base(request),
            service_id=svc.id if svc else None,
        )
        url = links["webapp"] if (target == "webapp" or not links["bot"]) else links["bot"]

        image_b64 = body.get("image_base64")
        if isinstance(image_b64, str) and image_b64.strip():
            raw_b64 = image_b64.strip()
            if raw_b64.startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1] if "," in raw_b64 else ""
            try:
                png_bytes = base64.b64decode(raw_b64, validate=True)
            except Exception:
                return _json_error("Некорректный формат изображения PNG", status=400, code="BAD_IMAGE")
            if len(png_bytes) > 2_000_000 or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                return _json_error("Изображение должно быть корректным PNG до 2 МБ", status=400, code="BAD_IMAGE")
        else:
            png_bytes = render_qr_png(url, scale=12, border=4)

        if bot is None and settings.demo_mode:
            return web.json_response(
                {
                    "sent": False,
                    "simulated": True,
                    "message": "В демо-режиме отправка в Telegram отключена — используйте скачивание PNG.",
                }
            )
        if bot is None:
            return _json_error("Бот не подключён для отправки сообщения", status=503)

        title_line = (
            f"QR-визитка для услуги «{esc(svc.name)}» ({svc.price} ₽)"
            if svc is not None
            else "QR-визитка для онлайн-записи"
        )
        caption = f"🪪 <b>{title_line}</b>\n\n<code>{esc(url)}</code>"
        try:
            await bot.send_photo(
                chat_id=master.tg_user_id,
                photo=BufferedInputFile(png_bytes, filename=f"ritm_qr_{master.slug}.png"),
                caption=caption,
            )
        except Exception as exc:
            logger.warning("Failed to send QR photo to master=%s: %s", master.tg_user_id, exc)
            return _json_error(
                "Не удалось отправить изображение в чат бота. Откройте диалог с ботом и повторите.",
                status=502,
            )
        return web.json_response({"sent": True, "message": "QR-визитка отправлена в чат бота"})

    async def api_master_profile_patch(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        rate_err = _check_rate("profile_edit", user.tg_user_id, 30, 300)
        if rate_err is not None:
            return rate_err
        body = await _parse_json(request)

        display_name = body.get("display_name")
        business_title = body.get("business_title")
        bio = body.get("bio")
        tz_name = body.get("timezone")
        if any(v is not None for v in (display_name, business_title, bio, tz_name)):
            clean_name = sanitize_text(str(display_name), max_len=60) if display_name is not None else None
            clean_title = sanitize_text(str(business_title), max_len=80) if business_title is not None else None
            clean_bio = sanitize_text(str(bio), max_len=400, multiline=True) if bio is not None else None
            if clean_name is not None and len(clean_name) < 2:
                return _json_error("Имя должно содержать минимум 2 символа")
            if clean_title is not None and len(clean_title) < 2:
                return _json_error("Специализация должна содержать минимум 2 символа")
            mod_err = await _moderate_or_error(
                user.tg_user_id,
                master_id=master.id,
                source="profile",
                fields=[
                    ("Имя мастера", clean_name, False),
                    ("Специализация", clean_title, False),
                    ("Описание", clean_bio, True),
                ],
            )
            if mod_err is not None:
                return mod_err
            master = await repo.update_master_profile(
                master.id,
                display_name=clean_name,
                business_title=clean_title,
                bio=clean_bio,
                timezone_name=str(tz_name) if tz_name is not None else None,
            ) or master

        slot_step = body.get("slot_step_min")
        buffer_min = body.get("buffer_min")
        auto_confirm = body.get("auto_confirm")
        cancel_limit = body.get("cancel_limit_hours")
        digest_hour = body.get("morning_digest_hour")
        if any(v is not None for v in (slot_step, buffer_min, auto_confirm, cancel_limit, digest_hour)):
            try:
                step_val = int(slot_step) if slot_step is not None else None
                buf_val = int(buffer_min) if buffer_min is not None else None
                can_val = int(cancel_limit) if cancel_limit is not None else None
                dig_val = int(digest_hour) if digest_hour is not None else None
            except (TypeError, ValueError):
                return _json_error("Некорректные числовые параметры настроек")
            if step_val is not None and not (5 <= step_val <= 120):
                return _json_error("Шаг слотов должен быть от 5 до 120 минут")
            if buf_val is not None and not (0 <= buf_val <= 120):
                return _json_error("Перерыв должен быть от 0 до 120 минут")
            if can_val is not None and not (0 <= can_val <= 72):
                return _json_error("Лимит отмены должен быть от 0 до 72 часов")
            if dig_val is not None and not (0 <= dig_val <= 23):
                return _json_error("Час утренней сводки должен быть от 0 до 23")
            master = await repo.update_master_settings(
                master.id,
                slot_step_min=step_val,
                buffer_min=buf_val,
                auto_confirm=bool(auto_confirm) if auto_confirm is not None else None,
                cancel_limit_hours=can_val,
                morning_digest_hour=dig_val,
            ) or master

        if "is_accepting_bookings" in body:
            master = await repo.set_master_accepting_bookings(
                master.id, bool(body["is_accepting_bookings"])
            ) or master

        return web.json_response({"master": _serialize_master(master)})

    async def api_master_change_niche(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        body = await _parse_json(request)
        niche = str(body.get("niche") or "").strip()
        if niche not in NICHE_PRESETS:
            return _json_error("Выберите корректную сферу деятельности")

        raw_title = body.get("business_title")
        business_title: str | None = None
        if raw_title is not None:
            business_title = sanitize_text(str(raw_title), max_len=80)
            if len(business_title) < 2:
                return _json_error("Специализация должна содержать минимум 2 символа")

        raw_bio = body.get("bio")
        bio: str | None = sanitize_text(str(raw_bio), max_len=400, multiline=True) if raw_bio is not None else None
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=master.id,
            source="change_niche",
            fields=[("Специализация", business_title, False), ("Описание", bio, True)],
        )
        if mod_err is not None:
            return mod_err
        replace_services = bool(body.get("replace_services"))

        updated = await repo.change_master_niche(
            master.id,
            niche=niche,
            business_title=business_title,
            bio=bio,
            replace_services=replace_services,
        )
        assert updated is not None
        services = await repo.list_services(updated.id, active_only=True)
        return web.json_response(
            {
                "master": _serialize_master(updated),
                "services": [asdict(s) for s in services],
            }
        )

    async def api_master_archive(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        body = await _parse_json(request)
        cancel_upcoming = bool(body.get("cancel_upcoming"))
        archived, cancelled = await repo.archive_master(master.id, cancel_upcoming=cancel_upcoming)
        assert archived is not None

        if bot and cancelled:
            for detail in cancelled:
                if not detail.client_tg_user_id:
                    continue
                dt_str = format_local_dt(detail.appointment.start_utc, detail.master_timezone)
                await safe_send_message(
                    bot,
                    detail.client_tg_user_id,
                    f"🚫 <b>Запись отменена</b>\n\n"
                    f"👩‍💼 {esc(detail.master_name)} временно закрыл(а) кабинет специалиста.\n"
                    f"💼 {esc(detail.appointment.service_name)} · {dt_str}",
                )

        return web.json_response(
            {
                "archived": True,
                "cancelled_count": len(cancelled),
                "archived_master": _serialize_master(archived),
            }
        )

    async def api_master_restore(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        existing_any = await repo.get_master_by_tg_id(user.tg_user_id, include_archived=True)
        if existing_any is not None and existing_any.is_banned:
            ban_err = _check_not_banned(existing_any)
            assert ban_err is not None
            return ban_err
        body = await _parse_json(request)
        niche = str(body.get("niche") or "").strip() or None
        if niche is not None and niche not in NICHE_PRESETS:
            return _json_error("Выберите корректную сферу деятельности")

        raw_title = body.get("business_title")
        business_title: str | None = None
        if raw_title is not None:
            business_title = sanitize_text(str(raw_title), max_len=80)
            if len(business_title) < 2:
                return _json_error("Специализация должна содержать минимум 2 символа")

        raw_bio = body.get("bio")
        bio: str | None = sanitize_text(str(raw_bio), max_len=400, multiline=True) if raw_bio is not None else None
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=existing_any.id if existing_any else None,
            source="restore",
            fields=[("Специализация", business_title, False), ("Описание", bio, True)],
        )
        if mod_err is not None:
            return mod_err
        replace_services = bool(body.get("replace_services"))

        restored = await repo.restore_master(
            user.tg_user_id,
            niche=niche,
            business_title=business_title,
            bio=bio,
            replace_services=replace_services,
        )
        if restored is None:
            return _json_error("Архивный кабинет специалиста не найден", status=404, code="NOT_FOUND")
        return web.json_response({"master": _serialize_master(restored)})

    # ------------------------------------------------------------------
    # Services CRUD
    # ------------------------------------------------------------------

    async def api_services_list(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        services = await repo.list_services(master.id)
        return web.json_response({"services": [asdict(s) for s in services]})

    async def api_services_create(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        rate_err = _check_rate("profile_edit", user.tg_user_id, 30, 300)
        if rate_err is not None:
            return rate_err
        gate = await plan_guard.can_add_service(master)
        if not gate.allowed:
            return _json_error(gate.reason, status=402, code="LIMIT_REACHED")

        body = await _parse_json(request)
        name = sanitize_text(str(body.get("name") or ""), max_len=80)
        if len(name) < 2 or len(name) > 80:
            return _json_error("Название услуги должно быть от 2 до 80 символов")
        desc = sanitize_text(str(body.get("description") or ""), max_len=300, multiline=True)
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=master.id,
            source="service_create",
            fields=[("Название услуги", name, False), ("Описание услуги", desc, False)],
        )
        if mod_err is not None:
            return mod_err
        try:
            duration_min = int(body.get("duration_min", 60))
            price = int(body.get("price", 0))
        except (TypeError, ValueError):
            return _json_error("Неверная длительность или цена")
        if not (10 <= duration_min <= 600) or price < 0:
            return _json_error("Длительность от 10 до 600 мин, цена >= 0")

        svc = await repo.create_service(
            master.id,
            name=name,
            duration_min=duration_min,
            price=price,
            description=desc,
        )
        return web.json_response({"service": asdict(svc)}, status=201)

    async def api_services_patch(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        rate_err = _check_rate("profile_edit", user.tg_user_id, 30, 300)
        if rate_err is not None:
            return rate_err
        svc_id = int(request.match_info["id"])
        svc = await repo.get_service(svc_id, master.id)
        if svc is None:
            return _json_error("Услуга не найдена", status=404, code="NOT_FOUND")
        body = await _parse_json(request)

        if "is_active" in body and bool(body["is_active"]) != svc.is_active:
            if bool(body["is_active"]):
                gate = await plan_guard.can_add_service(master)
                if not gate.allowed:
                    return _json_error(gate.reason, status=402, code="LIMIT_REACHED")
            svc = await repo.toggle_service(svc.id, master.id) or svc

        name = sanitize_text(str(body["name"]), max_len=80) if "name" in body else None
        if name is not None and (len(name) < 2 or len(name) > 80):
            return _json_error("Название услуги должно быть от 2 до 80 символов")
        try:
            duration = int(body["duration_min"]) if "duration_min" in body else None
            price = int(body["price"]) if "price" in body else None
        except (TypeError, ValueError):
            return _json_error("Неверная длительность или цена")
        if duration is not None and not (10 <= duration <= 600):
            return _json_error("Длительность должна быть от 10 до 600 минут")
        if price is not None and price < 0:
            return _json_error("Цена не может быть отрицательной")
        desc = sanitize_text(str(body["description"]), max_len=300, multiline=True) if "description" in body else None
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=master.id,
            source="service_edit",
            fields=[("Название услуги", name, False), ("Описание услуги", desc, False)],
        )
        if mod_err is not None:
            return mod_err
        if any(v is not None for v in (name, duration, price, desc)):
            svc = await repo.update_service(
                svc.id,
                master.id,
                name=name,
                duration_min=duration,
                price=price,
                description=desc,
            ) or svc
        return web.json_response({"service": asdict(svc)})

    async def api_services_delete(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        svc_id = int(request.match_info["id"])
        deleted = await repo.delete_service(svc_id, master.id)
        return web.json_response({"deleted": deleted})

    # ------------------------------------------------------------------
    # Schedule & Blocks
    # ------------------------------------------------------------------

    async def api_schedule_get(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        hours = await repo.get_working_hours(master.id)
        blocks = await repo.list_blocked_slots(master.id)
        return web.json_response(
            {
                "working_hours": [asdict(w) for w in hours],
                "blocked_slots": [asdict(b) for b in blocks],
            }
        )

    async def api_schedule_put(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        weekday = int(request.match_info["weekday"])
        if not (0 <= weekday <= 6):
            return _json_error("weekday должен быть от 0 до 6")
        body = await _parse_json(request)
        is_working = bool(body.get("is_working", True))
        start_time = str(body.get("start_time") or "10:00")
        end_time = str(body.get("end_time") or "20:00")
        break_start = body.get("break_start") or None
        break_end = body.get("break_end") or None
        if not (_TIME_RE.match(start_time) and _TIME_RE.match(end_time)) or start_time >= end_time:
            return _json_error("Укажите корректные рабочие часы ЧЧ:ММ")
        if (break_start and not break_end) or (break_end and not break_start):
            return _json_error("Укажите начало и конец перерыва")
        if break_start and break_end:
            if not (_TIME_RE.match(str(break_start)) and _TIME_RE.match(str(break_end))) or str(break_start) >= str(break_end):
                return _json_error("Неверный интервал перерыва")

        wh = await repo.upsert_working_hours(
            master.id,
            weekday,
            is_working=is_working,
            start_time=start_time,
            end_time=end_time,
            break_start=str(break_start) if break_start else None,
            break_end=str(break_end) if break_end else None,
        )
        return web.json_response({"day": asdict(wh)})

    async def api_blocks_create(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        body = await _parse_json(request)
        block_date = str(body.get("block_date") or "").strip()
        try:
            date.fromisoformat(block_date)
        except ValueError:
            return _json_error("Дата должна быть в формате ГГГГ-ММ-ДД")
        start_time = body.get("start_time") or None
        end_time = body.get("end_time") or None
        if start_time or end_time:
            if not (start_time and end_time and _TIME_RE.match(str(start_time)) and _TIME_RE.match(str(end_time)) and str(start_time) < str(end_time)):
                return _json_error("Неверный интервал времени блокировки")
        reason = sanitize_text(str(body.get("reason") or ""), max_len=100)
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=master.id,
            source="block_reason",
            fields=[("Причина блокировки", reason, False)],
        )
        if mod_err is not None:
            return mod_err
        blk = await repo.add_blocked_slot(
            master.id,
            block_date=block_date,
            start_time=str(start_time) if start_time else None,
            end_time=str(end_time) if end_time else None,
            reason=reason,
        )
        return web.json_response({"block": asdict(blk)}, status=201)

    async def api_blocks_delete(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        block_id = int(request.match_info["id"])
        await repo.delete_blocked_slot(block_id, master.id)
        return web.json_response({"ok": True})

    # ------------------------------------------------------------------
    # Appointments (Master)
    # ------------------------------------------------------------------

    async def api_master_calendar_sync_get(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        urls = build_master_calendar_urls(master, webapp_base=_effective_webapp_base(request))
        events_count = await repo.count_external_calendar_events(master.id)
        return web.json_response(
            {
                "export": urls,
                "external": {
                    "url": master.external_ics_url,
                    "synced_at": master.external_ics_synced_at,
                    "error": master.external_ics_error,
                    "events_count": events_count,
                },
            }
        )

    async def api_master_calendar_token_rotate(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        updated = await repo.rotate_master_calendar_token(master.id)
        assert updated is not None
        urls = build_master_calendar_urls(updated, webapp_base=_effective_webapp_base(request))
        return web.json_response({"export": urls})

    async def api_master_calendar_external_put(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        rate_err = _check_rate("cal_sync", user.tg_user_id, 15, 600)
        if rate_err is not None:
            return rate_err
        body = await _parse_json(request)
        raw_url = str(body.get("url") or "").strip()
        if not raw_url:
            await repo.clear_external_calendar_events(master.id)
            updated = await repo.update_master_external_ics(master.id, url="", clear_synced=True, error="")
            assert updated is not None
            return web.json_response(
                {
                    "ok": True,
                    "external": {
                        "url": "",
                        "synced_at": None,
                        "error": "",
                        "events_count": 0,
                    },
                }
            )
        ok_url, norm_url, url_err = normalize_ics_url(raw_url)
        if not ok_url:
            return _json_error(url_err, status=400, code="INVALID_ICS_URL")
        ok_host, host_err = await validate_public_ics_host(norm_url)
        if not ok_host:
            return _json_error(host_err, status=400, code="INVALID_ICS_URL")

        updated = await repo.update_master_external_ics(master.id, url=norm_url, error="")
        assert updated is not None
        ok_sync, count, sync_err = await sync_master_external_calendar(repo, updated)
        fresh = await repo.get_master_by_id(master.id)
        assert fresh is not None
        return web.json_response(
            {
                "ok": ok_sync,
                "error": sync_err,
                "external": {
                    "url": fresh.external_ics_url,
                    "synced_at": fresh.external_ics_synced_at,
                    "error": fresh.external_ics_error,
                    "events_count": count if ok_sync else await repo.count_external_calendar_events(master.id),
                },
            }
        )

    async def api_master_calendar_external_sync(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        rate_err = _check_rate("cal_sync", user.tg_user_id, 10, 600)
        if rate_err is not None:
            return rate_err
        if not master.external_ics_url:
            return _json_error("Сначала укажите ссылку на внешний календарь", status=400)
        ok_sync, count, sync_err = await sync_master_external_calendar(repo, master)
        fresh = await repo.get_master_by_id(master.id)
        assert fresh is not None
        return web.json_response(
            {
                "ok": ok_sync,
                "error": sync_err,
                "external": {
                    "url": fresh.external_ics_url,
                    "synced_at": fresh.external_ics_synced_at,
                    "error": fresh.external_ics_error,
                    "events_count": count if ok_sync else await repo.count_external_calendar_events(master.id),
                },
            }
        )

    async def api_master_appointments(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        tab = request.query.get("tab", "today")
        now_dt = utc_now()
        local_today = now_dt.astimezone(get_zone(master.timezone)).date()
        if tab == "today":
            s, e = day_bounds_utc(local_today, master.timezone)
            items = await repo.list_master_appointments(
                master.id, start_from_utc=s, start_to_utc=e, statuses=("pending", "confirmed", "completed", "no_show")
            )
        elif tab == "tomorrow":
            s, e = day_bounds_utc(local_today + timedelta(days=1), master.timezone)
            items = await repo.list_master_appointments(master.id, start_from_utc=s, start_to_utc=e, statuses=("pending", "confirmed"))
        elif tab == "week":
            s, _ = day_bounds_utc(local_today, master.timezone)
            _, e = day_bounds_utc(local_today + timedelta(days=6), master.timezone)
            items = await repo.list_master_appointments(master.id, start_from_utc=s, start_to_utc=e, statuses=("pending", "confirmed"))
        elif tab == "pending":
            items = await repo.list_master_appointments(master.id, start_from_utc=now_dt - timedelta(days=1), statuses=("pending",))
        else:
            items = await repo.list_master_appointments(master.id, descending=True, limit=40)
        return web.json_response({"appointments": [_serialize_appointment(d) for d in items]})

    async def api_master_calendar(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        tz = get_zone(master.timezone)
        now_dt = utc_now()
        local_today = now_dt.astimezone(tz).date()

        month_raw = (request.query.get("month") or "").strip()
        if month_raw:
            try:
                year, month = map(int, month_raw.split("-"))
                if not (2000 <= year <= 2100 and 1 <= month <= 12):
                    raise ValueError
            except ValueError:
                return _json_error("Параметр month должен быть в формате ГГГГ-ММ")
        else:
            year, month = local_today.year, local_today.month

        _, num_days = calendar.monthrange(year, month)
        month_start_local = datetime(year, month, 1, 0, 0, 0, tzinfo=tz)
        next_month_local = (
            datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=tz)
            if month == 12
            else datetime(year, month + 1, 1, 0, 0, 0, tzinfo=tz)
        )
        month_start_utc = month_start_local.astimezone(timezone.utc)
        month_end_utc = next_month_local.astimezone(timezone.utc)

        month_appts = await repo.list_master_appointments(
            master.id,
            start_from_utc=month_start_utc,
            start_to_utc=month_end_utc,
        )
        pending_all = await repo.list_master_appointments(
            master.id,
            start_from_utc=now_dt - timedelta(days=1),
            statuses=("pending",),
        )
        wh_list = await repo.get_working_hours(master.id)
        wh_by_wd = {w.weekday: w.is_working for w in wh_list}

        month_prefix = f"{year:04d}-{month:02d}"
        blocks = await repo.list_blocked_slots(
            master.id,
            from_date=f"{month_prefix}-01",
            to_date=f"{month_prefix}-{num_days:02d}",
        )
        full_blocked_dates = {b.block_date for b in blocks if b.start_time is None or b.end_time is None}

        days: dict[str, dict[str, Any]] = {}
        for day_num in range(1, num_days + 1):
            d = date(year, month, day_num)
            d_iso = d.isoformat()
            days[d_iso] = {
                "confirmed": 0,
                "pending": 0,
                "completed": 0,
                "revenue": 0,
                "is_working": bool(wh_by_wd.get(d.weekday(), True)),
                "is_blocked": d_iso in full_blocked_dates,
            }

        month_revenue = 0
        month_bookings = 0
        for detail in month_appts:
            a = detail.appointment
            local_dt = utc_to_local(a.start_utc, master.timezone)
            d_iso = local_dt.date().isoformat()
            if d_iso not in days:
                continue
            bucket = days[d_iso]
            if a.status == "confirmed":
                bucket["confirmed"] += 1
                month_bookings += 1
            elif a.status == "pending":
                bucket["pending"] += 1
                month_bookings += 1
            elif a.status == "completed":
                amt = a.paid_amount if a.paid_amount is not None else a.price
                bucket["completed"] += 1
                bucket["revenue"] += amt
                month_revenue += amt
                month_bookings += 1
            elif a.status == "no_show":
                month_bookings += 1

        return web.json_response(
            {
                "month": month_prefix,
                "today": local_today.isoformat(),
                "days": days,
                "appointments": [_serialize_appointment(d) for d in month_appts],
                "pending_appointments": [_serialize_appointment(d) for d in pending_all],
                "month_revenue": month_revenue,
                "month_bookings": month_bookings,
            }
        )

    async def api_master_appointment_create(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        gate = await plan_guard.can_create_booking(master)
        if not gate.allowed:
            return _json_error(gate.reason, status=402, code="LIMIT_REACHED")

        body = await _parse_json(request)
        try:
            client_id = int(body["client_id"])
            service_id = int(body["service_id"])
            target_date = date.fromisoformat(str(body["date"]))
            hhmm = str(body["time"])
        except Exception:
            return _json_error("Укажите клиента, услугу, дату и время")
        if not _TIME_RE.match(hhmm):
            return _json_error("Неверный формат времени")

        client = await repo.get_client(client_id, master.id)
        svc = await repo.get_service(service_id, master.id)
        if client is None or svc is None:
            return _json_error("Клиент или услуга не найдены", status=404, code="NOT_FOUND")

        start_utc = local_to_utc(target_date, hhmm, master.timezone)
        end_utc = start_utc + timedelta(minutes=svc.duration_min)
        try:
            appt = await repo.create_appointment(
                master_id=master.id,
                client_id=client.id,
                service_id=svc.id,
                service_name=svc.name,
                price=svc.price,
                duration_min=svc.duration_min,
                start_utc=start_utc,
                end_utc=end_utc,
                status="confirmed",
                master_note=str(body.get("master_note") or "")[:300],
                buffer_min=master.buffer_min,
            )
        except SlotConflictError:
            return _json_error("Выбранное время пересекается с другой записью", status=409, code="SLOT_CONFLICT")

        detail = await repo.get_appointment_detail(appt.id)
        assert detail is not None
        if bot and detail.client_tg_user_id:
            dt_str = format_local_dt(appt.start_utc, master.timezone)
            await safe_send_message(
                bot,
                detail.client_tg_user_id,
                f"📅 <b>Мастер {esc(master.display_name)} записал вас на визит</b>\n\n"
                f"💼 {esc(svc.name)} — {svc.price} ₽\n🕒 {dt_str}",
            )
        return web.json_response({"appointment": _serialize_appointment(detail)}, status=201)

    async def api_master_appointment_confirm(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.appointment.master_id != master.id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        updated = await repo.update_appointment_status(appt_id, "confirmed")
        assert updated is not None
        if bot and updated.client_tg_user_id:
            dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
            await safe_send_message(
                bot,
                updated.client_tg_user_id,
                f"✅ <b>Запись подтверждена!</b>\n\n👩‍💼 {esc(updated.master_name)} ждёт вас {dt_str}\n💼 {esc(updated.appointment.service_name)}",
            )
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    async def api_master_appointment_complete(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.appointment.master_id != master.id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        body = await _parse_json(request)
        method = str(body.get("payment_method") or "cash")
        if method not in ("cash", "card", "transfer", "free"):
            method = "cash"
        try:
            paid_amount = 0 if method == "free" else int(body.get("paid_amount", detail.appointment.price))
        except (TypeError, ValueError):
            return _json_error("Неверная сумма оплаты")
        if paid_amount < 0:
            return _json_error("Сумма оплаты не может быть отрицательной")
        updated = await repo.complete_and_pay_appointment(appt_id, payment_method=method, paid_amount=paid_amount)
        assert updated is not None
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    async def api_master_appointment_reschedule(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.appointment.master_id != master.id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        if detail.appointment.status not in ("pending", "confirmed"):
            return _json_error("Можно переносить только активные записи")

        body = await _parse_json(request)
        try:
            target_date = date.fromisoformat(str(body.get("date") or ""))
            hhmm = str(body.get("time") or "")
        except ValueError:
            return _json_error("Укажите корректную дату ГГГГ-ММ-ДД")
        if not _TIME_RE.match(hhmm):
            return _json_error("Укажите корректное время ЧЧ:ММ")

        new_start = local_to_utc(target_date, hhmm, master.timezone)
        new_end = new_start + timedelta(minutes=detail.appointment.duration_min)
        try:
            updated = await repo.reschedule_appointment(
                appt_id,
                master.id,
                new_start_utc=new_start,
                new_end_utc=new_end,
                buffer_min=master.buffer_min,
            )
        except SlotConflictError:
            return _json_error("Выбранное время пересекается с другой записью", status=409, code="SLOT_CONFLICT")
        if updated is None:
            return _json_error("Не удалось перенести запись", status=400)

        if bot and updated.client_tg_user_id:
            dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
            await safe_send_message(
                bot,
                updated.client_tg_user_id,
                f"🔄 <b>Мастер перенёс вашу запись</b>\n\n"
                f"👩‍💼 {esc(updated.master_name)}\n"
                f"💼 {esc(updated.appointment.service_name)}\n"
                f"🕒 Новое время: <b>{dt_str}</b>",
            )
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    async def api_master_free_windows(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        services = await repo.list_services(master.id, active_only=True)
        if not services:
            return _json_error("Нет активных услуг для расчёта окон")
        svc_id_raw = (request.query.get("service_id") or "").strip()
        svc = next((s for s in services if svc_id_raw.isdigit() and s.id == int(svc_id_raw)), services[0])
        days_raw = (request.query.get("days") or "7").strip()
        days_ahead = max(1, min(14, int(days_raw))) if days_raw.isdigit() else 7

        wh = await repo.get_working_hours(master.id)
        blocks = await repo.list_blocked_slots(master.id)
        now_dt = utc_now()
        local_today = now_dt.astimezone(get_zone(master.timezone)).date()
        appts = [
            d.appointment
            for d in await repo.list_master_appointments(
                master.id, start_from_utc=now_dt - timedelta(days=1), statuses=("pending", "confirmed")
            )
        ]
        ext_events = await repo.list_external_calendar_events(
            master.id,
            start_from_utc=now_dt - timedelta(days=1),
            start_to_utc=now_dt + timedelta(days=days_ahead + 2),
        )

        day_rows: list[dict[str, Any]] = []
        text_lines = [f"Свободные окошки ({master.business_title} — {svc.name}, {svc.price} ₽):"]
        for offset in range(days_ahead):
            d = local_today + timedelta(days=offset)
            slots = get_available_slots(
                master=master,
                working_hours=wh,
                blocked_slots=blocks,
                appointments=appts,
                target_date=d,
                duration_min=svc.duration_min,
                now_utc=now_dt,
                external_events=ext_events,
            )
            if not slots:
                continue
            wd = WEEKDAY_NAMES_SHORT[d.weekday()]
            label = f"{wd}, {d.strftime('%d.%m')}"
            day_rows.append({"date": d.isoformat(), "label": label, "slots": slots})
            text_lines.append(f"• {label}: {', '.join(slots[:8])}" + ("..." if len(slots) > 8 else ""))

        bot_username = await _get_bot_username()
        links = build_booking_links(
            master.slug,
            bot_username=bot_username,
            webapp_url=_effective_webapp_base(request),
            service_id=svc.id,
        )
        booking_link = links["primary"]
        if len(day_rows) == 0:
            text_lines = ["На ближайшие дни свободных окошек не осталось."]
        else:
            text_lines.append(f"\nЗапись онлайн: {booking_link}")

        return web.json_response(
            {
                "service_id": svc.id,
                "service_name": svc.name,
                "service_price": svc.price,
                "booking_link": booking_link,
                "links": links,
                "qr_matrix": make_qr_matrix(booking_link),
                "days": day_rows,
                "text": "\n".join(text_lines),
            }
        )

    async def api_master_appointment_cancel(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.appointment.master_id != master.id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        updated = await repo.update_appointment_status(appt_id, "cancelled_master")
        assert updated is not None
        if bot and updated.client_tg_user_id:
            dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
            await safe_send_message(
                bot,
                updated.client_tg_user_id,
                f"🚫 <b>Мастер отменил запись</b>\n\n👩‍💼 {esc(updated.master_name)}\n💼 {esc(updated.appointment.service_name)} · {dt_str}",
            )
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    async def api_master_appointment_noshow(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.appointment.master_id != master.id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        updated = await repo.update_appointment_status(appt_id, "no_show")
        assert updated is not None
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    async def api_master_appointment_note(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.appointment.master_id != master.id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        body = await _parse_json(request)
        updated = await repo.update_appointment_note(appt_id, str(body.get("master_note") or "")[:500])
        assert updated is not None
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    # ------------------------------------------------------------------
    # Clients (Master)
    # ------------------------------------------------------------------

    async def api_master_clients_list(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        filter_mode = request.query.get("filter", "all")
        q = request.query.get("q", "")
        if filter_mode in ("vip", "sleeping") and not is_pro(master):
            return _json_error("Фильтры VIP и «Спящие» доступны на тарифе Pro", status=402, code="LIMIT_REACHED")
        items = await repo.list_clients(master.id, search=q, filter_mode=filter_mode)
        return web.json_response(
            {
                "clients": [
                    {
                        **asdict(i.client),
                        "visits_count": i.visits_count,
                        "upcoming_count": i.upcoming_count,
                        "no_shows_count": i.no_shows_count,
                        "ltv": i.ltv,
                        "last_visit_label": format_local_dt(i.last_visit_utc, master.timezone) if i.last_visit_utc else None,
                    }
                    for i in items
                ]
            }
        )

    async def api_master_clients_create(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        gate = await plan_guard.can_add_client(master)
        if not gate.allowed:
            return _json_error(gate.reason, status=402, code="LIMIT_REACHED")
        body = await _parse_json(request)
        name = str(body.get("name") or "").strip()
        if len(name) < 2 or len(name) > 60:
            return _json_error("Имя клиента должно быть от 2 до 60 символов")
        cli = await repo.create_offline_client(
            master.id,
            name=name,
            phone=str(body.get("phone") or "")[:30],
            notes=str(body.get("notes") or "")[:500],
        )
        return web.json_response({"client": asdict(cli)}, status=201)

    async def api_master_client_detail(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        client_id = int(request.match_info["id"])
        stats = await repo.get_client_with_stats(client_id, master.id)
        if stats is None:
            return _json_error("Клиент не найден", status=404, code="NOT_FOUND")
        appts = await repo.list_master_appointments(master.id, client_id=client_id, descending=True, limit=15)
        return web.json_response(
            {
                "client": {
                    **asdict(stats.client),
                    "visits_count": stats.visits_count,
                    "upcoming_count": stats.upcoming_count,
                    "no_shows_count": stats.no_shows_count,
                    "ltv": stats.ltv,
                    "last_visit_label": format_local_dt(stats.last_visit_utc, master.timezone) if stats.last_visit_utc else None,
                },
                "history": [_serialize_appointment(a) for a in appts],
            }
        )

    async def api_master_client_patch(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        client_id = int(request.match_info["id"])
        existing = await repo.get_client(client_id, master.id)
        if existing is None:
            return _json_error("Клиент не найден", status=404, code="NOT_FOUND")
        body = await _parse_json(request)
        if "tags" in body:
            if not plan_guard.can_use_tags(master):
                return _json_error("Теги клиентов (например VIP) доступны только на тарифе Pro", status=402, code="LIMIT_REACHED")
            await repo.update_client_tags(client_id, master.id, str(body["tags"])[:120])
        if "notes" in body:
            await repo.update_client_notes(client_id, master.id, str(body["notes"])[:500])
        if "name" in body or "phone" in body:
            await repo.update_client_contact(
                client_id,
                master.id,
                name=str(body["name"])[:60] if "name" in body else None,
                phone=str(body["phone"])[:30] if "phone" in body else None,
            )
        stats = await repo.get_client_with_stats(client_id, master.id)
        assert stats is not None
        return web.json_response({"client": asdict(stats.client)})

    async def api_master_client_delete(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        client_id = int(request.match_info["id"])
        existing = await repo.get_client(client_id, master.id)
        if existing is None:
            return _json_error("Клиент не найден", status=404, code="NOT_FOUND")
        deleted = await repo.delete_client(client_id, master.id)
        if not deleted:
            return _json_error("Нельзя удалить клиента с историей записей", status=409, code="HAS_APPOINTMENTS")
        return web.json_response({"deleted": True})

    # ------------------------------------------------------------------
    # Analytics, CSV Export, Broadcast, Billing
    # ------------------------------------------------------------------

    async def api_master_analytics(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        days_raw = request.query.get("days", "30")
        days: int | None = None if days_raw == "0" else max(1, min(365, int(days_raw))) if days_raw.isdigit() else 30

        now_dt = utc_now()
        basic = await get_basic_stats(repo, master, now_dt)
        pro_active = plan_guard.can_use_pro_analytics(master, now_dt)
        pro_data = None
        daily_series: list[dict[str, Any]] = []

        if pro_active:
            stats = await get_pro_stats(repo, master, period_days=days, now_utc=now_dt)
            pro_data = {
                "period_label": stats.period_label,
                "total_bookings": stats.total_bookings,
                "completed_count": stats.completed_count,
                "cancelled_count": stats.cancelled_count,
                "no_show_count": stats.no_show_count,
                "revenue": stats.revenue,
                "avg_check": stats.avg_check,
                "unique_clients": stats.unique_clients,
                "repeat_clients": stats.repeat_clients,
                "repeat_rate_pct": stats.repeat_rate_pct,
                "no_show_rate_pct": stats.no_show_rate_pct,
                "top_services": [{"name": n, "count": c, "revenue": r} for n, c, r in stats.top_services],
                "payment_breakdown": stats.payment_breakdown,
            }
            # Daily series for last 14 days
            local_today = now_dt.astimezone(get_zone(master.timezone)).date()
            start_day = local_today - timedelta(days=13)
            s_utc, _ = day_bounds_utc(start_day, master.timezone)
            _, e_utc = day_bounds_utc(local_today, master.timezone)
            completed_14 = await repo.list_master_appointments(
                master.id, start_from_utc=s_utc, start_to_utc=e_utc, statuses=("completed",)
            )
            buckets: dict[date, int] = {start_day + timedelta(days=i): 0 for i in range(14)}
            for d in completed_14:
                ld = utc_to_local(d.appointment.start_utc, master.timezone).date()
                if ld in buckets:
                    buckets[ld] += d.appointment.paid_amount if d.appointment.paid_amount is not None else d.appointment.price
            daily_series = [
                {"date": d.isoformat(), "label": d.strftime("%d.%m"), "revenue": rev}
                for d, rev in sorted(buckets.items())
            ]

        return web.json_response(
            {
                "is_pro": pro_active,
                "basic": asdict(basic),
                "pro": pro_data,
                "daily_series": daily_series,
            }
        )

    async def api_master_export(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        if not plan_guard.can_export_csv(master):
            return _json_error("Экспорт в CSV доступен только в Pro", status=402, code="LIMIT_REACHED")
        kind = request.match_info["kind"]
        if kind == "bookings":
            data = await export_appointments_csv(repo, master)
            fname = f"bookings_{master.slug}.csv"
        elif kind == "clients":
            data = await export_clients_csv(repo, master)
            fname = f"clients_{master.slug}.csv"
        else:
            return _json_error("Неизвестный тип экспорта", status=404)
        return web.Response(
            body=data,
            headers={
                "Content-Type": "text/csv; charset=utf-8",
                "Content-Disposition": f'attachment; filename="{fname}"',
            },
        )

    async def api_master_broadcast_preview(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        if not plan_guard.can_broadcast(master):
            return _json_error("Массовые рассылки доступны только в Pro", status=402, code="LIMIT_REACHED")
        seg = (request.query.get("segment") or "all").strip()
        if seg not in ("all", "vip", "sleeping"):
            seg = "all"
        items = await repo.list_clients(master.id, filter_mode=seg)
        recipients = [i.client for i in items if i.client.tg_user_id is not None]
        return web.json_response({"segment": seg, "count": len(recipients)})

    async def api_master_broadcast(request: web.Request) -> web.Response:
        user, master = await _require_master(request)
        ban_err = _check_not_banned(master)
        if ban_err is not None:
            return ban_err
        rate_err = _check_rate("broadcast", user.tg_user_id, 5, 3600)
        if rate_err is not None:
            return rate_err
        if not plan_guard.can_broadcast(master):
            return _json_error("Массовые рассылки доступны только в Pro", status=402, code="LIMIT_REACHED")
        body = await _parse_json(request)
        seg = str(body.get("segment") or "all")
        if seg not in ("all", "vip", "sleeping"):
            seg = "all"
        text = sanitize_text(str(body.get("text") or ""), max_len=1500, multiline=True)
        if len(text) < 3 or len(text) > 1500:
            return _json_error("Текст рассылки должен быть от 3 до 1500 символов")
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=master.id,
            source="broadcast",
            fields=[("Текст рассылки", text, True)],
        )
        if mod_err is not None:
            return mod_err

        items = await repo.list_clients(master.id, filter_mode=seg)
        recipients = [i.client for i in items if i.client.tg_user_id is not None]
        if not recipients:
            return _json_error("В выбранном сегменте нет клиентов с Telegram")

        if bot is None:
            # Demo mode simulation
            return web.json_response({"total": len(recipients), "sent": len(recipients), "failed": 0, "simulated": True})

        bot_username = await _get_bot_username()
        link = f"https://t.me/{bot_username}?start=m_{master.slug}" if bot_username else ""
        payload = f"💌 <b>Сообщение от {esc(master.display_name)}</b> ({esc(master.business_title)})\n\n{esc(text)}"
        if link:
            payload += f'\n\n👉 <a href="{link}">Записаться онлайн</a>'

        sent = 0
        failed = 0
        for cli in recipients:
            assert cli.tg_user_id is not None
            ok = await safe_send_message(bot, cli.tg_user_id, payload)
            if ok:
                sent += 1
            else:
                failed += 1
            await asyncio.sleep(0.05)
        return web.json_response({"total": len(recipients), "sent": sent, "failed": failed})

    async def api_pro_status(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        raw_usage = await plan_guard.get_usage_summary(master)
        return web.json_response(
            {
                "master": _serialize_master(master),
                "usage": {k: {"current": v[0], "limit": v[1]} for k, v in raw_usage.items()},
            }
        )

    async def api_pro_trial(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        ok, msg, updated = await plan_guard.activate_trial(master)
        if not ok:
            return _json_error(msg, status=400, code="TRIAL_USED")
        return web.json_response({"message": msg, "master": _serialize_master(updated)})

    async def api_pro_promo(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        body = await _parse_json(request)
        code = str(body.get("code") or "").strip()
        if not code:
            return _json_error("Введите промокод")
        ok, msg, updated = await plan_guard.redeem_promo_code(master, code)
        if not ok:
            return _json_error(msg, status=400, code="INVALID_PROMO")
        return web.json_response({"message": msg, "master": _serialize_master(updated)})

    async def api_pro_invoice(request: web.Request) -> web.Response:
        _, master = await _require_master(request)
        if bot is None and settings.demo_mode:
            updated = await plan_guard.grant_pro(
                master.id,
                settings.pro_duration_days,
                provider="demo_stars",
                amount=settings.pro_price_stars,
                currency="XTR",
                payload="demo_miniapp",
            )
            return web.json_response(
                {
                    "activated_demo": True,
                    "message": f"Демо-режим: тариф Pro активирован на {settings.pro_duration_days} дн.!",
                    "master": _serialize_master(updated),
                }
            )
        if bot is None:
            return _json_error("Бот не подключён для выставления счёта", status=503)

        invoice_url = await bot.create_invoice_link(
            title=f"Ритм Pro на {settings.pro_duration_days} дней",
            description="Безлимитные услуги, клиенты и записи, напоминания за 2ч, утренняя сводка, аналитика, CSV и рассылки.",
            payload=f"pro_stars:{master.id}:{settings.pro_duration_days}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=f"Pro ({settings.pro_duration_days} дн.)", amount=settings.pro_price_stars)],
        )
        return web.json_response({"invoice_url": invoice_url, "activated_demo": False})

    # ------------------------------------------------------------------
    # Public Client Booking & Client 'My Bookings'
    # ------------------------------------------------------------------

    async def api_public_masters(request: web.Request) -> web.Response:
        resolve_request_user(request, settings)
        q = (request.query.get("q") or "").strip()
        niche = (request.query.get("niche") or "all").strip()
        sort = (request.query.get("sort") or "rating").strip()
        masters = await repo.search_masters(query=q, niche=niche, sort=sort)
        return web.json_response({"masters": masters})

    async def api_public_master(request: web.Request) -> web.Response:
        resolve_request_user(request, settings)
        slug = request.match_info["slug"]
        master = await repo.get_master_by_slug(slug)
        if master is None or master.is_archived or master.is_banned:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        services = await repo.list_services(master.id, active_only=True)
        rating_avg, reviews_count = await repo.get_master_rating_summary(master.id)
        return web.json_response(
            {
                "master": {
                    "id": master.id,
                    "slug": master.slug,
                    "display_name": master.display_name,
                    "business_title": master.business_title,
                    "niche": master.niche,
                    "bio": master.bio,
                    "timezone": master.timezone,
                    "is_accepting_bookings": master.is_accepting_bookings,
                    "show_branding": plan_guard.show_branding(master),
                    "rating_avg": rating_avg,
                    "reviews_count": reviews_count,
                },
                "services": [asdict(s) for s in services],
            }
        )

    async def api_public_reviews(request: web.Request) -> web.Response:
        resolve_request_user(request, settings)
        slug = request.match_info["slug"]
        master = await repo.get_master_by_slug(slug)
        if master is None or master.is_archived or master.is_banned:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        rating_avg, reviews_count = await repo.get_master_rating_summary(master.id)
        reviews = await repo.list_master_reviews(master.id, limit=25)
        return web.json_response(
            {
                "rating_avg": rating_avg,
                "reviews_count": reviews_count,
                "reviews": [asdict(r) for r in reviews],
            }
        )

    async def api_public_dates(request: web.Request) -> web.Response:
        resolve_request_user(request, settings)
        slug = request.match_info["slug"]
        master = await repo.get_master_by_slug(slug)
        if master is None or master.is_archived or master.is_banned:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        if not master.is_accepting_bookings:
            return web.json_response({"dates": []})
        svc_id_raw = request.query.get("service_id", "")
        if not svc_id_raw.isdigit():
            return _json_error("Укажите service_id")
        svc = await repo.get_service(int(svc_id_raw), master.id)
        if svc is None or not svc.is_active:
            return _json_error("Услуга не найдена", status=404, code="NOT_FOUND")

        wh = await repo.get_working_hours(master.id)
        blocks = await repo.list_blocked_slots(master.id)
        now_dt = utc_now()
        appts = [
            d.appointment
            for d in await repo.list_master_appointments(
                master.id, start_from_utc=now_dt - timedelta(days=1), statuses=("pending", "confirmed")
            )
        ]
        days_raw = (request.query.get("days") or "35").strip()
        days_ahead = max(1, min(60, int(days_raw))) if days_raw.isdigit() else 35
        ext_events = await repo.list_external_calendar_events(
            master.id,
            start_from_utc=now_dt - timedelta(days=1),
            start_to_utc=now_dt + timedelta(days=days_ahead + 2),
        )
        dates = get_available_dates(
            master=master,
            working_hours=wh,
            blocked_slots=blocks,
            appointments=appts,
            duration_min=svc.duration_min,
            days_ahead=days_ahead,
            now_utc=now_dt,
            external_events=ext_events,
        )
        return web.json_response(
            {"dates": [{"date": d.isoformat(), "slots_count": cnt} for d, cnt in dates]}
        )

    async def api_public_slots(request: web.Request) -> web.Response:
        resolve_request_user(request, settings)
        slug = request.match_info["slug"]
        master = await repo.get_master_by_slug(slug)
        if master is None or master.is_archived or master.is_banned:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        if not master.is_accepting_bookings:
            return web.json_response({"slots": []})
        svc_id_raw = request.query.get("service_id", "")
        date_raw = request.query.get("date", "")
        if not svc_id_raw.isdigit():
            return _json_error("Укажите service_id")
        try:
            target_date = date.fromisoformat(date_raw)
        except ValueError:
            return _json_error("Укажите date в формате ГГГГ-ММ-ДД")
        svc = await repo.get_service(int(svc_id_raw), master.id)
        if svc is None or not svc.is_active:
            return _json_error("Услуга не найдена", status=404, code="NOT_FOUND")

        wh = await repo.get_working_hours(master.id)
        blocks = await repo.list_blocked_slots(master.id, from_date=target_date.isoformat(), to_date=target_date.isoformat())
        s_utc, e_utc = day_bounds_utc(target_date, master.timezone)
        appts = [
            x.appointment
            for x in await repo.list_master_appointments(
                master.id,
                start_from_utc=s_utc - timedelta(hours=12),
                start_to_utc=e_utc + timedelta(hours=12),
                statuses=("pending", "confirmed"),
            )
        ]
        ext_events = await repo.list_external_calendar_events(
            master.id,
            start_from_utc=s_utc - timedelta(hours=12),
            start_to_utc=e_utc + timedelta(hours=12),
        )
        slots = get_available_slots(
            master=master,
            working_hours=wh,
            blocked_slots=blocks,
            appointments=appts,
            target_date=target_date,
            duration_min=svc.duration_min,
            external_events=ext_events,
        )
        return web.json_response({"slots": slots})

    async def api_public_book(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        rate_err = _check_rate("book", user.tg_user_id, 8, 600)
        if rate_err is not None:
            return rate_err
        slug = request.match_info["slug"]
        master = await repo.get_master_by_slug(slug)
        if master is None or master.is_archived or master.is_banned:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        if not master.is_accepting_bookings:
            return _json_error(
                "Специалист временно приостановил приём новых записей",
                status=403,
                code="BOOKING_PAUSED",
            )

        body = await _parse_json(request)
        try:
            service_id = int(body["service_id"])
            target_date = date.fromisoformat(str(body["date"]))
            hhmm = str(body["time"])
        except Exception:
            return _json_error("Укажите услугу, дату и время")
        if not _TIME_RE.match(hhmm):
            return _json_error("Неверный формат времени")

        svc = await repo.get_service(service_id, master.id)
        if svc is None or not svc.is_active:
            return _json_error("Услуга не найдена", status=404, code="NOT_FOUND")

        # Freemium client cap check for new clients
        existing_clients = await repo.list_clients(master.id)
        already_client = any(c.client.tg_user_id == user.tg_user_id for c in existing_clients)
        if not already_client:
            cli_gate = await plan_guard.can_add_client(master)
            if not cli_gate.allowed:
                if bot:
                    await safe_send_message(
                        bot,
                        master.tg_user_id,
                        f"⚠️ <b>Новый клиент не смог записаться через Mini App!</b>\n"
                        f"Достигнут лимит базы клиентов Free ({cli_gate.limit}).",
                        reply_markup=InlineKeyboardMarkup(
                            inline_keyboard=[[InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")]]
                        ),
                    )
                return _json_error(
                    "К сожалению, онлайн-запись к этому специалисту временно приостановлена.",
                    status=402,
                    code="MASTER_LIMIT_REACHED",
                )

        bk_gate = await plan_guard.can_create_booking(master)
        if not bk_gate.allowed:
            if bot:
                await safe_send_message(
                    bot,
                    master.tg_user_id,
                    f"⚠️ <b>Клиент пытался записаться, но лимит записей Free ({bk_gate.limit}/мес) исчерпан!</b>",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[[InlineKeyboardButton(text="💎 Перейти на Pro", callback_data="pro:menu")]]
                    ),
                )
            return _json_error(
                "К сожалению, онлайн-запись на этот месяц временно недоступна.",
                status=402,
                code="MASTER_LIMIT_REACHED",
            )

        phone = sanitize_text(str(body.get("phone") or ""), max_len=30)
        comment = sanitize_text(str(body.get("comment") or ""), max_len=300, multiline=True)
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=master.id,
            source="booking_comment",
            fields=[("Комментарий к записи", comment, False)],
        )
        if mod_err is not None:
            return mod_err
        client, _ = await repo.get_or_create_client_by_tg(
            master.id,
            tg_user_id=user.tg_user_id,
            tg_username=user.username,
            name=user.full_name,
            phone=phone,
        )

        start_utc = local_to_utc(target_date, hhmm, master.timezone)
        end_utc = start_utc + timedelta(minutes=svc.duration_min)
        status = "confirmed" if master.auto_confirm else "pending"

        ext_conflicts = await repo.list_external_calendar_events(
            master.id,
            start_from_utc=start_utc,
            start_to_utc=end_utc,
        )
        if ext_conflicts:
            return _json_error(
                "Это время занято в личном календаре мастера. Выберите другое окно.",
                status=409,
                code="SLOT_CONFLICT",
            )

        try:
            appt = await repo.create_appointment(
                master_id=master.id,
                client_id=client.id,
                service_id=svc.id,
                service_name=svc.name,
                price=svc.price,
                duration_min=svc.duration_min,
                start_utc=start_utc,
                end_utc=end_utc,
                status=status,
                client_comment=comment,
                buffer_min=master.buffer_min,
            )
        except SlotConflictError:
            return _json_error("Это время только что заняли. Выберите другое окно.", status=409, code="SLOT_CONFLICT")

        detail = await repo.get_appointment_detail(appt.id)
        assert detail is not None
        serialized_appt = _enrich_client_calendar_urls(_serialize_appointment(detail), detail, request)
        if bot:
            dt_str = format_local_dt(appt.start_utc, master.timezone)
            await safe_send_message(
                bot,
                master.tg_user_id,
                f"🔔 <b>Новая запись через Mini App!</b>\n\n"
                f"👤 {esc(client.name)}\n💼 {esc(svc.name)} — {svc.price} ₽\n🕒 {dt_str}",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="📋 Открыть запись", callback_data=f"bk:view:{appt.id}:today")]]
                ),
            )
            cal_row: list[InlineKeyboardButton] = []
            if serialized_appt["calendar_google_url"]:
                cal_row.append(InlineKeyboardButton(text="📅 Google Календарь", url=serialized_appt["calendar_google_url"]))
            if serialized_appt["calendar_ics_url"]:
                cal_row.append(InlineKeyboardButton(text="🍏 Apple Календарь", url=serialized_appt["calendar_ics_url"]))
            await safe_send_message(
                bot,
                user.tg_user_id,
                f"🎉 <b>Вы записаны!</b>\n\n👩‍💼 {esc(master.display_name)}\n💼 {esc(svc.name)} — {svc.price} ₽\n🕒 {dt_str}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[cal_row]) if cal_row else None,
            )
        return web.json_response({"appointment": serialized_appt}, status=201)

    async def api_client_bookings(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        upcoming = await repo.list_client_appointments(user.tg_user_id, upcoming_only=True)
        upcoming_ids = {d.appointment.id for d in upcoming}
        raw_history = await repo.list_client_appointments(user.tg_user_id, upcoming_only=False, limit=20)
        history = [d for d in raw_history if d.appointment.id not in upcoming_ids][:15]
        masters = await repo.list_client_masters(user.tg_user_id)
        reviewed_ids = await repo.get_reviewed_appointment_ids(user.tg_user_id)
        now_dt = utc_now()

        def _enrich(d: AppointmentDetail) -> dict[str, Any]:
            item = _serialize_appointment(d)
            m = next((x for x in masters if x.id == d.appointment.master_id), None)
            limit_h = m.cancel_limit_hours if m else 3
            item["can_cancel"] = (
                d.appointment.status in ("pending", "confirmed")
                and (parse_utc(d.appointment.start_utc) - now_dt >= timedelta(hours=limit_h))
            )
            item["cancel_limit_hours"] = limit_h
            item["has_review"] = d.appointment.id in reviewed_ids
            item["can_review"] = d.appointment.status == "completed" and not item["has_review"]
            return _enrich_client_calendar_urls(item, d, request)

        return web.json_response(
            {
                "upcoming": [_enrich(d) for d in upcoming],
                "history": [_enrich(d) for d in history],
                "masters": [_serialize_master(m) for m in masters],
            }
        )

    async def api_client_reschedule(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.client_tg_user_id != user.tg_user_id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        if detail.appointment.status not in ("pending", "confirmed"):
            return _json_error("Можно переносить только активные записи")

        master = await repo.get_master_by_id(detail.appointment.master_id)
        assert master is not None
        limit_h = master.cancel_limit_hours
        if parse_utc(detail.appointment.start_utc) - utc_now() < timedelta(hours=limit_h):
            return _json_error(f"Перенос онлайн закрыт менее чем за {limit_h} ч до визита", status=400)

        body = await _parse_json(request)
        try:
            target_date = date.fromisoformat(str(body.get("date") or ""))
            hhmm = str(body.get("time") or "")
        except ValueError:
            return _json_error("Укажите корректную дату")
        if not _TIME_RE.match(hhmm):
            return _json_error("Укажите корректное время")

        wh = await repo.get_working_hours(master.id)
        blocks = await repo.list_blocked_slots(master.id, from_date=target_date.isoformat(), to_date=target_date.isoformat())
        s_utc, e_utc = day_bounds_utc(target_date, master.timezone)
        appts = [
            x.appointment
            for x in await repo.list_master_appointments(
                master.id,
                start_from_utc=s_utc - timedelta(hours=12),
                start_to_utc=e_utc + timedelta(hours=12),
                statuses=("pending", "confirmed"),
            )
            if x.appointment.id != appt_id
        ]
        ext_events = await repo.list_external_calendar_events(
            master.id,
            start_from_utc=s_utc - timedelta(hours=12),
            start_to_utc=e_utc + timedelta(hours=12),
        )
        avail = get_available_slots(
            master=master,
            working_hours=wh,
            blocked_slots=blocks,
            appointments=appts,
            target_date=target_date,
            duration_min=detail.appointment.duration_min,
            external_events=ext_events,
        )
        if hhmm not in avail:
            return _json_error("Выбранное время уже занято или недоступно", status=409, code="SLOT_CONFLICT")

        new_start = local_to_utc(target_date, hhmm, master.timezone)
        new_end = new_start + timedelta(minutes=detail.appointment.duration_min)
        try:
            updated = await repo.reschedule_appointment(
                appt_id,
                master.id,
                new_start_utc=new_start,
                new_end_utc=new_end,
                buffer_min=master.buffer_min,
            )
        except SlotConflictError:
            return _json_error("Выбранное время только что заняли", status=409, code="SLOT_CONFLICT")
        assert updated is not None

        if bot:
            dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
            await safe_send_message(
                bot,
                updated.master_tg_user_id,
                f"🔄 <b>Клиент перенёс запись (через Mini App)</b>\n\n"
                f"👤 {esc(updated.client_name)}\n💼 {esc(updated.appointment.service_name)} · {dt_str}",
            )
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    async def api_client_review(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        rate_err = _check_rate("review", user.tg_user_id, 8, 600)
        if rate_err is not None:
            return rate_err
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.client_tg_user_id != user.tg_user_id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        if detail.appointment.status != "completed":
            return _json_error("Отзыв можно оставить только после завершённого визита", status=400)

        body = await _parse_json(request)
        try:
            rating = int(body.get("rating", 0))
        except (TypeError, ValueError):
            rating = 0
        if not (1 <= rating <= 5):
            return _json_error("Оценка должна быть от 1 до 5")
        comment = sanitize_text(str(body.get("comment") or ""), max_len=500, multiline=True)
        mod_err = await _moderate_or_error(
            user.tg_user_id,
            master_id=detail.appointment.master_id,
            source="review",
            fields=[("Текст отзыва", comment, False)],
        )
        if mod_err is not None:
            return mod_err
        try:
            rev = await repo.create_review(
                master_id=detail.appointment.master_id,
                client_id=detail.appointment.client_id,
                appointment_id=appt_id,
                rating=rating,
                comment=comment,
            )
        except ReviewAlreadyExistsError:
            return _json_error("Отзыв на этот визит уже оставлен", status=409, code="REVIEW_EXISTS")
        return web.json_response({"review": asdict(rev)}, status=201)

    async def api_client_cancel(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        appt_id = int(request.match_info["id"])
        detail = await repo.get_appointment_detail(appt_id)
        if detail is None or detail.client_tg_user_id != user.tg_user_id:
            return _json_error("Запись не найдена", status=404, code="NOT_FOUND")
        master = await repo.get_master_by_id(detail.appointment.master_id)
        limit_h = master.cancel_limit_hours if master else 3
        if parse_utc(detail.appointment.start_utc) - utc_now() < timedelta(hours=limit_h):
            return _json_error(f"Отмена онлайн закрыта менее чем за {limit_h} ч до визита", status=400)
        updated = await repo.update_appointment_status(appt_id, "cancelled_client")
        assert updated is not None
        if bot:
            dt_str = format_local_dt(updated.appointment.start_utc, updated.master_timezone)
            await safe_send_message(
                bot,
                updated.master_tg_user_id,
                f"❌ <b>Клиент отменил запись (через Mini App)</b>\n\n👤 {esc(updated.client_name)}\n💼 {esc(updated.appointment.service_name)} · {dt_str}",
            )
        return web.json_response(
            {"appointment": _enrich_client_calendar_urls(_serialize_appointment(updated), updated, request)}
        )

    # ------------------------------------------------------------------
    # Platform Owner Admin API (consumed by standalone ritm_analytics)
    # ------------------------------------------------------------------

    def _require_admin_api(request: web.Request) -> web.Response | None:
        secret = settings.admin_api_secret.strip()
        if not secret:
            if settings.demo_mode:
                return None
            return _json_error("ADMIN_API_SECRET is not configured", status=503, code="ADMIN_DISABLED")
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.startswith("Bearer ") else ""
        if not token:
            token = request.headers.get("X-Admin-Secret", "").strip()
        if not token or not hmac.compare_digest(token.encode("utf-8"), secret.encode("utf-8")):
            return _json_error("Unauthorized", status=401, code="UNAUTHORIZED")
        return None

    async def api_admin_overview(request: web.Request) -> web.Response:
        err = _require_admin_api(request)
        if err is not None:
            return err
        raw_days = request.query.get("days", "30")
        try:
            days = max(7, min(int(raw_days), 90))
        except ValueError:
            days = 30
        overview = await repo.get_platform_analytics(days=days)
        return web.json_response(overview)

    async def api_admin_grant_pro(request: web.Request) -> web.Response:
        err = _require_admin_api(request)
        if err is not None:
            return err
        try:
            master_id = int(request.match_info["id"])
        except ValueError:
            return _json_error("Некорректный ID мастера", status=400, code="BAD_REQUEST")
        master = await repo.get_master_by_id(master_id)
        if master is None:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        body = await _parse_json(request)
        try:
            days = int(body.get("days") or 30)
        except (TypeError, ValueError):
            return _json_error("Некорректное количество дней", status=400, code="BAD_REQUEST")
        if days < 1 or days > 3650:
            return _json_error("Срок Pro должен быть от 1 до 3650 дней", status=400, code="BAD_REQUEST")
        updated = await plan_guard.grant_pro(
            master_id,
            days,
            provider="admin_dashboard",
            amount=0,
            currency="ADMIN",
            payload=f"admin_web:{days}",
        )
        if bot is not None:
            await safe_send_message(
                bot,
                updated.tg_user_id,
                f"👑 <b>Вам активирован тариф Pro на {days} дн.!</b>\nДействует до: {pro_until_str(updated)}",
            )
        return web.json_response(
            {
                "master": _serialize_master(updated),
                "days": days,
                "pro_until": pro_until_str(updated),
            }
        )

    async def api_public_report(request: web.Request) -> web.Response:
        user = resolve_request_user(request, settings)
        rate_err = _check_rate("report", user.tg_user_id, 5, 1800)
        if rate_err is not None:
            return rate_err
        body = await _parse_json(request)
        target_type = str(body.get("target_type") or "").strip().lower()
        if target_type not in ("master", "review"):
            return _json_error("Некорректный тип жалобы")
        try:
            target_id = int(body.get("target_id") or 0)
        except (TypeError, ValueError):
            return _json_error("Некорректный идентификатор объекта")
        reason = str(body.get("reason") or "").strip().lower()
        if reason not in REPORT_REASONS:
            return _json_error("Выберите причину жалобы")
        details = sanitize_text(str(body.get("details") or ""), max_len=300, multiline=True)
        if details:
            mod_err = await _moderate_or_error(
                user.tg_user_id,
                master_id=None,
                source="report_details",
                fields=[("Комментарий к жалобе", details, False)],
            )
            if mod_err is not None:
                return mod_err

        master_id: int | None = None
        target_label = ""
        if target_type == "master":
            target_master = await repo.get_master_by_id(target_id)
            if target_master is None or target_master.is_archived:
                return _json_error("Профиль не найден", status=404, code="NOT_FOUND")
            if target_master.tg_user_id == user.tg_user_id:
                return _json_error("Нельзя пожаловаться на собственный профиль", status=400, code="SELF_REPORT")
            master_id = target_master.id
            target_label = f"профиль {target_master.display_name} (/{target_master.slug})"
        else:
            rv = await repo.get_review_by_id(target_id)
            if rv is None:
                return _json_error("Отзыв не найден", status=404, code="NOT_FOUND")
            master_id = rv.master_id
            target_label = f"отзыв #{rv.id} ({rv.rating}/5)"

        ok, err_msg, report_id = await repo.create_report(
            reporter_tg_user_id=user.tg_user_id,
            target_type=target_type,
            target_id=target_id,
            master_id=master_id,
            reason=reason,
            details=details,
        )
        if not ok:
            return _json_error(err_msg, status=409, code="REPORT_EXISTS")

        if bot is not None and settings.admin_ids:
            reason_label = REPORT_REASONS.get(reason, reason)
            msg_text = (
                f"🚩 <b>Новая жалоба #{report_id}</b>\n\n"
                f"Объект: {esc(target_label)}\n"
                f"Причина: {esc(reason_label)}\n"
                + (f"Комментарий: {esc(details)}\n" if details else "")
                + f"\nОт пользователя: <code>{user.tg_user_id}</code>"
            )
            for admin_id in settings.admin_ids:
                await safe_send_message(bot, admin_id, msg_text)

        return web.json_response(
            {"ok": True, "report_id": report_id, "message": "Жалоба отправлена на проверку"},
            status=201,
        )

    async def api_admin_ban_master(request: web.Request) -> web.Response:
        err = _require_admin_api(request)
        if err is not None:
            return err
        try:
            master_id = int(request.match_info["id"])
        except ValueError:
            return _json_error("Некорректный ID мастера", status=400, code="BAD_REQUEST")
        body = await _parse_json(request)
        banned = bool(body.get("banned", True))
        reason = sanitize_text(str(body.get("reason") or ""), max_len=240)
        if banned and not reason:
            reason = "Нарушение правил платформы"
        updated = await repo.set_master_ban(master_id, banned=banned, reason=reason)
        if updated is None:
            return _json_error("Мастер не найден", status=404, code="NOT_FOUND")
        await repo.log_moderation_event(
            updated.tg_user_id,
            master_id=updated.id,
            source="admin_dashboard",
            field_name="account",
            category="admin_ban" if banned else "admin_unban",
            snippet=reason if banned else "Разблокировка профиля",
            action="banned" if banned else "unbanned",
        )
        if bot is not None:
            if banned:
                await safe_send_message(
                    bot,
                    updated.tg_user_id,
                    f"⛔ <b>Ваш профиль специалиста в Ритм ограничен модерацией.</b>\nПричина: {esc(reason)}",
                )
            else:
                await safe_send_message(
                    bot,
                    updated.tg_user_id,
                    "✅ <b>Ограничение с вашего профиля специалиста в Ритм снято.</b> Профиль снова доступен клиентам.",
                )
        return web.json_response({"master": _serialize_master(updated), "banned": banned})

    async def api_admin_resolve_report(request: web.Request) -> web.Response:
        err = _require_admin_api(request)
        if err is not None:
            return err
        try:
            report_id = int(request.match_info["id"])
        except ValueError:
            return _json_error("Некорректный ID жалобы", status=400, code="BAD_REQUEST")
        report = await repo.get_report(report_id)
        if report is None:
            return _json_error("Жалоба не найдена", status=404, code="NOT_FOUND")
        body = await _parse_json(request)
        status = str(body.get("status") or "resolved").strip().lower()
        if status not in ("resolved", "dismissed"):
            return _json_error("Некорректный статус")
        ban_master = bool(body.get("ban_master"))
        delete_review = bool(body.get("delete_review"))
        ban_reason = sanitize_text(str(body.get("ban_reason") or "Нарушение правил платформы"), max_len=240)

        review_deleted = False
        if delete_review and report["target_type"] == "review":
            review_deleted = await repo.delete_review(int(report["target_id"]))
            if review_deleted:
                await repo.log_moderation_event(
                    int(report["reporter_tg_user_id"]),
                    master_id=report["master_id"],
                    source="admin_dashboard",
                    field_name="review",
                    category="review_deleted",
                    snippet=str(report.get("review_comment") or "")[:120],
                    action="deleted",
                )

        master_banned = False
        if ban_master and report["master_id"] is not None:
            banned_master = await repo.set_master_ban(int(report["master_id"]), banned=True, reason=ban_reason)
            if banned_master is not None:
                master_banned = True
                await repo.log_moderation_event(
                    banned_master.tg_user_id,
                    master_id=banned_master.id,
                    source="admin_dashboard",
                    field_name="account",
                    category="admin_ban",
                    snippet=ban_reason,
                    action="banned",
                )
                if bot is not None:
                    await safe_send_message(
                        bot,
                        banned_master.tg_user_id,
                        f"⛔ <b>Ваш профиль специалиста в Ритм ограничен модерацией.</b>\nПричина: {esc(ban_reason)}",
                    )

        await repo.resolve_report(report_id, status=status, resolved_by="admin_dashboard")
        await repo.log_moderation_event(
            int(report["reporter_tg_user_id"]),
            master_id=report["master_id"],
            source="admin_dashboard",
            field_name="report",
            category="report_resolved" if status == "resolved" else "report_dismissed",
            snippet=f"Жалоба #{report_id} ({report['reason']})",
            action=status,
        )
        return web.json_response(
            {
                "ok": True,
                "report_id": report_id,
                "status": status,
                "review_deleted": review_deleted,
                "master_banned": master_banned,
            }
        )

    async def api_admin_delete_review(request: web.Request) -> web.Response:
        err = _require_admin_api(request)
        if err is not None:
            return err
        try:
            review_id = int(request.match_info["id"])
        except ValueError:
            return _json_error("Некорректный ID отзыва", status=400, code="BAD_REQUEST")
        rv = await repo.get_review_by_id(review_id)
        if rv is None:
            return _json_error("Отзыв не найден", status=404, code="NOT_FOUND")
        deleted = await repo.delete_review(review_id)
        if deleted:
            await repo.log_moderation_event(
                0,
                master_id=rv.master_id,
                source="admin_dashboard",
                field_name="review",
                category="review_deleted",
                snippet=rv.comment[:120],
                action="deleted",
            )
        return web.json_response({"deleted": deleted, "review_id": review_id})

    # Register routes
    app.router.add_get("/", index_page)
    app.router.add_get("/promo", promo_page)
    app.router.add_get("/cal/event/{id}.ics", cal_client_event_ics)
    app.router.add_get("/cal/{token}/subscribe", cal_master_subscribe_page)
    app.router.add_get("/cal/{token}.ics", cal_master_ics_feed)
    app.router.add_get("/favicon.ico", favicon_empty)
    app.router.add_get("/health", api_health)
    app.router.add_static("/static", STATIC_DIR, show_index=False)

    app.router.add_get("/api/bootstrap", api_bootstrap)
    app.router.add_post("/api/master/onboard", api_onboard)
    app.router.add_get("/api/master/dashboard", api_master_dashboard)
    app.router.add_get("/api/master/links", api_master_links)
    app.router.add_get("/api/master/qr", api_master_qr)
    app.router.add_patch("/api/master/slug", api_master_slug_patch)
    app.router.add_post("/api/master/qr/send", api_master_qr_send)
    app.router.add_patch("/api/master/profile", api_master_profile_patch)
    app.router.add_post("/api/master/change-niche", api_master_change_niche)
    app.router.add_post("/api/master/archive", api_master_archive)
    app.router.add_post("/api/master/restore", api_master_restore)

    app.router.add_get("/api/master/services", api_services_list)
    app.router.add_post("/api/master/services", api_services_create)
    app.router.add_patch("/api/master/services/{id}", api_services_patch)
    app.router.add_delete("/api/master/services/{id}", api_services_delete)

    app.router.add_get("/api/master/schedule", api_schedule_get)
    app.router.add_put("/api/master/schedule/{weekday}", api_schedule_put)
    app.router.add_post("/api/master/blocks", api_blocks_create)
    app.router.add_delete("/api/master/blocks/{id}", api_blocks_delete)

    app.router.add_get("/api/master/appointments", api_master_appointments)
    app.router.add_get("/api/master/calendar", api_master_calendar)
    app.router.add_get("/api/master/calendar/sync", api_master_calendar_sync_get)
    app.router.add_post("/api/master/calendar/token/rotate", api_master_calendar_token_rotate)
    app.router.add_put("/api/master/calendar/external", api_master_calendar_external_put)
    app.router.add_post("/api/master/calendar/external/sync", api_master_calendar_external_sync)
    app.router.add_get("/api/master/free-windows", api_master_free_windows)
    app.router.add_post("/api/master/appointments", api_master_appointment_create)
    app.router.add_post("/api/master/appointments/{id}/confirm", api_master_appointment_confirm)
    app.router.add_post("/api/master/appointments/{id}/complete", api_master_appointment_complete)
    app.router.add_post("/api/master/appointments/{id}/reschedule", api_master_appointment_reschedule)
    app.router.add_post("/api/master/appointments/{id}/cancel", api_master_appointment_cancel)
    app.router.add_post("/api/master/appointments/{id}/noshow", api_master_appointment_noshow)
    app.router.add_patch("/api/master/appointments/{id}/note", api_master_appointment_note)

    app.router.add_get("/api/master/clients", api_master_clients_list)
    app.router.add_post("/api/master/clients", api_master_clients_create)
    app.router.add_get("/api/master/clients/{id}", api_master_client_detail)
    app.router.add_patch("/api/master/clients/{id}", api_master_client_patch)
    app.router.add_delete("/api/master/clients/{id}", api_master_client_delete)

    app.router.add_get("/api/master/analytics", api_master_analytics)
    app.router.add_get("/api/master/export/{kind}", api_master_export)
    app.router.add_get("/api/master/broadcast/preview", api_master_broadcast_preview)
    app.router.add_post("/api/master/broadcast", api_master_broadcast)

    app.router.add_get("/api/pro/status", api_pro_status)
    app.router.add_post("/api/pro/trial", api_pro_trial)
    app.router.add_post("/api/pro/promo", api_pro_promo)
    app.router.add_post("/api/pro/invoice", api_pro_invoice)

    app.router.add_get("/api/public/masters", api_public_masters)
    app.router.add_get("/api/public/master/{slug}", api_public_master)
    app.router.add_get("/api/public/master/{slug}/reviews", api_public_reviews)
    app.router.add_get("/api/public/master/{slug}/dates", api_public_dates)
    app.router.add_get("/api/public/master/{slug}/slots", api_public_slots)
    app.router.add_post("/api/public/master/{slug}/book", api_public_book)
    app.router.add_post("/api/public/report", api_public_report)

    app.router.add_get("/api/client/bookings", api_client_bookings)
    app.router.add_post("/api/client/bookings/{id}/reschedule", api_client_reschedule)
    app.router.add_post("/api/client/bookings/{id}/review", api_client_review)
    app.router.add_post("/api/client/bookings/{id}/cancel", api_client_cancel)
    app.router.add_get("/api/admin/overview", api_admin_overview)
    app.router.add_post("/api/admin/masters/{id}/grant-pro", api_admin_grant_pro)
    app.router.add_post("/api/admin/masters/{id}/ban", api_admin_ban_master)
    app.router.add_post("/api/admin/reports/{id}/resolve", api_admin_resolve_report)
    app.router.add_delete("/api/admin/reviews/{id}", api_admin_delete_review)

    return app
