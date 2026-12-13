"""Aiogram FSM StatesGroup definitions."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class OnboardingFSM(StatesGroup):
    niche = State()
    display_name = State()
    business_title = State()
    bio = State()


class ProfileEditFSM(StatesGroup):
    display_name = State()
    business_title = State()
    bio = State()


class ServiceFormFSM(StatesGroup):
    add_name = State()
    add_duration = State()
    add_price = State()
    edit_name = State()
    edit_duration = State()
    edit_price = State()


class ScheduleFormFSM(StatesGroup):
    edit_hours = State()
    edit_break = State()
    block_date = State()
    block_range = State()
    block_reason = State()


class ClientFormFSM(StatesGroup):
    add_name = State()
    add_phone = State()
    search_query = State()
    edit_note = State()
    edit_tags = State()
    edit_phone = State()


class BookingFormFSM(StatesGroup):
    master_note = State()
    pay_amount = State()
    manual_new_name = State()
    manual_new_phone = State()


class ClientBookingFSM(StatesGroup):
    phone_and_comment = State()


class BroadcastFSM(StatesGroup):
    compose_text = State()


class PromoFSM(StatesGroup):
    enter_code = State()
