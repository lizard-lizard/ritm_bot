"""Shared inline keyboards (welcome, onboarding, cancel/back)."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.db.models import NICHE_PRESETS
from bot.keyboards.callbacks import ClientFlowCB, NavCB


def welcome_kb(*, is_master: bool, has_client_history: bool, webapp_url: str = "") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if webapp_url:
        kb.button(text="📱 Открыть приложение", web_app=WebAppInfo(url=webapp_url))
    if is_master:
        kb.button(text="💼 Кабинет мастера", callback_data=NavCB(action="master"))
    else:
        kb.button(text="🚀 Я мастер / репетитор — создать CRM", callback_data=NavCB(action="onboard"))

    if has_client_history:
        kb.button(text="📅 Мои записи как клиент", callback_data=ClientFlowCB(action="my"))
    kb.adjust(1)
    return kb.as_markup()


def onboarding_niche_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for key, preset in NICHE_PRESETS.items():
        kb.button(text=preset.label, callback_data=NavCB(action="onboard_niche", extra=key))
    kb.button(text="◀️ Отмена", callback_data=NavCB(action="home"))
    kb.adjust(1)
    return kb.as_markup()


def cancel_fsm_kb(back_cb: str = "nav:master:") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=back_cb)]]
    )
