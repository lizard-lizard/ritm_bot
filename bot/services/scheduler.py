"""Background scheduler for 24h/2h client reminders and Pro morning digests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from aiogram import Bot

from bot.db.repository import CRMRepository, parse_utc, utc_now
from bot.services.calendar_sync import sync_master_external_calendar
from bot.services.freemium import PlanGuard
from bot.services.notifications import esc, format_local_dt, safe_send_message
from bot.services.slots import day_bounds_utc, get_zone, utc_to_local

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SchedulerStats:
    """Summary of one scheduler pass (useful for logging and tests)."""

    sent_24h: int = 0
    sent_2h: int = 0
    sent_digests: int = 0
    synced_calendars: int = 0


class ReminderScheduler:
    """Polls due reminders and morning digests."""

    def __init__(
        self,
        *,
        bot: Bot,
        repo: CRMRepository,
        plan_guard: PlanGuard,
        poll_seconds: int = 60,
    ) -> None:
        self.bot = bot
        self.repo = repo
        self.plan_guard = plan_guard
        self.poll_seconds = poll_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    async def run_once(self, now_utc: datetime | None = None) -> SchedulerStats:
        """Execute one reminder + digest pass. Deterministic and directly testable."""
        now_dt = now_utc or utc_now()
        stats = SchedulerStats()

        # 1. 24h reminders (available on Free & Pro)
        due_24h = await self.repo.get_due_reminders_24h(now_dt)
        for detail in due_24h:
            a = detail.appointment
            if not detail.client_tg_user_id:
                continue
            dt_str = format_local_dt(a.start_utc, detail.master_timezone)
            text = (
                f"⏰ <b>Напоминание о записи (завтра)</b>\n\n"
                f"👩‍💼 {esc(detail.master_name)} ({esc(detail.master_business_title)})\n"
                f"💼 {esc(a.service_name)} — {a.price} ₽\n"
                f"🕒 {dt_str}\n\n"
                f"Если планы изменились, нажмите «Мои записи» в меню бота."
            )
            await safe_send_message(self.bot, detail.client_tg_user_id, text)
            await self.repo.mark_reminded(a.id, kind="24h")
            stats.sent_24h += 1

        # 2. 2h reminders (Pro only)
        due_2h = await self.repo.get_due_reminders_2h(now_dt)
        for detail in due_2h:
            a = detail.appointment
            if not detail.client_tg_user_id:
                continue
            master = await self.repo.get_master_by_id(a.master_id)
            if master is None or not self.plan_guard.can_use_2h_reminder(master, now_dt):
                continue
            local_dt = utc_to_local(a.start_utc, detail.master_timezone)
            text = (
                f"🔔 <b>Скоро визит! Осталось ~2 часа</b>\n\n"
                f"👩‍💼 {esc(detail.master_name)} ждёт вас в <b>{local_dt.strftime('%H:%M')}</b>\n"
                f"💼 {esc(a.service_name)}"
            )
            await safe_send_message(self.bot, detail.client_tg_user_id, text)
            await self.repo.mark_reminded(a.id, kind="2h")
            stats.sent_2h += 1

        # 3. Morning digest for Pro masters
        masters = await self.repo.get_all_masters()
        for master in masters:
            if not self.plan_guard.can_use_morning_digest(master, now_dt):
                continue
            local_now = now_dt.astimezone(get_zone(master.timezone))
            local_today_str = local_now.date().isoformat()
            if local_now.hour != master.morning_digest_hour:
                continue
            if master.last_digest_date == local_today_str:
                continue

            day_start, day_end = day_bounds_utc(local_now.date(), master.timezone)
            todays = await self.repo.list_master_appointments(
                master.id,
                start_from_utc=day_start,
                start_to_utc=day_end,
                statuses=("pending", "confirmed"),
            )
            if todays:
                rows_text = "\n".join(
                    f"• <b>{utc_to_local(d.appointment.start_utc, master.timezone).strftime('%H:%M')}</b> — "
                    f"{esc(d.client_name)} ({esc(d.appointment.service_name)}, {d.appointment.price} ₽)"
                    for d in todays
                )
                expected_sum = sum(d.appointment.price for d in todays)
                text = (
                    f"☀️ <b>Доброе утро, {esc(master.display_name)}!</b>\n"
                    f"Расписание на сегодня ({local_now.strftime('%d.%m')}):\n\n"
                    f"{rows_text}\n\n"
                    f"📊 Всего записей: <b>{len(todays)}</b> на сумму <b>{expected_sum} ₽</b>"
                )
            else:
                text = (
                    f"☀️ <b>Доброе утро, {esc(master.display_name)}!</b>\n"
                    f"На сегодня ({local_now.strftime('%d.%m')}) записей пока нет.\n"
                    f"Поделитесь своей ссылкой на запись в сторис или чате клиентов!"
                )
            await safe_send_message(self.bot, master.tg_user_id, text)
            await self.repo.mark_digest_sent(master.id, local_today_str)
            stats.sent_digests += 1

        # 4. Periodic external Apple/Google .ics busy-slot sync (every 15 min)
        ics_masters = await self.repo.list_masters_with_external_ics()
        for master in ics_masters:
            due = True
            if master.external_ics_synced_at:
                try:
                    last_dt = parse_utc(master.external_ics_synced_at)
                    due = (now_dt - last_dt) >= timedelta(minutes=15)
                except Exception:
                    due = True
            if not due:
                continue
            try:
                ok, _, _ = await sync_master_external_calendar(self.repo, master, now_utc=now_dt)
                if ok:
                    stats.synced_calendars += 1
            except Exception:
                logger.exception("Failed external ICS sync for master_id=%s", master.id)

        return stats

    def start(self) -> None:
        """Start background polling task."""
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="reminder_scheduler")

    async def stop(self) -> None:
        """Stop background polling task cleanly."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error in ReminderScheduler loop")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                continue
