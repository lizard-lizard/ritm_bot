"""Pure-Python iCalendar (.ics / webcal://) feed builder, client links, and SSRF-safe importer."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import hmac
import ipaddress
import logging
import re
import socket
from typing import Awaitable, Callable
from urllib.parse import quote, urlencode, urljoin, urlparse
from zoneinfo import ZoneInfo

import aiohttp

from bot.db.models import AppointmentDetail, Master
from bot.db.repository import CRMRepository, format_utc, parse_utc, utc_now

logger = logging.getLogger(__name__)

MAX_ICS_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap
MAX_ICS_EVENTS = 500
MAX_ICS_REDIRECTS = 3
FETCH_TIMEOUT_SEC = 10

_WINDOWS_TZ_MAP: dict[str, str] = {
    "russian standard time": "Europe/Moscow",
    "russia time zone 1": "Europe/Kaliningrad",
    "russia time zone 2": "Europe/Samara",
    "russia time zone 3": "Europe/Samara",
    "ekaterinburg standard time": "Asia/Yekaterinburg",
    "n. central asia standard time": "Asia/Novosibirsk",
    "north asia standard time": "Asia/Krasnoyarsk",
    "north asia east standard time": "Asia/Irkutsk",
    "vladivostok standard time": "Asia/Vladivostok",
    "west asia standard time": "Asia/Tashkent",
    "central asia standard time": "Asia/Almaty",
    "belarus standard time": "Europe/Minsk",
    "georgian standard time": "Asia/Tbilisi",
    "utc": "UTC",
    "gmt": "UTC",
    "greenwich standard time": "UTC",
    "w. europe standard time": "Europe/Berlin",
    "central europe standard time": "Europe/Budapest",
    "fle standard time": "Europe/Kiev",
    "turkey standard time": "Europe/Istanbul",
    "eastern standard time": "America/New_York",
    "pacific standard time": "America/Los_Angeles",
}

_BYDAY_MAP: dict[str, int] = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}

_DURATION_RE = re.compile(
    r"^(?P<sign>[+-])?P(?:(?P<weeks>\d+)W)?(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def _safe_zone(tz_name: str | None, fallback: str = "Europe/Moscow") -> ZoneInfo:
    if tz_name:
        cleaned = tz_name.strip().strip('"')
        mapped = _WINDOWS_TZ_MAP.get(cleaned.lower(), cleaned)
        try:
            return ZoneInfo(mapped)
        except Exception:
            pass
    try:
        return ZoneInfo(fallback)
    except Exception:
        return ZoneInfo("UTC")


def _ics_escape(value: str | None) -> str:
    raw = str(value or "")
    return (
        raw.replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\r", "\\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _fold_ics_line(line: str, max_octets: int = 75) -> str:
    """Fold a single RFC 5545 content line at 75 UTF-8 octets without splitting codepoints."""
    encoded = line.encode("utf-8")
    if len(encoded) <= max_octets:
        return line
    chunks: list[str] = []
    cur = ""
    cur_len = 0
    limit = max_octets
    for ch in line:
        ch_len = len(ch.encode("utf-8"))
        if cur_len + ch_len > limit and cur:
            chunks.append(cur)
            cur = " " + ch
            cur_len = 1 + ch_len
            limit = max_octets
        else:
            cur += ch
            cur_len += ch_len
    if cur:
        chunks.append(cur)
    return "\r\n".join(chunks)


def _format_ics_dt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _join_ics(lines: list[str]) -> str:
    return "\r\n".join(_fold_ics_line(line) for line in lines) + "\r\n"


def _status_to_ics(status: str) -> str:
    if status == "pending":
        return "TENTATIVE"
    if status in ("confirmed", "completed"):
        return "CONFIRMED"
    return "CANCELLED"


def build_master_ics_feed(master: Master, appointments: list[AppointmentDetail]) -> str:
    """Build RFC 5545 VCALENDAR feed of a master's active & completed appointments."""
    now_stamp = _format_ics_dt_utc(utc_now())
    cal_name = f"Ритм — {master.display_name}"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Ritm CRM//Calendar Sync//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(cal_name)}",
        f"X-WR-TIMEZONE:{_ics_escape(master.timezone or 'Europe/Moscow')}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT15M",
        "X-PUBLISHED-TTL:PT15M",
    ]
    for detail in appointments:
        a = detail.appointment
        if a.status not in ("pending", "confirmed", "completed"):
            continue
        dt_start = parse_utc(a.start_utc)
        dt_end = parse_utc(a.end_utc)
        summary = f"{detail.client_name} — {a.service_name}"
        if a.status == "pending":
            summary = f"[Ожидает] {summary}"
        desc_parts = [
            f"Услуга: {a.service_name} ({a.price} ₽, {a.duration_min} мин)",
            f"Клиент: {detail.client_name}",
        ]
        if detail.client_phone:
            desc_parts.append(f"Телефон: {detail.client_phone}")
        if detail.client_tg_username:
            desc_parts.append(f"Telegram: @{detail.client_tg_username}")
        if a.client_comment:
            desc_parts.append(f"Комментарий: {a.client_comment}")
        if a.master_note:
            desc_parts.append(f"Заметка: {a.master_note}")

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:ritm-appt-{a.id}@ritm.bot",
                f"DTSTAMP:{now_stamp}",
                f"DTSTART:{_format_ics_dt_utc(dt_start)}",
                f"DTEND:{_format_ics_dt_utc(dt_end)}",
                f"SUMMARY:{_ics_escape(summary)}",
                f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}",
                f"STATUS:{_status_to_ics(a.status)}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_ics_escape('Скоро запись: ' + summary)}",
                "TRIGGER:-PT30M",
                "END:VALARM",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return _join_ics(lines)


