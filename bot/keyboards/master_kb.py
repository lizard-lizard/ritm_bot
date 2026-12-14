"""Inline keyboards for Master CRM sections."""

from __future__ import annotations

from datetime import date
from aiogram.types import InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.db.models import (
    WEEKDAY_NAMES_SHORT,
    AppointmentDetail,
    BlockedSlot,
    ClientWithStats,
    Master,
    Service,
    WorkingHours,
)
from bot.keyboards.callbacks import (
    AnalyticsCB,
    BookingCB,
    BroadcastCB,
    ClientCB,
    ClientFlowCB,
    NavCB,
    ProCB,
    ScheduleCB,
    ServiceCB,
)
from bot.services.slots import POPULAR_TIMEZONES, utc_to_local


def master_dashboard_kb(is_pro_active: bool, webapp_url: str = "") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if webapp_url:
        kb.button(text="📱 Открыть CRM-приложение", web_app=WebAppInfo(url=webapp_url))
    kb.button(text="📅 Записи", callback_data=BookingCB(action="list", arg="today"))
    kb.button(text="➕ Записать клиента", callback_data=BookingCB(action="man_start"))
    kb.button(text="👥 Клиенты", callback_data=ClientCB(action="list", arg="all_0"))
    kb.button(text="💼 Услуги", callback_data=ServiceCB(action="list"))
    kb.button(text="🗓 График и окна", callback_data=ScheduleCB(action="menu"))
    kb.button(text="📊 Аналитика", callback_data=AnalyticsCB(action="view", days=30))
    kb.button(text="📣 Рассылка" + ("" if is_pro_active else " 🔒"), callback_data=BroadcastCB(action="menu"))
    kb.button(text="🔗 Моя ссылка и QR", callback_data=NavCB(action="link"))
    kb.button(text="⚙️ Настройки", callback_data=NavCB(action="settings"))
    kb.button(text="💎 Pro-тариф" if not is_pro_active else "💎 Мой Pro", callback_data=ProCB(action="menu"))
    kb.button(text="👤 Режим клиента", callback_data=ClientFlowCB(action="my"))
    if webapp_url:
        kb.adjust(1, 2, 2, 2, 2, 2, 1)
    else:
        kb.adjust(2, 2, 2, 2, 2, 1)
    return kb.as_markup()


