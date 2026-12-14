"""Inline keyboards for Client self-booking and 'My Bookings'."""

from __future__ import annotations

from datetime import date
from aiogram.types import InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.db.models import WEEKDAY_NAMES_SHORT, AppointmentDetail, Master, Service
from bot.keyboards.callbacks import ClientFlowCB, NavCB
from bot.services.slots import utc_to_local


def client_master_card_kb(
    master_id: int,
    services: list[Service],
    show_master_return: bool,
    webapp_url: str = "",
    master_slug: str = "",
    service_id: int | None = None,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if webapp_url and master_slug:
        url = f"{webapp_url.rstrip('/')}/?slug={master_slug}"
        if service_id:
            url += f"&service_id={service_id}"
        kb.button(text="📱 Записаться в приложении", web_app=WebAppInfo(url=url))
    for svc in services:
        kb.button(
            text=f"✨ {svc.name} · {svc.price} ₽ ({svc.duration_min} мин)",
            callback_data=ClientFlowCB(action="svc", m_id=master_id, s_id=svc.id),
        )
    kb.button(text="📅 Мои записи", callback_data=ClientFlowCB(action="my"))
    if show_master_return:
        kb.button(text="💼 Вернуться в кабинет мастера", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def client_dates_kb(master_id: int, service_id: int, dates: list[tuple[date, int]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d, cnt in dates:
        wd = WEEKDAY_NAMES_SHORT[d.weekday()]
        kb.button(
            text=f"{wd}, {d.strftime('%d.%m')} ({cnt} окон)",
            callback_data=ClientFlowCB(action="dt", m_id=master_id, s_id=service_id, arg=d.strftime("%Y%m%d")),
        )
    kb.button(text="◀️ К услугам", callback_data=ClientFlowCB(action="card", m_id=master_id))
    kb.adjust(2)
    return kb.as_markup()


def client_slots_kb(master_id: int, service_id: int, date_str: str, slots: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in slots:
        kb.button(
            text=s,
            callback_data=ClientFlowCB(action="tm", m_id=master_id, s_id=service_id, arg=f"{date_str}_{s.replace(':', '')}"),
        )
    kb.button(text="◀️ Другая дата", callback_data=ClientFlowCB(action="svc", m_id=master_id, s_id=service_id))
    kb.adjust(4)
    return kb.as_markup()


def client_confirm_kb(master_id: int, service_id: int, slot_arg: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить запись", callback_data=ClientFlowCB(action="go", m_id=master_id, s_id=service_id, arg=slot_arg))
    kb.button(text="◀️ Изменить время", callback_data=ClientFlowCB(action="dt", m_id=master_id, s_id=service_id, arg=slot_arg.split("_")[0]))
    kb.adjust(1)
    return kb.as_markup()


def client_my_bookings_kb(
    upcoming: list[AppointmentDetail],
    masters: list[Master],
    is_master_user: bool,
    webapp_url: str = "",
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if webapp_url:
        kb.button(text="📱 Открыть приложение", web_app=WebAppInfo(url=webapp_url))
    for d in upcoming:
        a = d.appointment
        local_dt = utc_to_local(a.start_utc, d.master_timezone)
        icon = "⏳" if a.status == "pending" else "✅"
        kb.button(
            text=f"{icon} {local_dt.strftime('%d.%m %H:%M')} · {d.master_name} ({a.service_name})",
            callback_data=ClientFlowCB(action="view", m_id=a.master_id, s_id=a.service_id, arg=str(a.id)),
        )
    for m in masters[:5]:
        kb.button(
            text=f"➕ Записаться к {m.display_name}",
            callback_data=ClientFlowCB(action="card", m_id=m.id),
        )
    if is_master_user:
        kb.button(text="💼 Кабинет мастера", callback_data=NavCB(action="master"))
    else:
        kb.button(text="🚀 Создать свою CRM как мастер", callback_data=NavCB(action="onboard"))
    kb.adjust(1)
    return kb.as_markup()


def client_booking_detail_kb(
    detail: AppointmentDetail,
    can_cancel: bool,
    *,
    google_cal_url: str = "",
    apple_cal_url: str = "",
) -> InlineKeyboardMarkup:
    a = detail.appointment
    kb = InlineKeyboardBuilder()
    rows: list[int] = []
    if a.status in ("pending", "confirmed"):
        cal_btns = 0
        if google_cal_url:
            kb.button(text="📅 Google Календарь", url=google_cal_url)
            cal_btns += 1
        if apple_cal_url:
            kb.button(text="🍏 Apple Календарь", url=apple_cal_url)
            cal_btns += 1
        if cal_btns:
            rows.append(cal_btns)
        if can_cancel:
            kb.button(
                text="🔄 Перенести запись",
                callback_data=ClientFlowCB(action="resch", m_id=a.master_id, s_id=a.service_id, arg=str(a.id)),
            )
            kb.button(
                text="❌ Отменить запись",
                callback_data=ClientFlowCB(action="can", m_id=a.master_id, s_id=a.service_id, arg=str(a.id)),
            )
            rows.extend([1, 1])
    else:
        kb.button(
            text="🔁 Записаться снова",
            callback_data=ClientFlowCB(action="card", m_id=a.master_id),
        )
        rows.append(1)
    kb.button(text="◀️ Мои записи", callback_data=ClientFlowCB(action="my"))
    rows.append(1)
    kb.adjust(*rows)
    return kb.as_markup()
