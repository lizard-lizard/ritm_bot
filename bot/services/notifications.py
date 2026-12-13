"""HTML-safe message formatters and safe Telegram message delivery helpers."""

from __future__ import annotations

import html
import logging
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardMarkup, Message

from bot.db.models import PAYMENT_METHOD_LABELS, STATUS_LABELS, WEEKDAY_NAMES_SHORT, AppointmentDetail
from bot.services.slots import utc_to_local

logger = logging.getLogger(__name__)


def esc(text: str | None) -> str:
    """Escape text for Telegram HTML parse mode."""
    return html.escape(text or "")


def format_local_dt(utc_iso: str, tz_name: str) -> str:
    """Format UTC timestamp as 'Пн, 07.12 в 14:30' in master's local timezone."""
    dt = utc_to_local(utc_iso, tz_name)
    wd = WEEKDAY_NAMES_SHORT[dt.weekday()]
    return f"{wd}, {dt.strftime('%d.%m')} в {dt.strftime('%H:%M')}"


def format_appointment_card_for_master(detail: AppointmentDetail) -> str:
    """Render detailed appointment view for the master."""
    a = detail.appointment
    dt_str = format_local_dt(a.start_utc, detail.master_timezone)
    status_str = STATUS_LABELS.get(a.status, a.status)
    lines = [
        f"📌 <b>Запись #{a.id}</b>",
        f"📅 <b>Когда:</b> {dt_str} ({a.duration_min} мин)",
        f"💼 <b>Услуга:</b> {esc(a.service_name)} — {a.price} ₽",
        f"👤 <b>Клиент:</b> {esc(detail.client_name)}",
    ]
    if detail.client_phone:
        lines.append(f"📞 <b>Телефон:</b> <code>{esc(detail.client_phone)}</code>")
    if detail.client_tg_username:
        lines.append(f"💬 <b>Telegram:</b> @{esc(detail.client_tg_username)}")
    elif detail.client_tg_user_id:
        lines.append(f"💬 <b>Telegram:</b> <a href=\"tg://user?id={detail.client_tg_user_id}\">написать клиенту</a>")
    else:
        lines.append("💬 <b>Контакт:</b> оффлайн-клиент")

    lines.append(f"📍 <b>Статус:</b> {status_str}")
    if a.status == "completed" and a.paid_amount is not None:
        pm = PAYMENT_METHOD_LABELS.get(a.payment_method or "", "—")
        lines.append(f"💳 <b>Оплата:</b> {a.paid_amount} ₽ ({pm})")
    if a.client_comment:
        lines.append(f"💭 <b>Комментарий клиента:</b> {esc(a.client_comment)}")
    if a.master_note:
        lines.append(f"📝 <b>Ваша заметка:</b> {esc(a.master_note)}")
    return "\n".join(lines)


def format_appointment_card_for_client(detail: AppointmentDetail) -> str:
    """Render appointment card for the client."""
    a = detail.appointment
    dt_str = format_local_dt(a.start_utc, detail.master_timezone)
    status_str = STATUS_LABELS.get(a.status, a.status)
    lines = [
        f"📅 <b>Запись #{a.id}</b>",
        f"👩‍💼 <b>Специалист:</b> {esc(detail.master_name)} ({esc(detail.master_business_title)})",
        f"💼 <b>Услуга:</b> {esc(a.service_name)} — {a.price} ₽ ({a.duration_min} мин)",
        f"🕒 <b>Время:</b> {dt_str}",
        f"📍 <b>Статус:</b> {status_str}",
    ]
    if a.client_comment:
        lines.append(f"💭 <b>Ваш комментарий:</b> {esc(a.client_comment)}")
    return "\n".join(lines)


async def safe_edit_text(
    message: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Edit message text, falling back to answer() when message has no editable text."""
    if not message.text:
        await message.answer(text, reply_markup=reply_markup)
        return
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        low = str(exc).lower()
        if "message is not modified" in low:
            return
        if "there is no text in the message to edit" in low:
            await message.answer(text, reply_markup=reply_markup)
            return
        raise


async def safe_send_message(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    """Send message safely, returning False if user blocked the bot or chat is invalid."""
    try:
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)
        return True
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.warning("Failed to send message to chat_id=%s: %s", chat_id, exc)
        return False
