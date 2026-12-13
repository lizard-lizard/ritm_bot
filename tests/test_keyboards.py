"""Tests ensuring all inline keyboard callback_data payloads are valid and <= 64 bytes."""

from __future__ import annotations

from datetime import date
from aiogram.types import InlineKeyboardMarkup

from bot.db.models import Appointment, AppointmentDetail, BlockedSlot, Client, ClientWithStats, Master, Service, WorkingHours
from bot.keyboards.client_kb import (
    client_booking_detail_kb,
    client_confirm_kb,
    client_dates_kb,
    client_master_card_kb,
    client_my_bookings_kb,
    client_slots_kb,
)
from bot.keyboards.common_kb import cancel_fsm_kb, onboarding_niche_kb, welcome_kb
from bot.keyboards.master_kb import (
    analytics_kb,
    blocked_slots_kb,
    booking_detail_kb,
    bookings_list_kb,
    broadcast_confirm_kb,
    broadcast_segment_kb,
    client_detail_kb,
    clients_list_kb,
    manual_booking_clients_kb,
    manual_booking_dates_kb,
    manual_booking_services_kb,
    manual_booking_slots_kb,
    master_dashboard_kb,
    master_settings_kb,
    payment_method_kb,
    pro_menu_kb,
    schedule_day_kb,
    schedule_menu_kb,
    service_detail_kb,
    services_list_kb,
    timezone_picker_kb,
)


def _assert_kb_valid(markup: InlineKeyboardMarkup) -> None:
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data is not None:
                raw = btn.callback_data.encode("utf-8")
                assert 0 < len(raw) <= 64, f"Callback too long ({len(raw)}b): {btn.callback_data}"


def test_all_keyboards_pack_under_64_bytes() -> None:
    master = Master(
        id=9999, tg_user_id=123, slug="anna", display_name="Анна",
        business_title="Маникюр", niche="beauty", bio="", timezone="Europe/Moscow",
        slot_step_min=30, buffer_min=15, auto_confirm=True, cancel_limit_hours=3,
        plan="free", pro_until=None, trial_used=False, morning_digest_hour=8,
        last_digest_date=None, created_at="2026-12-01T00:00:00Z",
    )
    svc = Service(id=8888, master_id=9999, name="Маникюр", duration_min=120, price=2000, description="", is_active=True, sort_order=0)
    wh = WorkingHours(id=1, master_id=9999, weekday=0, is_working=True, start_time="10:00", end_time="20:00", break_start="13:00", break_end="14:00")
    blk = BlockedSlot(id=777, master_id=9999, block_date="2026-12-20", start_time="14:00", end_time="16:00", reason="отдых")
    cli = Client(id=6666, master_id=9999, tg_user_id=111, tg_username="u", name="Алиса", phone="", notes="", tags="VIP", created_at="")
    cli_stats = ClientWithStats(client=cli, visits_count=2, upcoming_count=1, no_shows_count=0, ltv=4000, last_visit_utc=None)
    appt = Appointment(
        id=5555, master_id=9999, client_id=6666, service_id=8888, service_name="Маникюр",
        price=2000, duration_min=120, start_utc="2026-12-15T10:00:00Z", end_utc="2026-12-15T12:00:00Z",
        status="pending", payment_method=None, paid_amount=None, client_comment="", master_note="",
        reminded_24h=False, reminded_2h=False, created_at="",
    )
    detail = AppointmentDetail(
        appointment=appt, client_name="Алиса", client_tg_user_id=111, client_tg_username="u",
        client_phone="", master_name="Анна", master_business_title="Маникюр", master_tg_user_id=123,
        master_timezone="Europe/Moscow", master_slug="anna", master_plan="free", master_pro_until=None,
    )

    markups = [
        welcome_kb(is_master=True, has_client_history=True),
        onboarding_niche_kb(),
        cancel_fsm_kb(),
        master_dashboard_kb(False),
        master_settings_kb(master),
        timezone_picker_kb(),
        services_list_kb([svc]),
        service_detail_kb(svc),
        schedule_menu_kb([wh]),
        schedule_day_kb(wh),
        blocked_slots_kb([blk]),
        bookings_list_kb([detail], "today", "Europe/Moscow"),
        booking_detail_kb(detail, "history"),
        payment_method_kb(5555, "tomorrow"),
        manual_booking_clients_kb([cli_stats]),
        manual_booking_services_kb([svc]),
        manual_booking_dates_kb([(date(2026, 12, 15), 4)]),
        manual_booking_slots_kb(["10:00", "12:30"]),
        clients_list_kb([cli_stats], filter_mode="sleeping", page=1, is_pro_active=True),
        client_detail_kb(6666, "sleeping_1", True),
        analytics_kb(True, 30),
        broadcast_segment_kb(),
        broadcast_confirm_kb("sleeping"),
        pro_menu_kb(is_pro_active=False, trial_available=True, stars_price=150, rub_price=299, has_provider_token=True),
        client_master_card_kb(9999, [svc], True),
        client_dates_kb(9999, 8888, [(date(2026, 12, 15), 3)]),
        client_slots_kb(9999, 8888, "20261215", ["10:00", "14:30"]),
        client_confirm_kb(9999, 8888, "20261215_1000"),
        client_my_bookings_kb([detail], [master], True),
        client_booking_detail_kb(detail, True),
    ]
    for m in markups:
        _assert_kb_valid(m)
