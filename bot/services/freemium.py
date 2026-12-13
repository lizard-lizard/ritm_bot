"""Freemium tier rules, limits, and Pro subscription management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from bot.config import Settings
from bot.db.models import Master
from bot.db.repository import CRMRepository, format_utc, parse_utc, utc_now
from bot.services.slots import month_bounds_utc


FREE_MAX_SERVICES = 5
FREE_MAX_CLIENTS = 30
FREE_MAX_MONTHLY_BOOKINGS = 25


@dataclass(frozen=True, slots=True)
class LimitCheckResult:
    """Result of evaluating a Freemium plan gate."""

    allowed: bool
    current: int
    limit: int | None
    reason: str = ""


def is_pro(master: Master, now_utc: datetime | None = None) -> bool:
    """Return True if the master currently has an active Pro subscription."""
    if master.plan != "pro" or not master.pro_until:
        return False
    now_dt = now_utc or utc_now()
    return parse_utc(master.pro_until) > now_dt


def pro_until_str(master: Master) -> str:
    """Format master's Pro expiration date for display in their local timezone."""
    if not master.pro_until:
        return "—"
    from bot.services.slots import utc_to_local

    local_dt = utc_to_local(master.pro_until, master.timezone)
    return local_dt.strftime("%d.%m.%Y %H:%M")


class PlanGuard:
    """Checks Freemium limits and handles Pro upgrades/trials/promos."""

    def __init__(self, repo: CRMRepository, settings: Settings) -> None:
        self.repo = repo
        self.settings = settings

    async def can_add_service(self, master: Master, now_utc: datetime | None = None) -> LimitCheckResult:
        current = await self.repo.count_active_services(master.id)
        if is_pro(master, now_utc):
            return LimitCheckResult(True, current, None)
        if current >= FREE_MAX_SERVICES:
            return LimitCheckResult(
                False,
                current,
                FREE_MAX_SERVICES,
                f"На тарифе Free доступно до {FREE_MAX_SERVICES} активных услуг. Перейдите на Pro для безлимита.",
            )
        return LimitCheckResult(True, current, FREE_MAX_SERVICES)

    async def can_add_client(self, master: Master, now_utc: datetime | None = None) -> LimitCheckResult:
        """Clients are unlimited on both Free and Pro tiers."""
        current = await self.repo.count_clients(master.id)
        return LimitCheckResult(True, current, None)

    async def can_create_booking(self, master: Master, now_utc: datetime | None = None) -> LimitCheckResult:
        """Bookings are unlimited on both Free and Pro tiers."""
        now_dt = now_utc or utc_now()
        m_start, m_end = month_bounds_utc(now_dt, master.timezone)
        current = await self.repo.count_month_bookings(master.id, m_start, m_end)
        return LimitCheckResult(True, current, None)

    def can_use_tags(self, master: Master, now_utc: datetime | None = None) -> bool:
        return is_pro(master, now_utc)

    def can_use_pro_analytics(self, master: Master, now_utc: datetime | None = None) -> bool:
        return is_pro(master, now_utc)

    def can_export_csv(self, master: Master, now_utc: datetime | None = None) -> bool:
        return is_pro(master, now_utc)

    def can_broadcast(self, master: Master, now_utc: datetime | None = None) -> bool:
        return is_pro(master, now_utc)

    def can_use_2h_reminder(self, master: Master, now_utc: datetime | None = None) -> bool:
        return is_pro(master, now_utc)

    def can_use_morning_digest(self, master: Master, now_utc: datetime | None = None) -> bool:
        return is_pro(master, now_utc)

    def show_branding(self, master: Master, now_utc: datetime | None = None) -> bool:
        return not is_pro(master, now_utc)

    async def get_usage_summary(self, master: Master, now_utc: datetime | None = None) -> dict[str, tuple[int, int | None]]:
        """Return current usage vs limit for services, clients, and monthly bookings."""
        now_dt = now_utc or utc_now()
        pro = is_pro(master, now_dt)
        svc_count = await self.repo.count_active_services(master.id)
        cli_count = await self.repo.count_clients(master.id)
        m_start, m_end = month_bounds_utc(now_dt, master.timezone)
        bk_count = await self.repo.count_month_bookings(master.id, m_start, m_end)
        return {
            "services": (svc_count, None if pro else FREE_MAX_SERVICES),
            "clients": (cli_count, None),
            "bookings": (bk_count, None),
        }

    async def grant_pro(
        self,
        master_id: int,
        days: int,
        *,
        provider: str,
        amount: int = 0,
        currency: str = "XTR",
        payload: str = "",
        telegram_charge_id: str = "",
        mark_trial_used: bool | None = None,
        now_utc: datetime | None = None,
    ) -> Master:
        """Extend or activate Pro subscription by `days` and log a payment event."""
        master = await self.repo.get_master_by_id(master_id)
        if master is None:
            raise ValueError(f"Master {master_id} not found")

        now_dt = now_utc or utc_now()
        base = now_dt
        if is_pro(master, now_dt) and master.pro_until:
            existing_until = parse_utc(master.pro_until)
            if existing_until > base:
                base = existing_until

        new_until = base + timedelta(days=days)
        updated = await self.repo.update_master_plan(
            master_id,
            plan="pro",
            pro_until=format_utc(new_until),
            trial_used=mark_trial_used,
        )
        await self.repo.record_payment_event(
            master_id=master_id,
            provider=provider,
            amount=amount,
            currency=currency,
            days_granted=days,
            payload=payload,
            telegram_charge_id=telegram_charge_id,
        )
        assert updated is not None
        return updated

    async def activate_trial(self, master: Master, now_utc: datetime | None = None) -> tuple[bool, str, Master]:
        """Activate one-time Pro trial for a master."""
        if master.trial_used:
            return False, "Пробный период уже был использован ранее.", master
        days = self.settings.trial_days
        updated = await self.grant_pro(
            master.id,
            days,
            provider="trial",
            amount=0,
            currency="FREE",
            payload=f"trial_{days}d",
            mark_trial_used=True,
            now_utc=now_utc,
        )
        return True, f"Активирован бесплатный Pro-доступ на {days} дней!", updated

    async def redeem_promo_code(
        self,
        master: Master,
        raw_code: str,
        now_utc: datetime | None = None,
    ) -> tuple[bool, str, Master]:
        """Validate and apply a configured promo code."""
        code = raw_code.strip().upper()
        days = self.settings.promo_codes.get(code)
        if not days:
            return False, "Промокод не найден или недействителен.", master

        from bot.db.repository import PromoAlreadyRedeemedError

        try:
            await self.repo.redeem_promo(master.id, code, days)
        except PromoAlreadyRedeemedError:
            return False, "Вы уже активировали этот промокод ранее.", master

        updated = await self.grant_pro(
            master.id,
            days,
            provider="promo",
            amount=0,
            currency="PROMO",
            payload=code,
            now_utc=now_utc,
        )
        return True, f"Промокод <code>{code}</code> применён! Добавлено {days} дн. Pro.", updated