def build_client_event_ics(detail: AppointmentDetail) -> str:
    """Build single-event VCALENDAR .ics file for a client booking."""
    a = detail.appointment
    dt_start = parse_utc(a.start_utc)
    dt_end = parse_utc(a.end_utc)
    now_stamp = _format_ics_dt_utc(utc_now())
    summary = f"{a.service_name} — {detail.master_name}"
    desc_parts = [
        f"Специалист: {detail.master_name} ({detail.master_business_title})",
        f"Услуга: {a.service_name} — {a.price} ₽ ({a.duration_min} мин)",
    ]
    if a.client_comment:
        desc_parts.append(f"Комментарий: {a.client_comment}")
    desc_parts.append("Запись оформлена через Ритм")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Ritm CRM//Client Event//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:ritm-client-appt-{a.id}@ritm.bot",
        f"DTSTAMP:{now_stamp}",
        f"DTSTART:{_format_ics_dt_utc(dt_start)}",
        f"DTEND:{_format_ics_dt_utc(dt_end)}",
        f"SUMMARY:{_ics_escape(summary)}",
        f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}",
        f"STATUS:{_status_to_ics(a.status)}",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_ics_escape('Напоминание: ' + summary)}",
        "TRIGGER:-PT1H",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return _join_ics(lines)


def build_google_calendar_event_url(detail: AppointmentDetail) -> str:
    """Build direct Google Calendar 'Add Event' template URL."""
    a = detail.appointment
    dt_start = parse_utc(a.start_utc)
    dt_end = parse_utc(a.end_utc)
    summary = f"{a.service_name} — {detail.master_name}"
    details = (
        f"Специалист: {detail.master_name} ({detail.master_business_title})\n"
        f"Услуга: {a.service_name} — {a.price} ₽ ({a.duration_min} мин)\n"
        f"Запись оформлена через Ритм"
    )
    if a.client_comment:
        details += f"\nКомментарий: {a.client_comment}"
    params = {
        "action": "TEMPLATE",
        "text": summary,
        "dates": f"{_format_ics_dt_utc(dt_start)}/{_format_ics_dt_utc(dt_end)}",
        "details": details,
        "ctz": detail.master_timezone or "Europe/Moscow",
    }
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


