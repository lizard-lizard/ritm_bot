"""Timezone-aware slot calculation and date helpers."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from bot.db.models import Appointment, BlockedSlot, ExternalCalendarEvent, Master, WorkingHours
from bot.db.repository import parse_utc, utc_now


POPULAR_TIMEZONES: tuple[tuple[str, str], ...] = (
    ("Europe/Moscow", "Москва (UTC+3)"),
    ("Europe/Kaliningrad", "Калининград (UTC+2)"),
    ("Europe/Samara", "Самара (UTC+4)"),
    ("Asia/Yekaterinburg", "Екатеринбург (UTC+5)"),
    ("Asia/Omsk", "Омск (UTC+6)"),
    ("Asia/Novosibirsk", "Новосибирск (UTC+7)"),
    ("Asia/Irkutsk", "Иркутск (UTC+8)"),
    ("Asia/Vladivostok", "Владивосток (UTC+10)"),
    ("Asia/Almaty", "Алматы / Астана (UTC+5)"),
    ("Asia/Tashkent", "Ташкент (UTC+5)"),
    ("Europe/Minsk", "Минск (UTC+3)"),
    ("Asia/Tbilisi", "Тбилиси (UTC+4)"),
)


def get_zone(tz_name: str) -> ZoneInfo:
    """Return ZoneInfo, falling back to Europe/Moscow if invalid."""
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("Europe/Moscow")


def _parse_hhmm(value: str) -> int:
    """Convert 'HH:MM' to minutes since 00:00."""
    hh, mm = value.split(":")
    return int(hh) * 60 + int(mm)


def _format_hhmm(minutes: int) -> str:
    """Convert minutes since 00:00 to 'HH:MM'."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def local_to_utc(target_date: date, time_str: str, tz_name: str) -> datetime:
    """Convert master-local date + 'HH:MM' into an aware UTC datetime."""
    hh, mm = map(int, time_str.split(":"))
    tz = get_zone(tz_name)
    local_dt = datetime.combine(target_date, time(hour=hh, minute=mm), tzinfo=tz)
    return local_dt.astimezone(timezone.utc)


def utc_to_local(utc_iso: str, tz_name: str) -> datetime:
    """Convert canonical UTC ISO string to master-local aware datetime."""
    dt = parse_utc(utc_iso)
    return dt.astimezone(get_zone(tz_name))


def month_bounds_utc(now_utc: datetime, tz_name: str) -> tuple[datetime, datetime]:
    """Return (month_start_utc, next_month_start_utc) in master's local timezone."""
    tz = get_zone(tz_name)
    local_now = now_utc.astimezone(tz)
    month_start_local = datetime(local_now.year, local_now.month, 1, 0, 0, 0, tzinfo=tz)
    if local_now.month == 12:
        next_month_local = datetime(local_now.year + 1, 1, 1, 0, 0, 0, tzinfo=tz)
    else:
        next_month_local = datetime(local_now.year, local_now.month + 1, 1, 0, 0, 0, tzinfo=tz)
    return month_start_local.astimezone(timezone.utc), next_month_local.astimezone(timezone.utc)


def day_bounds_utc(target_date: date, tz_name: str) -> tuple[datetime, datetime]:
    """Return (day_start_utc, next_day_start_utc) for a local calendar date."""
    tz = get_zone(tz_name)
    start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and a_end > b_start


