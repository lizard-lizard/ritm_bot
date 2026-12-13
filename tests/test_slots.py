"""Tests for timezone-aware slot calculation."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from bot.db.models import Appointment, BlockedSlot, Master, WorkingHours
from bot.db.repository import format_utc
from bot.services.slots import get_available_dates, get_available_slots, local_to_utc, utc_to_local


def _make_master(tz: str = "Europe/Moscow", step: int = 30, buffer_min: int = 15) -> Master:
    return Master(
        id=1,
        tg_user_id=100,
        slug="anna",
        display_name="Анна",
        business_title="Мастер маникюра",
        niche="beauty",
        bio="",
        timezone=tz,
        slot_step_min=step,
        buffer_min=buffer_min,
        auto_confirm=True,
        cancel_limit_hours=3,
        plan="free",
        pro_until=None,
        trial_used=False,
        morning_digest_hour=8,
        last_digest_date=None,
        created_at="2026-12-01T00:00:00Z",
    )


def _make_wh(weekday: int, *, is_working: bool = True, brk: tuple[str, str] | None = None) -> WorkingHours:
    return WorkingHours(
        id=weekday + 1,
        master_id=1,
        weekday=weekday,
        is_working=is_working,
        start_time="10:00",
        end_time="16:00",
        break_start=brk[0] if brk else None,
        break_end=brk[1] if brk else None,
    )


def test_working_hours_break_and_duration_boundary() -> None:
    master = _make_master(step=60, buffer_min=0)
    target = date(2026, 12, 14)  # Monday
    wh = [_make_wh(0, brk=("12:00", "13:00"))]
    now = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)

    # 90-min service: 10:00-11:30 OK, 11:00-12:30 overlaps break, 12:00 overlaps break,
    # 13:00-14:30 OK, 14:00-15:30 OK, 15:00-16:30 exceeds 16:00
    slots = get_available_slots(
        master=master,
        working_hours=wh,
        blocked_slots=[],
        appointments=[],
        target_date=target,
        duration_min=90,
        now_utc=now,
    )
    assert slots == ["10:00", "13:00", "14:00"]


def test_blocked_full_day_and_partial_range() -> None:
    master = _make_master(step=60, buffer_min=0)
    target = date(2026, 12, 14)
    wh = [_make_wh(0)]
    now = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)

    # Partial block 11:00-13:00
    partial = [BlockedSlot(id=1, master_id=1, block_date="2026-12-14", start_time="11:00", end_time="13:00", reason="врач")]
    slots = get_available_slots(
        master=master,
        working_hours=wh,
        blocked_slots=partial,
        appointments=[],
        target_date=target,
        duration_min=60,
        now_utc=now,
    )
    assert slots == ["10:00", "13:00", "14:00", "15:00"]

    # Full day block
    full = [BlockedSlot(id=2, master_id=1, block_date="2026-12-14", start_time=None, end_time=None, reason="отпуск")]
    assert (
        get_available_slots(
            master=master,
            working_hours=wh,
            blocked_slots=full,
            appointments=[],
            target_date=target,
            duration_min=60,
            now_utc=now,
        )
        == []
    )


def test_appointment_buffer_and_cancelled_ignored() -> None:
    master = _make_master(step=30, buffer_min=15)
    target = date(2026, 12, 14)
    wh = [_make_wh(0)]
    now = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)

    s_utc = local_to_utc(target, "11:00", "Europe/Moscow")
    e_utc = s_utc + timedelta(minutes=60)
    active_appt = Appointment(
        id=1, master_id=1, client_id=1, service_id=1, service_name="Урок", price=1000,
        duration_min=60, start_utc=format_utc(s_utc), end_utc=format_utc(e_utc),
        status="confirmed", payment_method=None, paid_amount=None,
        client_comment="", master_note="", reminded_24h=False, reminded_2h=False, created_at="",
    )
    # Cancelled booking at 14:00 should NOT block 14:00
    c_start = local_to_utc(target, "14:00", "Europe/Moscow")
    cancelled_appt = Appointment(
        id=2, master_id=1, client_id=1, service_id=1, service_name="Урок", price=1000,
        duration_min=60, start_utc=format_utc(c_start), end_utc=format_utc(c_start + timedelta(minutes=60)),
        status="cancelled_client", payment_method=None, paid_amount=None,
        client_comment="", master_note="", reminded_24h=False, reminded_2h=False, created_at="",
    )

    slots = get_available_slots(
        master=master,
        working_hours=wh,
        blocked_slots=[],
        appointments=[active_appt, cancelled_appt],
        target_date=target,
        duration_min=60,
        now_utc=now,
    )
    # Active 11:00-12:00 with 15m buffer blocks [10:45, 12:15]:
    # 10:00 (10:00-11:00 overlaps 10:45), 10:30, 11:00, 11:30, 12:00 all blocked; 12:30 is free!
    assert "10:00" not in slots
    assert "12:00" not in slots
    assert "12:30" in slots
    assert "14:00" in slots


def test_past_slots_filtered_and_timezone_roundtrip() -> None:
    master = _make_master(tz="Asia/Almaty", step=60, buffer_min=0)
    target = date(2026, 12, 14)
    wh = [_make_wh(0)]
    # 12:10 Almaty (UTC+5) == 07:10 UTC; with 30m lead buffer earliest is 12:40 -> 13:00+
    now = datetime(2026, 12, 14, 7, 10, tzinfo=timezone.utc)
    slots = get_available_slots(
        master=master,
        working_hours=wh,
        blocked_slots=[],
        appointments=[],
        target_date=target,
        duration_min=60,
        now_utc=now,
    )
    assert slots == ["13:00", "14:00", "15:00"]

    utc_dt = local_to_utc(target, "13:00", "Asia/Almaty")
    assert utc_dt.hour == 8
    local_back = utc_to_local(format_utc(utc_dt), "Asia/Almaty")
    assert local_back.hour == 13


def test_get_available_dates_skips_non_working_days() -> None:
    master = _make_master(step=60, buffer_min=0)
    wh = [_make_wh(0, is_working=True), _make_wh(1, is_working=False)]
    now = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)  # Sunday
    dates = get_available_dates(
        master=master,
        working_hours=wh,
        blocked_slots=[],
        appointments=[],
        duration_min=60,
        days_ahead=4,
        now_utc=now,
    )
    # Only Monday 2026-12-14 has working hours
    assert dates == [(date(2026, 12, 14), 6)]