def sign_event_ics_token(appointment_id: int, secret: str) -> str:
    """Generate truncated HMAC-SHA256 signature for public client .ics downloads."""
    key = (secret or "ritm-demo-secret").encode("utf-8")
    msg = f"cal-event:{int(appointment_id)}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:24]


def verify_event_ics_token(appointment_id: int, sig: str, secret: str) -> bool:
    """Verify HMAC signature in constant time."""
    if not sig:
        return False
    expected = sign_event_ics_token(appointment_id, secret)
    return hmac.compare_digest(expected, sig.strip().lower())


def build_master_calendar_urls(master: Master, *, webapp_base: str) -> dict[str, str]:
    """Return export subscription URLs for Apple Calendar, Google Calendar, and raw .ics."""
    base = webapp_base.rstrip("/") if webapp_base else ""
    token = master.calendar_token or ""
    if not base or not token:
        return {
            "https_url": "",
            "webcal_url": "",
            "apple_subscribe_url": "",
            "google_add_url": "",
        }
    https_url = f"{base}/cal/{token}.ics"
    webcal_url = re.sub(r"^https?://", "webcal://", https_url, flags=re.IGNORECASE)
    apple_subscribe_url = f"{base}/cal/{token}/subscribe"
    google_add_url = f"https://calendar.google.com/calendar/r?cid={quote(webcal_url, safe='')}"
    return {
        "https_url": https_url,
        "webcal_url": webcal_url,
        "apple_subscribe_url": apple_subscribe_url,
        "google_add_url": google_add_url,
    }


def normalize_ics_url(raw_url: str) -> tuple[bool, str, str]:
    """Normalize webcal:// to https:// and validate safe public calendar URL format."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False, "", "Укажите ссылку на календарь (.ics или webcal://)"
    if len(cleaned) > 1024:
        return False, "", "Ссылка слишком длинная (максимум 1024 символа)"
    lower = cleaned.lower()
    if lower.startswith("webcal://"):
        cleaned = "https://" + cleaned[len("webcal://") :]
    elif lower.startswith("webcals://"):
        cleaned = "https://" + cleaned[len("webcals://") :]
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        return False, "", "Поддерживаются только защищённые ссылки https:// или webcal://"
    if not parsed.hostname:
        return False, "", "Некорректный адрес календаря"
    if parsed.username or parsed.password:
        return False, "", "Ссылка не должна содержать логин или пароль"
    return True, cleaned, ""


async def validate_public_ics_host(url: str) -> tuple[bool, str]:
    """Block SSRF targets (localhost, private/link-local/reserved IPs)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Не указан хост календаря"
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".localhost")):
        return False, "Локальные и внутренние адреса запрещены"

    # Direct IP literal check
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False, "Частные и служебные IP-адреса запрещены"
        return True, ""
    except ValueError:
        pass

    port = parsed.port or 443
    try:
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception:
        return False, "Не удалось разрешить домен календаря"
    if not infos:
        return False, "Домен календаря не найден"
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False, "Некорректный IP-адрес хоста"
        if not ip.is_global:
            return False, "Частные и служебные IP-адреса запрещены"
    return True, ""


def _unfold_ics_lines(ics_text: str) -> list[str]:
    raw_lines = ics_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unfolded: list[str] = []
    for line in raw_lines:
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def _parse_ics_prop(line: str) -> tuple[str, dict[str, str], str]:
    if ":" not in line:
        return "", {}, ""
    left, value = line.split(":", 1)
    parts = left.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return name, params, value


def _parse_ics_duration(raw: str) -> timedelta | None:
    m = _DURATION_RE.match((raw or "").strip().upper())
    if not m:
        return None
    sign = -1 if m.group("sign") == "-" else 1
    weeks = int(m.group("weeks") or 0)
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = int(m.group("seconds") or 0)
    delta = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    return delta * sign if delta.total_seconds() != 0 else None


