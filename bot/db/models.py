"""Dataclasses and niche presets for the CRM domain."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Master:
    """Tenant representing a solo entrepreneur (nail master, tutor, etc.)."""

    id: int
    tg_user_id: int
    slug: str
    display_name: str
    business_title: str
    niche: str
    bio: str
    timezone: str
    slot_step_min: int
    buffer_min: int
    auto_confirm: bool
    cancel_limit_hours: int
    plan: str
    pro_until: str | None
    trial_used: bool
    morning_digest_hour: int
    last_digest_date: str | None
    created_at: str
    is_accepting_bookings: bool = True
    is_archived: bool = False
    archived_at: str | None = None
    is_banned: bool = False
    ban_reason: str = ""
    banned_at: str | None = None
    calendar_token: str = ""
    external_ics_url: str = ""
    external_ics_synced_at: str | None = None
    external_ics_error: str = ""
    acquisition_source: str = ""


@dataclass(slots=True)
class ExternalCalendarEvent:
    """Cached busy event imported from a master's external Apple/Google .ics calendar."""

    id: int
    master_id: int
    uid: str
    summary: str
    start_utc: str
    end_utc: str
    is_all_day: bool = False


@dataclass(slots=True)
class Service:
    """Service offered by a master."""

    id: int
    master_id: int
    name: str
    duration_min: int
    price: int
    description: str
    is_active: bool
    sort_order: int


@dataclass(slots=True)
class WorkingHours:
    """Weekly recurring schedule for one weekday (0=Monday .. 6=Sunday)."""

    id: int
    master_id: int
    weekday: int
    is_working: bool
    start_time: str
    end_time: str
    break_start: str | None
    break_end: str | None


@dataclass(slots=True)
class BlockedSlot:
    """Specific date or time range blocked off by the master."""

    id: int
    master_id: int
    block_date: str  # YYYY-MM-DD in master's local timezone
    start_time: str | None  # HH:MM or None for whole day
    end_time: str | None  # HH:MM or None for whole day
    reason: str


@dataclass(slots=True)
class Client:
    """Client belonging to a specific master (tenant-isolated)."""

    id: int
    master_id: int
    tg_user_id: int | None
    tg_username: str | None
    name: str
    phone: str
    notes: str
    tags: str
    created_at: str


@dataclass(slots=True)
class ClientWithStats:
    """Client enriched with aggregated appointment stats."""

    client: Client
    visits_count: int
    upcoming_count: int
    no_shows_count: int
    ltv: int
    last_visit_utc: str | None


@dataclass(slots=True)
class Appointment:
    """Booked appointment between a client and a master."""

    id: int
    master_id: int
    client_id: int
    service_id: int
    service_name: str
    price: int
    duration_min: int
    start_utc: str
    end_utc: str
    status: str  # pending, confirmed, completed, cancelled_client, cancelled_master, no_show
    payment_method: str | None  # cash, card, transfer, free
    paid_amount: int | None
    client_comment: str
    master_note: str
    reminded_24h: bool
    reminded_2h: bool
    created_at: str


@dataclass(slots=True)
class AppointmentDetail:
    """Appointment joined with client and master fields for views and reminders."""

    appointment: Appointment
    client_name: str
    client_tg_user_id: int | None
    client_tg_username: str | None
    client_phone: str
    master_name: str
    master_business_title: str
    master_tg_user_id: int
    master_timezone: str
    master_slug: str
    master_plan: str
    master_pro_until: str | None


@dataclass(slots=True)
class PaymentEvent:
    """Audit log entry for Pro subscription payments or grants."""

    id: int
    master_id: int
    provider: str
    amount: int
    currency: str
    days_granted: int
    payload: str
    telegram_charge_id: str
    created_at: str


@dataclass(slots=True)
class Review:
    """Verified client review tied to a completed appointment."""

    id: int
    master_id: int
    client_id: int
    appointment_id: int
    client_name: str
    service_name: str
    rating: int
    comment: str
    created_at: str


@dataclass(frozen=True, slots=True)
class StarterServiceSpec:
    """Starter service template for onboarding."""

    name: str
    duration_min: int
    price: int
    description: str = ""


@dataclass(frozen=True, slots=True)
class NichePreset:
    """Niche onboarding template."""

    key: str
    label: str
    default_title: str
    default_bio: str
    starter_services: tuple[StarterServiceSpec, ...] = field(default_factory=tuple)


NICHE_PRESETS: dict[str, NichePreset] = {
    "beauty": NichePreset(
        key="beauty",
        label="💅 Ногти / Красота на дому",
        default_title="Мастер маникюра",
        default_bio="Уютный приём на дому. Стерильные инструменты, качественные материалы.",
        starter_services=(
            StarterServiceSpec("Маникюр + гель-лак", 120, 2000, "Снятие, комбинированный маникюр, выравнивание и покрытие."),
            StarterServiceSpec("Комби-маникюр без покрытия", 60, 1000, "Аккуратная обработка кутикулы и формы."),
            StarterServiceSpec("Наращивание ногтей", 150, 3000, "Моделирование длины и формы + однотонное покрытие."),
        ),
    ),
    "tutor": NichePreset(
        key="tutor",
        label="📚 Репетитор / Преподаватель",
        default_title="Частный репетитор",
        default_bio="Индивидуальные занятия онлайн и очно. Понятная программа под вашу цель.",
        starter_services=(
            StarterServiceSpec("Пробное занятие", 45, 800, "Определение уровня и составление плана обучения."),
            StarterServiceSpec("Индивидуальный урок", 60, 1500, "Персональное занятие с разбором домашнего задания."),
            StarterServiceSpec("Интенсив / подготовка к экзамену", 90, 2200, "Углублённая проработка сложных тем и тестов."),
        ),
    ),
    "other": NichePreset(
        key="other",
        label="🛠 Другой частный специалист",
        default_title="Частный специалист",
        default_bio="Индивидуальная запись на удобное время.",
        starter_services=(
            StarterServiceSpec("Первичная консультация", 60, 1500, "Знакомство, разбор задачи и рекомендации."),
            StarterServiceSpec("Основная услуга", 90, 2500, "Полная сессия по вашему запросу."),
        ),
    ),
}

WEEKDAY_NAMES_SHORT: tuple[str, ...] = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
WEEKDAY_NAMES_FULL: tuple[str, ...] = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
)

STATUS_LABELS: dict[str, str] = {
    "pending": "⏳ Ожидает подтверждения",
    "confirmed": "✅ Подтверждена",
    "completed": "💰 Завершена",
    "cancelled_client": "❌ Отменена клиентом",
    "cancelled_master": "🚫 Отменена мастером",
    "no_show": "👻 Неявка",
}

PAYMENT_METHOD_LABELS: dict[str, str] = {
    "cash": "💵 Наличные",
    "card": "💳 Карта",
    "transfer": "📲 Перевод",
    "free": "🎁 Бесплатно",
}