def master_settings_kb(master: Master) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    auto_lbl = "✅ Авто-подтверждение: ВКЛ" if master.auto_confirm else "⏳ Авто-подтверждение: ВЫКЛ"
    kb.button(text="✏️ Имя мастера", callback_data=NavCB(action="set_name"))
    kb.button(text="🏷 Специализация", callback_data=NavCB(action="set_title"))
    kb.button(text="📝 Описание / адрес", callback_data=NavCB(action="set_bio"))
    kb.button(text=f"🌍 Часовой пояс", callback_data=NavCB(action="set_tz"))
    kb.button(text=auto_lbl, callback_data=NavCB(action="tog_auto"))
    kb.button(text=f"⏱ Шаг слотов: {master.slot_step_min} мин", callback_data=NavCB(action="cyc_step"))
    kb.button(text=f"☕ Перерыв между записями: {master.buffer_min} мин", callback_data=NavCB(action="cyc_buf"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def timezone_picker_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for tz_id, label in POPULAR_TIMEZONES:
        kb.button(text=label, callback_data=NavCB(action="pick_tz", extra=tz_id))
    kb.button(text="◀️ Назад", callback_data=NavCB(action="settings"))
    kb.adjust(2, 2, 2, 2, 2, 2, 1)
    return kb.as_markup()


def services_list_kb(services: list[Service]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for svc in services:
        mark = "✅" if svc.is_active else "⏸"
        kb.button(
            text=f"{mark} {svc.name} · {svc.price} ₽ ({svc.duration_min}м)",
            callback_data=ServiceCB(action="view", id=svc.id),
        )
    kb.button(text="➕ Добавить услугу", callback_data=ServiceCB(action="add"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def service_detail_kb(service: Service) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✏️ Название", callback_data=ServiceCB(action="edit_n", id=service.id))
    kb.button(text="💰 Цена", callback_data=ServiceCB(action="edit_p", id=service.id))
    kb.button(text="⏱ Длительность", callback_data=ServiceCB(action="edit_d", id=service.id))
    tog_txt = "⏸ Скрыть услугу" if service.is_active else "✅ Включить услугу"
    kb.button(text=tog_txt, callback_data=ServiceCB(action="toggle", id=service.id))
    kb.button(text="🗑 Удалить", callback_data=ServiceCB(action="del", id=service.id))
    if service.is_active:
        kb.button(text="🔗 Ссылка и QR услуги", callback_data=ServiceCB(action="qr", id=service.id))
        kb.button(text="◀️ К услугам", callback_data=ServiceCB(action="list"))
        kb.adjust(2, 1, 2, 1, 1)
    else:
        kb.button(text="◀️ К услугам", callback_data=ServiceCB(action="list"))
        kb.adjust(2, 1, 2, 1)
    return kb.as_markup()


def schedule_menu_kb(hours: list[WorkingHours]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for wh in hours:
        wd = WEEKDAY_NAMES_SHORT[wh.weekday]
        if wh.is_working:
            brk = f" (☕ {wh.break_start}-{wh.break_end})" if wh.break_start and wh.break_end else ""
            label = f"✅ {wd}: {wh.start_time}–{wh.end_time}{brk}"
        else:
            label = f"🚫 {wd}: Выходной"
        kb.button(text=label, callback_data=ScheduleCB(action="day", val=wh.weekday))
    kb.button(text="🚧 Блокировки дат / отпуск", callback_data=ScheduleCB(action="blocks"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def schedule_day_kb(wh: WorkingHours) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    tog = "🚫 Сделать выходным" if wh.is_working else "✅ Сделать рабочим"
    kb.button(text=tog, callback_data=ScheduleCB(action="toggle", val=wh.weekday))
    kb.button(text="🕒 Изменить часы работы", callback_data=ScheduleCB(action="hours", val=wh.weekday))
    kb.button(text="☕ Указать обед/перерыв", callback_data=ScheduleCB(action="brk", val=wh.weekday))
    if wh.break_start:
        kb.button(text="🧹 Убрать перерыв", callback_data=ScheduleCB(action="brk_clr", val=wh.weekday))
    kb.button(text="◀️ К графику", callback_data=ScheduleCB(action="menu"))
    kb.adjust(1)
    return kb.as_markup()


def blocked_slots_kb(blocks: list[BlockedSlot]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for b in blocks[:15]:
        time_part = f"{b.start_time}–{b.end_time}" if b.start_time and b.end_time else "весь день"
        reason = f" ({b.reason})" if b.reason else ""
        kb.button(text=f"🗑 {b.block_date} · {time_part}{reason}", callback_data=ScheduleCB(action="blk_del", val=b.id))
    kb.button(text="➕ Заблокировать дату / время", callback_data=ScheduleCB(action="blk_add"))
    kb.button(text="◀️ К графику", callback_data=ScheduleCB(action="menu"))
    kb.adjust(1)
    return kb.as_markup()


def bookings_list_kb(details: list[AppointmentDetail], active_tab: str, tz_name: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    # Filter tabs
    tabs = [
        ("today", "Сегодня"),
        ("tomorrow", "Завтра"),
        ("week", "7 дней"),
        ("pending", "Ожидают"),
        ("history", "История"),
    ]
    for code, title in tabs:
        prefix = "• " if code == active_tab else ""
        kb.button(text=f"{prefix}{title}", callback_data=BookingCB(action="list", arg=code))

    for d in details[:15]:
        a = d.appointment
        local_dt = utc_to_local(a.start_utc, tz_name)
        icon = {"pending": "⏳", "confirmed": "✅", "completed": "💰", "no_show": "👻"}.get(a.status, "❌")
        kb.button(
            text=f"{icon} {local_dt.strftime('%d.%m %H:%M')} · {d.client_name} ({a.service_name})",
            callback_data=BookingCB(action="view", id=a.id, arg=active_tab),
        )
    kb.button(text="➕ Записать клиента вручную", callback_data=BookingCB(action="man_start"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
    kb.adjust(3, 2, *([1] * len(details[:15])), 1, 1)
    return kb.as_markup()


def booking_detail_kb(detail: AppointmentDetail, back_tab: str = "today") -> InlineKeyboardMarkup:
    a = detail.appointment
    kb = InlineKeyboardBuilder()
    if a.status == "pending":
        kb.button(text="✅ Подтвердить", callback_data=BookingCB(action="ok", id=a.id, arg=back_tab))
    if a.status in ("pending", "confirmed"):
        kb.button(text="💰 Завершить и оплата", callback_data=BookingCB(action="pay_menu", id=a.id, arg=back_tab))
        kb.button(text="👻 Неявка", callback_data=BookingCB(action="noshow", id=a.id, arg=back_tab))
        kb.button(text="🚫 Отменить", callback_data=BookingCB(action="can", id=a.id, arg=back_tab))
    kb.button(text="📝 Заметка мастера", callback_data=BookingCB(action="note", id=a.id, arg=back_tab))
    kb.button(text="👤 Карточка клиента", callback_data=ClientCB(action="view", id=a.client_id, arg="all_0"))
    kb.button(text="◀️ К списку записей", callback_data=BookingCB(action="list", arg=back_tab))
    kb.adjust(2)
    return kb.as_markup()


def payment_method_kb(appointment_id: int, back_tab: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for method, label in (
        ("cash", "💵 Наличные"),
        ("card", "💳 Карта"),
        ("transfer", "📲 Перевод"),
        ("free", "🎁 Бесплатно (0 ₽)"),
    ):
        kb.button(text=label, callback_data=BookingCB(action="pay", id=appointment_id, arg=f"{method}_{back_tab}"))
    kb.button(text="◀️ Назад", callback_data=BookingCB(action="view", id=appointment_id, arg=back_tab))
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def manual_booking_clients_kb(clients: list[ClientWithStats]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Новый оффлайн-клиент", callback_data=BookingCB(action="man_newcli"))
    for item in clients[:15]:
        c = item.client
        kb.button(text=f"👤 {c.name}" + (f" ({c.phone})" if c.phone else ""), callback_data=BookingCB(action="man_cli", id=c.id))
    kb.button(text="❌ Отмена", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def manual_booking_services_kb(services: list[Service]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for svc in services:
        kb.button(
            text=f"{svc.name} · {svc.price} ₽ ({svc.duration_min}м)",
            callback_data=BookingCB(action="man_svc", id=svc.id),
        )
    kb.button(text="❌ Отмена", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def manual_booking_dates_kb(dates: list[tuple[date, int]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d, cnt in dates:
        wd = WEEKDAY_NAMES_SHORT[d.weekday()]
        kb.button(
            text=f"{wd} {d.strftime('%d.%m')} ({cnt})",
            callback_data=BookingCB(action="man_dt", arg=d.strftime("%Y%m%d")),
        )
    kb.button(text="❌ Отмена", callback_data=NavCB(action="master"))
    kb.adjust(2)
    return kb.as_markup()


def manual_booking_slots_kb(slots: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in slots:
        kb.button(text=s, callback_data=BookingCB(action="man_tm", arg=s.replace(":", "")))
    kb.button(text="◀️ Другая дата", callback_data=BookingCB(action="man_dates_back"))
    kb.adjust(4)
    return kb.as_markup()


def clients_list_kb(
    clients: list[ClientWithStats],
    *,
    filter_mode: str,
    page: int,
    is_pro_active: bool,
    page_size: int = 8,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    # Filters
    f_all = "• Все" if filter_mode == "all" else "Все"
    f_vip = ("• ⭐ VIP" if filter_mode == "vip" else "⭐ VIP") + ("" if is_pro_active else " 🔒")
    f_slp = ("• 😴 Спящие" if filter_mode == "sleeping" else "😴 Спящие") + ("" if is_pro_active else " 🔒")
    kb.button(text=f_all, callback_data=ClientCB(action="list", arg="all_0"))
    kb.button(text=f_vip, callback_data=ClientCB(action="list", arg="vip_0"))
    kb.button(text=f_slp, callback_data=ClientCB(action="list", arg="sleeping_0"))

    start = page * page_size
    chunk = clients[start : start + page_size]
    for item in chunk:
        c = item.client
        vip_mark = "⭐ " if "vip" in c.tags.lower() else ""
        kb.button(
            text=f"{vip_mark}{c.name} · {item.visits_count} виз. · {item.ltv} ₽",
            callback_data=ClientCB(action="view", id=c.id, arg=f"{filter_mode}_{page}"),
        )

    nav_row: list[str] = []
    if page > 0:
        kb.button(text="⬅️ Назад", callback_data=ClientCB(action="list", arg=f"{filter_mode}_{page - 1}"))
        nav_row.append("prev")
    if start + page_size < len(clients):
        kb.button(text="Вперёд ➡️", callback_data=ClientCB(action="list", arg=f"{filter_mode}_{page + 1}"))
        nav_row.append("next")

    kb.button(text="🔍 Поиск", callback_data=ClientCB(action="search"))
    kb.button(text="➕ Новый клиент", callback_data=ClientCB(action="add"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))

    rows = [3] + [1] * len(chunk)
    if nav_row:
        rows.append(len(nav_row))
    rows.extend([2, 1])
    kb.adjust(*rows)
    return kb.as_markup()


def client_detail_kb(client_id: int, back_arg: str, is_pro_active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Заметка", callback_data=ClientCB(action="note", id=client_id, arg=back_arg))
    kb.button(text="🏷 Теги" + ("" if is_pro_active else " 🔒"), callback_data=ClientCB(action="tags", id=client_id, arg=back_arg))
    kb.button(text="📞 Контакт", callback_data=ClientCB(action="edit_p", id=client_id, arg=back_arg))
    kb.button(text="📜 История визитов", callback_data=ClientCB(action="hist", id=client_id, arg=back_arg))
    kb.button(text="➕ Записать клиента", callback_data=ClientCB(action="book", id=client_id))
    kb.button(text="◀️ К списку клиентов", callback_data=ClientCB(action="list", arg=back_arg))
    kb.adjust(2, 2, 1, 1)
    return kb.as_markup()


def analytics_kb(is_pro_active: bool, selected_days: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if is_pro_active:
        for d, lbl in ((7, "7 дней"), (30, "30 дней"), (90, "90 дней"), (0, "Всё время")):
            prefix = "• " if d == selected_days else ""
            kb.button(text=f"{prefix}{lbl}", callback_data=AnalyticsCB(action="view", days=d))
        kb.button(text="📥 Экспорт записей (CSV)", callback_data=AnalyticsCB(action="csv_bk"))
        kb.button(text="📥 Экспорт клиентов (CSV)", callback_data=AnalyticsCB(action="csv_cl"))
        kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
        kb.adjust(2, 2, 1, 1, 1)
    else:
        kb.button(text="💎 Открыть полную аналитику + CSV в Pro", callback_data=ProCB(action="menu"))
        kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
        kb.adjust(1)
    return kb.as_markup()


def broadcast_segment_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="👥 Всем клиентам в Telegram", callback_data=BroadcastCB(action="seg", seg="all"))
    kb.button(text="⭐ Только VIP-клиентам", callback_data=BroadcastCB(action="seg", seg="vip"))
    kb.button(text="😴 Спящим (>30 дней без визита)", callback_data=BroadcastCB(action="seg", seg="sleeping"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()


def broadcast_confirm_kb(seg: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Отправить рассылку", callback_data=BroadcastCB(action="send", seg=seg))
    kb.button(text="❌ Отмена", callback_data=BroadcastCB(action="cancel"))
    kb.adjust(1)
    return kb.as_markup()


def pro_menu_kb(
    *,
    is_pro_active: bool,
    trial_available: bool,
    stars_price: int,
    rub_price: int,
    has_provider_token: bool,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if trial_available and not is_pro_active:
        kb.button(text="🎁 Попробовать Pro 14 дней бесплатно", callback_data=ProCB(action="trial"))
    kb.button(text=f"⭐ Оплатить Pro за {stars_price} Stars", callback_data=ProCB(action="stars"))
    if has_provider_token:
        kb.button(text=f"💳 Оплатить картой ({rub_price} ₽)", callback_data=ProCB(action="rub"))
    kb.button(text="🎟 Ввести промокод", callback_data=ProCB(action="promo"))
    kb.button(text="◀️ В кабинет", callback_data=NavCB(action="master"))
    kb.adjust(1)
    return kb.as_markup()