def _parse_ics_datetime(
    value: str,
    params: dict[str, str],
    default_tz: str,
) -> tuple[datetime | None, bool]:
    raw = (value or "").strip()
    if not raw:
        return None, False
    is_date = params.get("VALUE", "").upper() == "DATE" or (len(raw) == 8 and raw.isdigit())
    if is_date:
        try:
            d = date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
        except ValueError:
            return None, True
        tz = _safe_zone(params.get("TZID"), default_tz)
        return datetime.combine(d, time.min, tzinfo=tz).astimezone(timezone.utc), True

    if raw.endswith("Z"):
        body = raw[:-1]
        try:
            if len(body) >= 15 and "T" in body:
                dt = datetime.strptime(body[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
                return dt, False
        except ValueError:
            return None, False

    if "T" in raw and len(raw) >= 15:
        try:
            naive = datetime.strptime(raw[:15], "%Y%m%dT%H%M%S")
        except ValueError:
            return None, False
        tz = _safe_zone(params.get("TZID"), default_tz)
        return naive.replace(tzinfo=tz).astimezone(timezone.utc), False

    return None, False


def _unescape_ics_text(value: str) -> str:
    return (
        (value or "")
        .replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _expand_rrule(
    dt_start_utc: datetime,
    duration: timedelta,
    rrule_raw: str,
    exdates: set[datetime],
    is_all_day: bool,
    tz_name: str,
    window_start_utc: datetime,
    window_end_utc: datetime,
) -> list[tuple[datetime, datetime]]:
    parts: dict[str, str] = {}
    for token in rrule_raw.split(";"):
        if "=" in token:
            k, v = token.split("=", 1)
            parts[k.strip().upper()] = v.strip().upper()

    freq = parts.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY"):
        return [(dt_start_utc, dt_start_utc + duration)]

    try:
        interval = max(1, int(parts.get("INTERVAL", "1")))
    except ValueError:
        interval = 1

    count: int | None = None
    if "COUNT" in parts and parts["COUNT"].isdigit():
        count = max(1, int(parts["COUNT"]))

    until_utc: datetime | None = None
    if "UNTIL" in parts:
        u_raw = parts["UNTIL"]
        u_dt, u_is_date = _parse_ics_datetime(u_raw, {"VALUE": "DATE"} if len(u_raw) == 8 else {}, tz_name)
        if u_dt is not None:
            until_utc = (u_dt + timedelta(days=1) - timedelta(seconds=1)) if u_is_date else u_dt

    tz = _safe_zone(tz_name, tz_name)
    start_local = dt_start_utc.astimezone(tz)
    base_time = time.min if is_all_day else start_local.timetz().replace(tzinfo=None)

    byday_list: list[int] = []
    if freq == "WEEKLY" and "BYDAY" in parts:
        for item in parts["BYDAY"].split(","):
            code = item[-2:]
            if code in _BYDAY_MAP and _BYDAY_MAP[code] not in byday_list:
                byday_list.append(_BYDAY_MAP[code])
        byday_list.sort()

    occurrences: list[tuple[datetime, datetime]] = []
    generated = 0
    max_steps = 400

    if freq == "DAILY":
        cursor_date = start_local.date()
        for _ in range(max_steps):
            occ_start = datetime.combine(cursor_date, base_time, tzinfo=tz).astimezone(timezone.utc)
            if until_utc is not None and occ_start > until_utc:
                break
            if occ_start > window_end_utc:
                break
            occ_end = occ_start + duration
            generated += 1
            if occ_start not in exdates and occ_end > window_start_utc and occ_start < window_end_utc:
                occurrences.append((occ_start, occ_end))
            if count is not None and generated >= count:
                break
            cursor_date += timedelta(days=interval)
    else:
        target_weekdays = byday_list if byday_list else [start_local.weekday()]
        week_monday = start_local.date() - timedelta(days=start_local.weekday())
        stop = False
        for _ in range(max_steps):
            for wd in target_weekdays:
                occ_date = week_monday + timedelta(days=wd)
                if occ_date < start_local.date():
                    continue
                occ_start = datetime.combine(occ_date, base_time, tzinfo=tz).astimezone(timezone.utc)
                if occ_start < dt_start_utc:
                    continue
                if until_utc is not None and occ_start > until_utc:
                    stop = True
                    break
                if occ_start > window_end_utc:
                    stop = True
                    break
                occ_end = occ_start + duration
                generated += 1
                if occ_start not in exdates and occ_end > window_start_utc and occ_start < window_end_utc:
                    occurrences.append((occ_start, occ_end))
                if count is not None and generated >= count:
                    stop = True
                    break
            if stop:
                break
            week_monday += timedelta(weeks=interval)

    return occurrences


def parse_ics_busy_events(
    ics_text: str,
    *,
    default_tz: str,
    window_start_utc: datetime,
    window_end_utc: datetime,
) -> list[tuple[str, str, str, str, bool]]:
    """Parse external .ics text into busy (uid, summary, start_utc, end_utc, is_all_day) tuples."""
    lines = _unfold_ics_lines(ics_text)
    cal_tz = default_tz or "Europe/Moscow"
    events: list[tuple[str, str, str, str, bool]] = []

    in_event = False
    sub_depth = 0
    props: dict[str, tuple[dict[str, str], str]] = {}
    exdates: list[tuple[dict[str, str], str]] = []

    for line in lines:
        upper = line.strip().upper()
        if upper == "BEGIN:VEVENT":
            in_event = True
            sub_depth = 0
            props = {}
            exdates = []
            continue
        if upper == "END:VEVENT":
            if in_event:
                in_event = False
                status = (props.get("STATUS", ({}, ""))[1] or "").strip().upper()
                transp = (props.get("TRANSP", ({}, ""))[1] or "").strip().upper()
                if status != "CANCELLED" and transp != "TRANSPARENT" and "DTSTART" in props:
                    s_params, s_val = props["DTSTART"]
                    dt_start, is_all_day = _parse_ics_datetime(s_val, s_params, cal_tz)
                    if dt_start is not None:
                        dt_end: datetime | None = None
                        if "DTEND" in props:
                            e_params, e_val = props["DTEND"]
                            dt_end, _ = _parse_ics_datetime(e_val, e_params, cal_tz)
                        elif "DURATION" in props:
                            dur = _parse_ics_duration(props["DURATION"][1])
                            if dur is not None:
                                dt_end = dt_start + dur
                        if dt_end is None or dt_end <= dt_start:
                            dt_end = dt_start + (timedelta(days=1) if is_all_day else timedelta(hours=1))
                        duration = dt_end - dt_start

                        uid = props.get("UID", ({}, ""))[1].strip() or f"evt-{len(events)}"
                        summary = _unescape_ics_text(props.get("SUMMARY", ({}, ""))[1]) or "Занято"

                        ex_set: set[datetime] = set()
                        for ex_p, ex_v in exdates:
                            for piece in ex_v.split(","):
                                ex_dt, _ = _parse_ics_datetime(piece.strip(), ex_p, cal_tz)
                                if ex_dt is not None:
                                    ex_set.add(ex_dt)

                        if "RRULE" in props:
                            ev_tz = s_params.get("TZID") or cal_tz
                            occs = _expand_rrule(
                                dt_start,
                                duration,
                                props["RRULE"][1],
                                ex_set,
                                is_all_day,
                                ev_tz,
                                window_start_utc,
                                window_end_utc,
                            )
                        else:
                            occs = [(dt_start, dt_end)] if (dt_end > window_start_utc and dt_start < window_end_utc) else []

                        for occ_s, occ_e in occs:
                            if len(events) >= MAX_ICS_EVENTS:
                                break
                            events.append((uid, summary, format_utc(occ_s), format_utc(occ_e), is_all_day))
            if len(events) >= MAX_ICS_EVENTS:
                break
            continue

        if not in_event:
            name, _params, value = _parse_ics_prop(line)
            if name == "X-WR-TIMEZONE" and value.strip():
                cal_tz = value.strip()
            continue

        if upper.startswith("BEGIN:"):
            sub_depth += 1
            continue
        if upper.startswith("END:"):
            if sub_depth > 0:
                sub_depth -= 1
            continue
        if sub_depth > 0:
            continue

        name, params, value = _parse_ics_prop(line)
        if not name:
            continue
        if name == "EXDATE":
            exdates.append((params, value))
        elif name not in props:
            props[name] = (params, value)

    return events


async def _fetch_ics_text_safe(initial_url: str) -> tuple[bool, str, str]:
    """Fetch external .ics URL with SSRF host validation on every redirect hop."""
    url = initial_url
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SEC)
    headers = {"User-Agent": "RitmCRM-CalendarSync/1.0"}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        for _ in range(MAX_ICS_REDIRECTS + 1):
            ok_url, norm_url, err = normalize_ics_url(url)
            if not ok_url:
                return False, "", err
            ok_host, host_err = await validate_public_ics_host(norm_url)
            if not ok_host:
                return False, "", host_err
            try:
                async with session.get(norm_url, allow_redirects=False) as resp:
                    if resp.status in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("Location")
                        if not loc:
                            return False, "", "Некорректный редирект календаря"
                        url = urljoin(norm_url, loc)
                        continue
                    if resp.status != 200:
                        return False, "", f"Сервер календаря вернул ошибку HTTP {resp.status}"
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.content.iter_chunked(65536):
                        total += len(chunk)
                        if total > MAX_ICS_BYTES:
                            return False, "", "Файл календаря слишком большой (более 2 МБ)"
                        chunks.append(chunk)
                    raw_bytes = b"".join(chunks)
                    return True, raw_bytes.decode("utf-8", errors="replace"), ""
            except asyncio.TimeoutError:
                return False, "", "Превышено время ожидания ответа от календаря"
            except Exception as exc:
                logger.warning("External ICS fetch failed for host=%s: %s", urlparse(norm_url).hostname, exc)
                return False, "", "Не удалось загрузить календарь по указанной ссылке"
    return False, "", "Слишком много перенаправлений при загрузке календаря"


async def sync_master_external_calendar(
    repo: CRMRepository,
    master: Master,
    *,
    fetcher: Callable[[str], Awaitable[str]] | None = None,
    now_utc: datetime | None = None,
) -> tuple[bool, int, str]:
    """Fetch, parse, and cache busy intervals from master's external .ics calendar."""
    raw_url = (master.external_ics_url or "").strip()
    if not raw_url:
        await repo.clear_external_calendar_events(master.id)
        await repo.update_master_external_ics(master.id, clear_synced=True, error="")
        return True, 0, ""

    ok_url, norm_url, url_err = normalize_ics_url(raw_url)
    if not ok_url:
        await repo.update_master_external_ics(master.id, error=url_err)
        return False, 0, url_err

    if fetcher is not None:
        try:
            ics_text = await fetcher(norm_url)
        except Exception as exc:
            err = f"Не удалось загрузить календарь: {exc}"
            await repo.update_master_external_ics(master.id, error=err)
            return False, 0, err
    else:
        ok_fetch, ics_text, fetch_err = await _fetch_ics_text_safe(norm_url)
        if not ok_fetch:
            await repo.update_master_external_ics(master.id, error=fetch_err)
            return False, 0, fetch_err

    if "BEGIN:VCALENDAR" not in ics_text.upper():
        err = "Ссылка не содержит корректный календарь формата .ics"
        await repo.update_master_external_ics(master.id, error=err)
        return False, 0, err

    now_dt = now_utc or utc_now()
    events = parse_ics_busy_events(
        ics_text,
        default_tz=master.timezone or "Europe/Moscow",
        window_start_utc=now_dt - timedelta(days=1),
        window_end_utc=now_dt + timedelta(days=60),
    )
    count = await repo.replace_external_calendar_events(
        master.id,
        events,
        synced_at_iso=format_utc(now_dt),
    )
    return True, count, ""