def get_available_slots(
    *,
    master: Master,
    working_hours: list[WorkingHours],
    blocked_slots: list[BlockedSlot],
    appointments: list[Appointment],
    target_date: date,
    duration_min: int,
    now_utc: datetime | None = None,
    min_lead_minutes: int = 30,
    external_events: list[ExternalCalendarEvent] | None = None,
) -> list[str]:
    """Return free local 'HH:MM' start times on target_date for a service of duration_min."""
    if duration_min <= 0:
        return []

    now_dt = (now_utc or utc_now()).astimezone(timezone.utc)
    tz = get_zone(master.timezone)
    local_now = now_dt.astimezone(tz)

    if target_date < local_now.date():
        return []

    day_wh = next((w for w in working_hours if w.weekday == target_date.weekday()), None)
    if day_wh is None or not day_wh.is_working:
        return []

    work_start = _parse_hhmm(day_wh.start_time)
    work_end = _parse_hhmm(day_wh.end_time)
    if work_end <= work_start:
        return []

    target_date_str = target_date.isoformat()
    busy_intervals: list[tuple[int, int]] = []

    # Break window
    if day_wh.break_start and day_wh.break_end:
        b_start = _parse_hhmm(day_wh.break_start)
        b_end = _parse_hhmm(day_wh.break_end)
        if b_end > b_start:
            busy_intervals.append((b_start, b_end))

    # Blocked slots for this date
    for block in blocked_slots:
        if block.block_date != target_date_str:
            continue
        if block.start_time is None or block.end_time is None:
            return []  # Entire day blocked
        bs = _parse_hhmm(block.start_time)
        be = _parse_hhmm(block.end_time)
        if be > bs:
            busy_intervals.append((bs, be))

    # Active appointments converted into local minutes on target_date (with master buffer)
    day_start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    day_end_local = day_start_local + timedelta(days=1)
    buf = timedelta(minutes=max(0, master.buffer_min))

    for appt in appointments:
        if appt.status not in ("pending", "confirmed"):
            continue
        a_start_local = utc_to_local(appt.start_utc, master.timezone) - buf
        a_end_local = utc_to_local(appt.end_utc, master.timezone) + buf
        if a_end_local <= day_start_local or a_start_local >= day_end_local:
            continue
        start_min = max(0, int((a_start_local - day_start_local).total_seconds() // 60))
        end_min = min(24 * 60, int((a_end_local - day_start_local).total_seconds() + 59) // 60)
        if end_min > start_min:
            busy_intervals.append((start_min, end_min))

    # External Apple/Google calendar busy events
    if external_events:
        for ev in external_events:
            ev_start_local = utc_to_local(ev.start_utc, master.timezone)
            ev_end_local = utc_to_local(ev.end_utc, master.timezone)
            if ev_end_local <= day_start_local or ev_start_local >= day_end_local:
                continue
            start_min = max(0, int((ev_start_local - day_start_local).total_seconds() // 60))
            end_min = min(24 * 60, int((ev_end_local - day_start_local).total_seconds() + 59) // 60)
            if end_min > start_min:
                busy_intervals.append((start_min, end_min))

    # Earliest allowed start today (current local time + lead buffer)
    min_start_today = -1
    if target_date == local_now.date():
        earliest_dt = local_now + timedelta(minutes=min_lead_minutes)
        if earliest_dt.date() > target_date:
            return []
        min_start_today = earliest_dt.hour * 60 + earliest_dt.minute

    step = max(5, master.slot_step_min)
    slots: list[str] = []
    cursor = work_start
    while cursor + duration_min <= work_end:
        if target_date == local_now.date() and cursor < min_start_today:
            cursor += step
            continue
        slot_end = cursor + duration_min
        if not any(_overlaps(cursor, slot_end, bs, be) for bs, be in busy_intervals):
            slots.append(_format_hhmm(cursor))
        cursor += step

    return slots


def get_available_dates(
    *,
    master: Master,
    working_hours: list[WorkingHours],
    blocked_slots: list[BlockedSlot],
    appointments: list[Appointment],
    duration_min: int,
    days_ahead: int = 14,
    now_utc: datetime | None = None,
    external_events: list[ExternalCalendarEvent] | None = None,
) -> list[tuple[date, int]]:
    """Return list of (local_date, available_slot_count) for the next days_ahead days."""
    now_dt = now_utc or utc_now()
    local_today = now_dt.astimezone(get_zone(master.timezone)).date()
    dates: list[tuple[date, int]] = []
    for offset in range(days_ahead):
        d = local_today + timedelta(days=offset)
        slots = get_available_slots(
            master=master,
            working_hours=working_hours,
            blocked_slots=blocked_slots,
            appointments=appointments,
            target_date=d,
            duration_min=duration_min,
            now_utc=now_dt,
            external_events=external_events,
        )
        if slots:
            dates.append((d, len(slots)))
    return dates
