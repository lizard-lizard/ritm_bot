"""Parameterized async SQLite repository for all CRM entities."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import secrets
import aiosqlite

from bot.db.models import (
    NICHE_PRESETS,
    Appointment,
    AppointmentDetail,
    BlockedSlot,
    Client,
    ClientWithStats,
    ExternalCalendarEvent,
    Master,
    PaymentEvent,
    Review,
    Service,
    WorkingHours,
)
from bot.services.moderation import check_slug_moderation


class SlotConflictError(Exception):
    """Raised when an appointment overlaps an existing active booking."""


class PromoAlreadyRedeemedError(Exception):
    """Raised when a master attempts to redeem the same promo code twice."""


class ReviewAlreadyExistsError(Exception):
    """Raised when a review for this appointment already exists."""


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def format_utc(dt: datetime) -> str:
    """Format a datetime as canonical UTC ISO string 'YYYY-MM-DDTHH:MM:SSZ'."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str) -> datetime:
    """Parse canonical UTC ISO string into an aware UTC datetime."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


_TRANSLIT_MAP: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify(text: str) -> str:
    """Build a URL-safe lowercase slug from Russian/Latin text."""
    lowered = text.lower().strip()
    translit = "".join(_TRANSLIT_MAP.get(ch, ch) for ch in lowered)
    cleaned = re.sub(r"[^a-z0-9]+", "_", translit).strip("_")
    return cleaned[:24] or "master"


def _row_to_master(row: aiosqlite.Row) -> Master:
    keys = row.keys()
    return Master(
        id=row["id"],
        tg_user_id=row["tg_user_id"],
        slug=row["slug"],
        display_name=row["display_name"],
        business_title=row["business_title"],
        niche=row["niche"],
        bio=row["bio"],
        timezone=row["timezone"],
        slot_step_min=row["slot_step_min"],
        buffer_min=row["buffer_min"],
        auto_confirm=bool(row["auto_confirm"]),
        cancel_limit_hours=row["cancel_limit_hours"],
        plan=row["plan"],
        pro_until=row["pro_until"],
        trial_used=bool(row["trial_used"]),
        morning_digest_hour=row["morning_digest_hour"],
        last_digest_date=row["last_digest_date"],
        created_at=row["created_at"],
        is_accepting_bookings=bool(row["is_accepting_bookings"]) if "is_accepting_bookings" in keys else True,
        is_archived=bool(row["is_archived"]) if "is_archived" in keys else False,
        archived_at=row["archived_at"] if "archived_at" in keys else None,
        is_banned=bool(row["is_banned"]) if "is_banned" in keys else False,
        ban_reason=str(row["ban_reason"] or "") if "ban_reason" in keys else "",
        banned_at=row["banned_at"] if "banned_at" in keys else None,
        calendar_token=str(row["calendar_token"] or "") if "calendar_token" in keys else "",
        external_ics_url=str(row["external_ics_url"] or "") if "external_ics_url" in keys else "",
        external_ics_synced_at=row["external_ics_synced_at"] if "external_ics_synced_at" in keys else None,
        external_ics_error=str(row["external_ics_error"] or "") if "external_ics_error" in keys else "",
        acquisition_source=str(row["acquisition_source"] or "") if "acquisition_source" in keys else "",
    )


def _row_to_service(row: aiosqlite.Row) -> Service:
    return Service(
        id=row["id"],
        master_id=row["master_id"],
        name=row["name"],
        duration_min=row["duration_min"],
        price=row["price"],
        description=row["description"],
        is_active=bool(row["is_active"]),
        sort_order=row["sort_order"],
    )


def _row_to_working_hours(row: aiosqlite.Row) -> WorkingHours:
    return WorkingHours(
        id=row["id"],
        master_id=row["master_id"],
        weekday=row["weekday"],
        is_working=bool(row["is_working"]),
        start_time=row["start_time"],
        end_time=row["end_time"],
        break_start=row["break_start"],
        break_end=row["break_end"],
    )


def _row_to_blocked_slot(row: aiosqlite.Row) -> BlockedSlot:
    return BlockedSlot(
        id=row["id"],
        master_id=row["master_id"],
        block_date=row["block_date"],
        start_time=row["start_time"],
        end_time=row["end_time"],
        reason=row["reason"],
    )


def _row_to_client(row: aiosqlite.Row) -> Client:
    return Client(
        id=row["id"],
        master_id=row["master_id"],
        tg_user_id=row["tg_user_id"],
        tg_username=row["tg_username"],
        name=row["name"],
        phone=row["phone"],
        notes=row["notes"],
        tags=row["tags"],
        created_at=row["created_at"],
    )


def _row_to_appointment(row: aiosqlite.Row) -> Appointment:
    return Appointment(
        id=row["id"],
        master_id=row["master_id"],
        client_id=row["client_id"],
        service_id=row["service_id"],
        service_name=row["service_name"],
        price=row["price"],
        duration_min=row["duration_min"],
        start_utc=row["start_utc"],
        end_utc=row["end_utc"],
        status=row["status"],
        payment_method=row["payment_method"],
        paid_amount=row["paid_amount"],
        client_comment=row["client_comment"],
        master_note=row["master_note"],
        reminded_24h=bool(row["reminded_24h"]),
        reminded_2h=bool(row["reminded_2h"]),
        created_at=row["created_at"],
    )


def _row_to_appointment_detail(row: aiosqlite.Row) -> AppointmentDetail:
    return AppointmentDetail(
        appointment=_row_to_appointment(row),
        client_name=row["client_name"],
        client_tg_user_id=row["client_tg_user_id"],
        client_tg_username=row["client_tg_username"],
        client_phone=row["client_phone"],
        master_name=row["master_name"],
        master_business_title=row["master_business_title"],
        master_tg_user_id=row["master_tg_user_id"],
        master_timezone=row["master_timezone"],
        master_slug=row["master_slug"],
        master_plan=row["master_plan"],
        master_pro_until=row["master_pro_until"],
    )


class CRMRepository:
    """Async data access layer for Solo-CRM."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self.conn = conn

    # ------------------------------------------------------------------
    # Masters
    # ------------------------------------------------------------------

    async def _generate_unique_slug(self, base: str) -> str:
        prefix = slugify(base)
        candidate = prefix
        for _ in range(10):
            cur = await self.conn.execute("SELECT 1 FROM masters WHERE slug = ?", (candidate,))
            if await cur.fetchone() is None:
                return candidate
            candidate = f"{prefix}_{secrets.token_hex(2)}"
        return f"{prefix}_{secrets.token_hex(4)}"

    async def create_master(
        self,
        *,
        tg_user_id: int,
        display_name: str,
        business_title: str,
        niche: str = "other",
        bio: str = "",
        timezone_name: str = "Europe/Moscow",
        add_starter_services: bool = True,
        acquisition_source: str = "",
    ) -> Master:
        """Create a new master (or reactivate an archived one) with default schedule and starter services."""
        existing = await self.get_master_by_tg_id(tg_user_id, include_archived=True)
        preset = NICHE_PRESETS.get(niche, NICHE_PRESETS["other"])
        resolved_title = business_title.strip() or preset.default_title
        resolved_bio = bio.strip() if bio.strip() else preset.default_bio

        if existing is not None:
            if not existing.is_archived or existing.is_banned:
                return existing
            await self.conn.execute(
                """
                UPDATE masters
                SET display_name = ?, business_title = ?, niche = ?, bio = ?, timezone = ?,
                    is_archived = 0, archived_at = NULL, is_accepting_bookings = 1
                WHERE id = ?
                """,
                (display_name.strip(), resolved_title, niche, resolved_bio, timezone_name, existing.id),
            )
            if add_starter_services:
                await self._replace_with_starter_services(existing.id, niche)
            await self.conn.commit()
            master = await self.get_master_by_id(existing.id)
            assert master is not None
            return master

        slug = await self._generate_unique_slug(display_name or resolved_title)
        now_iso = format_utc(utc_now())
        cal_token = secrets.token_urlsafe(24)
        clean_src = re.sub(r"[^a-z0-9_-]+", "", (acquisition_source or "").strip().lower())[:32]

        cur = await self.conn.execute(
            """
            INSERT INTO masters (
                tg_user_id, slug, display_name, business_title, niche, bio,
                timezone, slot_step_min, buffer_min, auto_confirm, cancel_limit_hours,
                plan, pro_until, trial_used, morning_digest_hour, last_digest_date,
                is_accepting_bookings, is_archived, archived_at,
                calendar_token, acquisition_source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 30, 15, 1, 3, 'free', NULL, 0, 8, NULL, 1, 0, NULL, ?, ?, ?)
            """,
            (
                tg_user_id,
                slug,
                display_name.strip(),
                resolved_title,
                niche,
                resolved_bio,
                timezone_name,
                cal_token,
                clean_src,
                now_iso,
            ),
        )
        master_id = cur.lastrowid

        # Default schedule: Mon-Fri 10:00-20:00, Sat 11:00-18:00, Sun off
        for weekday in range(7):
            if weekday < 5:
                is_working, start_t, end_t = 1, "10:00", "20:00"
            elif weekday == 5:
                is_working, start_t, end_t = 1, "11:00", "18:00"
            else:
                is_working, start_t, end_t = 0, "10:00", "18:00"
            await self.conn.execute(
                """
                INSERT INTO working_hours (master_id, weekday, is_working, start_time, end_time)
                VALUES (?, ?, ?, ?, ?)
                """,
                (master_id, weekday, is_working, start_t, end_t),
            )

        if add_starter_services:
            for idx, spec in enumerate(preset.starter_services):
                await self.conn.execute(
                    """
                    INSERT INTO services (master_id, name, duration_min, price, description, is_active, sort_order)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (master_id, spec.name, spec.duration_min, spec.price, spec.description, idx),
                )

        await self.conn.commit()
        master = await self.get_master_by_id(master_id)
        assert master is not None
        return master

    async def get_master_by_tg_id(self, tg_user_id: int, *, include_archived: bool = False) -> Master | None:
        sql = "SELECT * FROM masters WHERE tg_user_id = ?"
        if not include_archived:
            sql += " AND is_archived = 0"
        cur = await self.conn.execute(sql, (tg_user_id,))
        row = await cur.fetchone()
        return _row_to_master(row) if row else None

    async def get_master_by_id(self, master_id: int) -> Master | None:
        cur = await self.conn.execute("SELECT * FROM masters WHERE id = ?", (master_id,))
        row = await cur.fetchone()
        return _row_to_master(row) if row else None

    async def get_master_by_slug(self, slug: str) -> Master | None:
        cur = await self.conn.execute("SELECT * FROM masters WHERE slug = ?", (slug,))
        row = await cur.fetchone()
        return _row_to_master(row) if row else None

    async def get_master_by_calendar_token(self, token: str) -> Master | None:
        cleaned = (token or "").strip()
        if not cleaned or len(cleaned) < 12:
            return None
        cur = await self.conn.execute(
            "SELECT * FROM masters WHERE calendar_token = ? AND is_archived = 0 AND is_banned = 0",
            (cleaned,),
        )
        row = await cur.fetchone()
        return _row_to_master(row) if row else None

    async def rotate_master_calendar_token(self, master_id: int) -> Master | None:
        new_token = secrets.token_urlsafe(24)
        await self.conn.execute(
            "UPDATE masters SET calendar_token = ? WHERE id = ?",
            (new_token, master_id),
        )
        await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def update_master_external_ics(
        self,
        master_id: int,
        *,
        url: str | None = None,
        synced_at: str | None = None,
        error: str | None = None,
        clear_synced: bool = False,
    ) -> Master | None:
        updates: list[str] = []
        params: list[object] = []
        if url is not None:
            updates.append("external_ics_url = ?")
            params.append(url)
        if clear_synced:
            updates.append("external_ics_synced_at = NULL")
        elif synced_at is not None:
            updates.append("external_ics_synced_at = ?")
            params.append(synced_at)
        if error is not None:
            updates.append("external_ics_error = ?")
            params.append(error[:300])
        if not updates:
            return await self.get_master_by_id(master_id)
        params.append(master_id)
        await self.conn.execute(f"UPDATE masters SET {', '.join(updates)} WHERE id = ?", params)
        await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def replace_external_calendar_events(
        self,
        master_id: int,
        events: list[tuple[str, str, str, str, bool]],
        *,
        synced_at_iso: str,
    ) -> int:
        await self.conn.execute("DELETE FROM external_calendar_events WHERE master_id = ?", (master_id,))
        if events:
            await self.conn.executemany(
                """
                INSERT INTO external_calendar_events (master_id, uid, summary, start_utc, end_utc, is_all_day)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (master_id, uid[:180], summary[:180], start_utc, end_utc, 1 if is_all_day else 0)
                    for uid, summary, start_utc, end_utc, is_all_day in events
                ],
            )
        await self.conn.execute(
            "UPDATE masters SET external_ics_synced_at = ?, external_ics_error = '' WHERE id = ?",
            (synced_at_iso, master_id),
        )
        await self.conn.commit()
        return len(events)

    async def clear_external_calendar_events(self, master_id: int) -> None:
        await self.conn.execute("DELETE FROM external_calendar_events WHERE master_id = ?", (master_id,))
        await self.conn.commit()

    async def list_external_calendar_events(
        self,
        master_id: int,
        *,
        start_from_utc: datetime | None = None,
        start_to_utc: datetime | None = None,
    ) -> list[ExternalCalendarEvent]:
        clauses = ["master_id = ?"]
        params: list[object] = [master_id]
        if start_from_utc is not None:
            clauses.append("end_utc > ?")
            params.append(format_utc(start_from_utc))
        if start_to_utc is not None:
            clauses.append("start_utc < ?")
            params.append(format_utc(start_to_utc))
        cur = await self.conn.execute(
            f"""
            SELECT * FROM external_calendar_events
            WHERE {' AND '.join(clauses)}
            ORDER BY start_utc ASC
            """,
            params,
        )
        rows = await cur.fetchall()
        return [
            ExternalCalendarEvent(
                id=int(r["id"]),
                master_id=int(r["master_id"]),
                uid=str(r["uid"] or ""),
                summary=str(r["summary"] or ""),
                start_utc=str(r["start_utc"]),
                end_utc=str(r["end_utc"]),
                is_all_day=bool(r["is_all_day"]),
            )
            for r in rows
        ]

    async def count_external_calendar_events(self, master_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM external_calendar_events WHERE master_id = ?",
            (master_id,),
        )
        row = await cur.fetchone()
        return int(row["cnt"] or 0) if row else 0

    async def list_masters_with_external_ics(self) -> list[Master]:
        cur = await self.conn.execute(
            """
            SELECT * FROM masters
            WHERE external_ics_url != '' AND is_archived = 0 AND is_banned = 0
            ORDER BY id ASC
            """
        )
        rows = await cur.fetchall()
        return [_row_to_master(r) for r in rows]

    async def update_master_profile(
        self,
        master_id: int,
        *,
        display_name: str | None = None,
        business_title: str | None = None,
        bio: str | None = None,
        timezone_name: str | None = None,
    ) -> Master | None:
        fields: list[str] = []
        params: list[object] = []
        if display_name is not None:
            fields.append("display_name = ?")
            params.append(display_name.strip())
        if business_title is not None:
            fields.append("business_title = ?")
            params.append(business_title.strip())
        if bio is not None:
            fields.append("bio = ?")
            params.append(bio.strip())
        if timezone_name is not None:
            fields.append("timezone = ?")
            params.append(timezone_name)
        if fields:
            params.append(master_id)
            await self.conn.execute(f"UPDATE masters SET {', '.join(fields)} WHERE id = ?", params)
            await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def update_master_slug(self, master_id: int, raw_slug: str) -> tuple[bool, str, Master | None]:
        """Validate, moderate, and update master's unique booking slug."""
        candidate = raw_slug.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,31}", candidate):
            return (
                False,
                "Короткий адрес должен быть длиной 3–32 символа: латиница, цифры, _ или - (начинается с буквы или цифры)",
                None,
            )
        if "__s_" in candidate:
            return False, "Адрес не может содержать служебную комбинацию __s_", None

        mod = check_slug_moderation(candidate)
        if not mod.allowed:
            return False, mod.reason, None

        cur = await self.conn.execute(
            "SELECT id FROM masters WHERE slug = ? AND id != ?",
            (candidate, master_id),
        )
        if await cur.fetchone() is not None:
            return False, "Этот короткий адрес уже занят — выберите другой", None

        await self.conn.execute("UPDATE masters SET slug = ? WHERE id = ?", (candidate, master_id))
        await self.conn.commit()
        return True, "", await self.get_master_by_id(master_id)

    async def update_master_settings(
        self,
        master_id: int,
        *,
        slot_step_min: int | None = None,
        buffer_min: int | None = None,
        auto_confirm: bool | None = None,
        cancel_limit_hours: int | None = None,
        morning_digest_hour: int | None = None,
    ) -> Master | None:
        fields: list[str] = []
        params: list[object] = []
        if slot_step_min is not None:
            fields.append("slot_step_min = ?")
            params.append(slot_step_min)
        if buffer_min is not None:
            fields.append("buffer_min = ?")
            params.append(buffer_min)
        if auto_confirm is not None:
            fields.append("auto_confirm = ?")
            params.append(1 if auto_confirm else 0)
        if cancel_limit_hours is not None:
            fields.append("cancel_limit_hours = ?")
            params.append(cancel_limit_hours)
        if morning_digest_hour is not None:
            fields.append("morning_digest_hour = ?")
            params.append(morning_digest_hour)
        if fields:
            params.append(master_id)
            await self.conn.execute(f"UPDATE masters SET {', '.join(fields)} WHERE id = ?", params)
            await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def update_master_plan(
        self,
        master_id: int,
        *,
        plan: str,
        pro_until: str | None,
        trial_used: bool | None = None,
    ) -> Master | None:
        if trial_used is None:
            await self.conn.execute(
                "UPDATE masters SET plan = ?, pro_until = ? WHERE id = ?",
                (plan, pro_until, master_id),
            )
        else:
            await self.conn.execute(
                "UPDATE masters SET plan = ?, pro_until = ?, trial_used = ? WHERE id = ?",
                (plan, pro_until, 1 if trial_used else 0, master_id),
            )
        await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def _replace_with_starter_services(self, master_id: int, niche: str) -> None:
        """Soft-archive active services so historical appointment FKs stay intact, then add starter set."""
        preset = NICHE_PRESETS.get(niche, NICHE_PRESETS["other"])
        await self.conn.execute(
            "UPDATE services SET is_active = 0 WHERE master_id = ? AND is_active = 1",
            (master_id,),
        )
        cur = await self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) FROM services WHERE master_id = ?",
            (master_id,),
        )
        next_order = int((await cur.fetchone())[0]) + 1
        for idx, spec in enumerate(preset.starter_services):
            await self.conn.execute(
                """
                INSERT INTO services (master_id, name, duration_min, price, description, is_active, sort_order)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (master_id, spec.name, spec.duration_min, spec.price, spec.description, next_order + idx),
            )

    async def set_master_accepting_bookings(self, master_id: int, accepting: bool) -> Master | None:
        await self.conn.execute(
            "UPDATE masters SET is_accepting_bookings = ? WHERE id = ?",
            (1 if accepting else 0, master_id),
        )
        await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def count_master_upcoming_appointments(self, master_id: int, now_utc: datetime | None = None) -> int:
        now_iso = format_utc(now_utc or utc_now())
        cur = await self.conn.execute(
            """
            SELECT COUNT(*) FROM appointments
            WHERE master_id = ? AND status IN ('pending', 'confirmed') AND start_utc >= ?
            """,
            (master_id, now_iso),
        )
        row = await cur.fetchone()
        return int(row[0])

    async def change_master_niche(
        self,
        master_id: int,
        *,
        niche: str,
        business_title: str | None = None,
        bio: str | None = None,
        replace_services: bool = False,
    ) -> Master | None:
        if niche not in NICHE_PRESETS:
            niche = "other"
        fields = ["niche = ?"]
        params: list[object] = [niche]
        if business_title is not None:
            fields.append("business_title = ?")
            params.append(business_title.strip())
        if bio is not None:
            fields.append("bio = ?")
            params.append(bio.strip())
        params.append(master_id)
        await self.conn.execute(f"UPDATE masters SET {', '.join(fields)} WHERE id = ?", params)
        if replace_services:
            await self._replace_with_starter_services(master_id, niche)
        await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def archive_master(
        self,
        master_id: int,
        *,
        cancel_upcoming: bool = False,
        now_utc: datetime | None = None,
    ) -> tuple[Master | None, list[AppointmentDetail]]:
        """Close specialist cabinet safely, optionally cancelling upcoming appointments."""
        now_dt = now_utc or utc_now()
        now_iso = format_utc(now_dt)
        cancelled: list[AppointmentDetail] = []
        if cancel_upcoming:
            cur = await self.conn.execute(
                """
                SELECT
                    a.*,
                    c.name AS client_name,
                    c.tg_user_id AS client_tg_user_id,
                    c.tg_username AS client_tg_username,
                    c.phone AS client_phone,
                    m.display_name AS master_name,
                    m.business_title AS master_business_title,
                    m.tg_user_id AS master_tg_user_id,
                    m.timezone AS master_timezone,
                    m.slug AS master_slug,
                    m.plan AS master_plan,
                    m.pro_until AS master_pro_until
                FROM appointments a
                INNER JOIN clients c ON c.id = a.client_id
                INNER JOIN masters m ON m.id = a.master_id
                WHERE a.master_id = ?
                  AND a.status IN ('pending', 'confirmed')
                  AND a.start_utc >= ?
                ORDER BY a.start_utc ASC
                """,
                (master_id, now_iso),
            )
            rows = await cur.fetchall()
            cancelled = [_row_to_appointment_detail(r) for r in rows]
            if cancelled:
                await self.conn.execute(
                    """
                    UPDATE appointments
                    SET status = 'cancelled_master'
                    WHERE master_id = ?
                      AND status IN ('pending', 'confirmed')
                      AND start_utc >= ?
                    """,
                    (master_id, now_iso),
                )

        await self.conn.execute(
            """
            UPDATE masters
            SET is_archived = 1, is_accepting_bookings = 0, archived_at = ?
            WHERE id = ?
            """,
            (now_iso, master_id),
        )
        await self.conn.commit()
        return await self.get_master_by_id(master_id), cancelled

    async def restore_master(
        self,
        tg_user_id: int,
        *,
        niche: str | None = None,
        business_title: str | None = None,
        bio: str | None = None,
        replace_services: bool = False,
    ) -> Master | None:
        """Restore an archived specialist cabinet (optionally switching to a new niche)."""
        existing = await self.get_master_by_tg_id(tg_user_id, include_archived=True)
        if existing is None or not existing.is_archived or existing.is_banned:
            return None

        await self.conn.execute(
            """
            UPDATE masters
            SET is_archived = 0, archived_at = NULL, is_accepting_bookings = 1
            WHERE id = ?
            """,
            (existing.id,),
        )
        if niche and niche in NICHE_PRESETS:
            await self.change_master_niche(
                existing.id,
                niche=niche,
                business_title=business_title,
                bio=bio,
                replace_services=replace_services,
            )
        else:
            await self.conn.commit()
        return await self.get_master_by_id(existing.id)

    async def get_all_masters(self, *, include_archived: bool = False) -> list[Master]:
        sql = "SELECT * FROM masters"
        if not include_archived:
            sql += " WHERE is_archived = 0"
        sql += " ORDER BY id ASC"
        cur = await self.conn.execute(sql)
        rows = await cur.fetchall()
        return [_row_to_master(r) for r in rows]

    async def search_masters(
        self,
        *,
        query: str = "",
        niche: str = "all",
        sort: str = "rating",
    ) -> list[dict[str, object]]:
        """Search masters by specialty/niche, rating, and Cyrillic-aware text query."""
        cur = await self.conn.execute(
            """
            SELECT m.*, COUNT(s.id) AS services_count, MIN(s.price) AS min_price
            FROM masters m
            INNER JOIN services s ON s.master_id = m.id AND s.is_active = 1
            WHERE m.is_archived = 0 AND m.is_banned = 0 AND m.is_accepting_bookings = 1
            GROUP BY m.id
            ORDER BY m.display_name COLLATE NOCASE ASC
            """
        )
        rows = await cur.fetchall()
        svc_cur = await self.conn.execute(
            "SELECT master_id, name FROM services WHERE is_active = 1 ORDER BY sort_order ASC, id ASC"
        )
        svc_map: dict[int, list[str]] = {}
        for sr in await svc_cur.fetchall():
            svc_map.setdefault(int(sr["master_id"]), []).append(str(sr["name"]))

        rev_cur = await self.conn.execute(
            "SELECT master_id, AVG(rating) AS avg_rating, COUNT(*) AS rev_cnt FROM reviews GROUP BY master_id"
        )
        rev_map: dict[int, tuple[float, int]] = {}
        for rr in await rev_cur.fetchall():
            rev_map[int(rr["master_id"])] = (round(float(rr["avg_rating"]), 1), int(rr["rev_cnt"]))

        q = query.strip().lower()
        results: list[dict[str, object]] = []
        for row in rows:
            m = _row_to_master(row)
            if niche in ("beauty", "tutor", "other") and m.niche != niche:
                continue
            service_names = svc_map.get(m.id, [])
            if q:
                haystack = " ".join([m.display_name, m.business_title, m.bio, *service_names]).lower()
                if q not in haystack:
                    continue
            rating_avg, reviews_count = rev_map.get(m.id, (None, 0))
            results.append(
                {
                    "id": m.id,
                    "slug": m.slug,
                    "display_name": m.display_name,
                    "business_title": m.business_title,
                    "niche": m.niche,
                    "bio": m.bio,
                    "services_count": int(row["services_count"]),
                    "min_price": int(row["min_price"]),
                    "service_names": service_names[:4],
                    "rating_avg": rating_avg,
                    "reviews_count": reviews_count,
                }
            )

        if sort == "price":
            results.sort(key=lambda x: (int(x["min_price"]), str(x["display_name"]).lower()))
        elif sort == "name":
            results.sort(key=lambda x: str(x["display_name"]).lower())
        else:  # rating
            results.sort(
                key=lambda x: (
                    -(float(x["rating_avg"]) if x["rating_avg"] is not None else -1.0),
                    -int(x["reviews_count"]),
                    str(x["display_name"]).lower(),
                )
            )
        return results

    async def mark_digest_sent(self, master_id: int, local_date: str) -> None:
        await self.conn.execute(
            "UPDATE masters SET last_digest_date = ? WHERE id = ?",
            (local_date, master_id),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Services
    # ------------------------------------------------------------------

    async def list_services(self, master_id: int, *, active_only: bool = False) -> list[Service]:
        sql = "SELECT * FROM services WHERE master_id = ?"
        if active_only:
            sql += " AND is_active = 1"
        sql += " ORDER BY sort_order ASC, id ASC"
        cur = await self.conn.execute(sql, (master_id,))
        rows = await cur.fetchall()
        return [_row_to_service(r) for r in rows]

    async def count_active_services(self, master_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) FROM services WHERE master_id = ? AND is_active = 1",
            (master_id,),
        )
        row = await cur.fetchone()
        return int(row[0])

    async def get_service(self, service_id: int, master_id: int | None = None) -> Service | None:
        if master_id is None:
            cur = await self.conn.execute("SELECT * FROM services WHERE id = ?", (service_id,))
        else:
            cur = await self.conn.execute(
                "SELECT * FROM services WHERE id = ? AND master_id = ?",
                (service_id, master_id),
            )
        row = await cur.fetchone()
        return _row_to_service(row) if row else None

    async def create_service(
        self,
        master_id: int,
        *,
        name: str,
        duration_min: int,
        price: int,
        description: str = "",
    ) -> Service:
        cur = await self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM services WHERE master_id = ?",
            (master_id,),
        )
        next_order = int((await cur.fetchone())[0])
        ins = await self.conn.execute(
            """
            INSERT INTO services (master_id, name, duration_min, price, description, is_active, sort_order)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (master_id, name.strip(), duration_min, price, description.strip(), next_order),
        )
        await self.conn.commit()
        service = await self.get_service(ins.lastrowid)
        assert service is not None
        return service

    async def update_service(
        self,
        service_id: int,
        master_id: int,
        *,
        name: str | None = None,
        duration_min: int | None = None,
        price: int | None = None,
        description: str | None = None,
    ) -> Service | None:
        fields: list[str] = []
        params: list[object] = []
        if name is not None:
            fields.append("name = ?")
            params.append(name.strip())
        if duration_min is not None:
            fields.append("duration_min = ?")
            params.append(duration_min)
        if price is not None:
            fields.append("price = ?")
            params.append(price)
        if description is not None:
            fields.append("description = ?")
            params.append(description.strip())
        if fields:
            params.extend([service_id, master_id])
            await self.conn.execute(
                f"UPDATE services SET {', '.join(fields)} WHERE id = ? AND master_id = ?",
                params,
            )
            await self.conn.commit()
        return await self.get_service(service_id, master_id)

    async def toggle_service(self, service_id: int, master_id: int) -> Service | None:
        await self.conn.execute(
            "UPDATE services SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ? AND master_id = ?",
            (service_id, master_id),
        )
        await self.conn.commit()
        return await self.get_service(service_id, master_id)

    async def delete_service(self, service_id: int, master_id: int) -> bool:
        """Delete a service if it has no appointments; otherwise deactivate it."""
        cur = await self.conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE service_id = ? AND master_id = ?",
            (service_id, master_id),
        )
        used_count = int((await cur.fetchone())[0])
        if used_count > 0:
            await self.conn.execute(
                "UPDATE services SET is_active = 0 WHERE id = ? AND master_id = ?",
                (service_id, master_id),
            )
            await self.conn.commit()
            return False
        await self.conn.execute(
            "DELETE FROM services WHERE id = ? AND master_id = ?",
            (service_id, master_id),
        )
        await self.conn.commit()
        return True

    # ------------------------------------------------------------------
    # Working Hours & Blocked Slots
    # ------------------------------------------------------------------

    async def get_working_hours(self, master_id: int) -> list[WorkingHours]:
        cur = await self.conn.execute(
            "SELECT * FROM working_hours WHERE master_id = ? ORDER BY weekday ASC",
            (master_id,),
        )
        rows = await cur.fetchall()
        return [_row_to_working_hours(r) for r in rows]

    async def get_working_day(self, master_id: int, weekday: int) -> WorkingHours | None:
        cur = await self.conn.execute(
            "SELECT * FROM working_hours WHERE master_id = ? AND weekday = ?",
            (master_id, weekday),
        )
        row = await cur.fetchone()
        return _row_to_working_hours(row) if row else None

    async def upsert_working_hours(
        self,
        master_id: int,
        weekday: int,
        *,
        is_working: bool,
        start_time: str,
        end_time: str,
        break_start: str | None = None,
        break_end: str | None = None,
    ) -> WorkingHours:
        await self.conn.execute(
            """
            INSERT INTO working_hours (master_id, weekday, is_working, start_time, end_time, break_start, break_end)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(master_id, weekday) DO UPDATE SET
                is_working = excluded.is_working,
                start_time = excluded.start_time,
                end_time = excluded.end_time,
                break_start = excluded.break_start,
                break_end = excluded.break_end
            """,
            (master_id, weekday, 1 if is_working else 0, start_time, end_time, break_start, break_end),
        )
        await self.conn.commit()
        day = await self.get_working_day(master_id, weekday)
        assert day is not None
        return day

    async def list_blocked_slots(
        self,
        master_id: int,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[BlockedSlot]:
        sql = "SELECT * FROM blocked_slots WHERE master_id = ?"
        params: list[object] = [master_id]
        if from_date is not None:
            sql += " AND block_date >= ?"
            params.append(from_date)
        if to_date is not None:
            sql += " AND block_date <= ?"
            params.append(to_date)
        sql += " ORDER BY block_date ASC, start_time ASC, id ASC"
        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        return [_row_to_blocked_slot(r) for r in rows]

    async def add_blocked_slot(
        self,
        master_id: int,
        *,
        block_date: str,
        start_time: str | None = None,
        end_time: str | None = None,
        reason: str = "",
    ) -> BlockedSlot:
        ins = await self.conn.execute(
            """
            INSERT INTO blocked_slots (master_id, block_date, start_time, end_time, reason)
            VALUES (?, ?, ?, ?, ?)
            """,
            (master_id, block_date, start_time, end_time, reason.strip()),
        )
        await self.conn.commit()
        cur = await self.conn.execute("SELECT * FROM blocked_slots WHERE id = ?", (ins.lastrowid,))
        row = await cur.fetchone()
        assert row is not None
        return _row_to_blocked_slot(row)

    async def delete_blocked_slot(self, block_id: int, master_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM blocked_slots WHERE id = ? AND master_id = ?",
            (block_id, master_id),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Clients
    # ------------------------------------------------------------------

    async def get_or_create_client_by_tg(
        self,
        master_id: int,
        *,
        tg_user_id: int,
        tg_username: str | None,
        name: str,
        phone: str = "",
    ) -> tuple[Client, bool]:
        """Return (client, created) for a Telegram user under this master."""
        cur = await self.conn.execute(
            "SELECT * FROM clients WHERE master_id = ? AND tg_user_id = ?",
            (master_id, tg_user_id),
        )
        row = await cur.fetchone()
        if row is not None:
            existing = _row_to_client(row)
            # Keep username / phone fresh if newly provided
            new_username = tg_username if tg_username is not None else existing.tg_username
            new_phone = phone.strip() if phone.strip() else existing.phone
            if new_username != existing.tg_username or new_phone != existing.phone:
                await self.conn.execute(
                    "UPDATE clients SET tg_username = ?, phone = ? WHERE id = ?",
                    (new_username, new_phone, existing.id),
                )
                await self.conn.commit()
                updated = await self.get_client(existing.id, master_id)
                assert updated is not None
                return updated, False
            return existing, False

        now_iso = format_utc(utc_now())
        ins = await self.conn.execute(
            """
            INSERT INTO clients (master_id, tg_user_id, tg_username, name, phone, notes, tags, created_at)
            VALUES (?, ?, ?, ?, ?, '', '', ?)
            """,
            (master_id, tg_user_id, tg_username, name.strip() or "Клиент", phone.strip(), now_iso),
        )
        await self.conn.commit()
        client = await self.get_client(ins.lastrowid, master_id)
        assert client is not None
        return client, True

    async def create_offline_client(
        self,
        master_id: int,
        *,
        name: str,
        phone: str = "",
        notes: str = "",
    ) -> Client:
        """Create an offline client (without tg_user_id, stored as SQL NULL)."""
        now_iso = format_utc(utc_now())
        ins = await self.conn.execute(
            """
            INSERT INTO clients (master_id, tg_user_id, tg_username, name, phone, notes, tags, created_at)
            VALUES (?, NULL, NULL, ?, ?, ?, '', ?)
            """,
            (master_id, name.strip(), phone.strip(), notes.strip(), now_iso),
        )
        await self.conn.commit()
        client = await self.get_client(ins.lastrowid, master_id)
        assert client is not None
        return client

    async def get_client(self, client_id: int, master_id: int | None = None) -> Client | None:
        if master_id is None:
            cur = await self.conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,))
        else:
            cur = await self.conn.execute(
                "SELECT * FROM clients WHERE id = ? AND master_id = ?",
                (client_id, master_id),
            )
        row = await cur.fetchone()
        return _row_to_client(row) if row else None

    async def count_clients(self, master_id: int) -> int:
        cur = await self.conn.execute("SELECT COUNT(*) FROM clients WHERE master_id = ?", (master_id,))
        row = await cur.fetchone()
        return int(row[0])

    async def list_clients(
        self,
        master_id: int,
        *,
        search: str = "",
        filter_mode: str = "all",  # all | vip | sleeping
        now_utc: datetime | None = None,
    ) -> list[ClientWithStats]:
        """List clients with aggregated visit/LTV stats and optional search/segment filter."""
        now_dt = now_utc or utc_now()
        sleeping_cutoff = format_utc(now_dt - timedelta(days=30))
        now_iso = format_utc(now_dt)

        cur = await self.conn.execute(
            """
            SELECT
                c.*,
                COALESCE(SUM(CASE WHEN a.status = 'completed' THEN 1 ELSE 0 END), 0) AS visits_count,
                COALESCE(SUM(CASE WHEN a.status IN ('pending', 'confirmed') AND a.start_utc >= ? THEN 1 ELSE 0 END), 0) AS upcoming_count,
                COALESCE(SUM(CASE WHEN a.status = 'no_show' THEN 1 ELSE 0 END), 0) AS no_shows_count,
                COALESCE(SUM(CASE WHEN a.status = 'completed' THEN COALESCE(a.paid_amount, a.price) ELSE 0 END), 0) AS ltv,
                MAX(CASE WHEN a.status = 'completed' THEN a.start_utc ELSE NULL END) AS last_visit_utc
            FROM clients c
            LEFT JOIN appointments a ON a.client_id = c.id
            WHERE c.master_id = ?
            GROUP BY c.id
            ORDER BY c.name COLLATE NOCASE ASC, c.id DESC
            """,
            (now_iso, master_id),
        )
        rows = await cur.fetchall()
        results: list[ClientWithStats] = []
        q = search.strip().lower()

        for row in rows:
            client = _row_to_client(row)
            if q and q not in client.name.lower() and q not in client.phone.lower() and q not in (client.tg_username or "").lower():
                continue

            item = ClientWithStats(
                client=client,
                visits_count=int(row["visits_count"]),
                upcoming_count=int(row["upcoming_count"]),
                no_shows_count=int(row["no_shows_count"]),
                ltv=int(row["ltv"]),
                last_visit_utc=row["last_visit_utc"],
            )
            if filter_mode == "vip":
                tags_lower = [t.strip().lower() for t in client.tags.split(",") if t.strip()]
                if "vip" not in tags_lower:
                    continue
            elif filter_mode == "sleeping":
                # Sleeping: had at least one completed visit, last visit >30 days ago, no upcoming booking
                if not (item.visits_count > 0 and item.last_visit_utc and item.last_visit_utc < sleeping_cutoff and item.upcoming_count == 0):
                    continue
            results.append(item)

        return results

    async def get_client_with_stats(self, client_id: int, master_id: int, now_utc: datetime | None = None) -> ClientWithStats | None:
        now_iso = format_utc(now_utc or utc_now())
        cur = await self.conn.execute(
            """
            SELECT
                c.*,
                COALESCE(SUM(CASE WHEN a.status = 'completed' THEN 1 ELSE 0 END), 0) AS visits_count,
                COALESCE(SUM(CASE WHEN a.status IN ('pending', 'confirmed') AND a.start_utc >= ? THEN 1 ELSE 0 END), 0) AS upcoming_count,
                COALESCE(SUM(CASE WHEN a.status = 'no_show' THEN 1 ELSE 0 END), 0) AS no_shows_count,
                COALESCE(SUM(CASE WHEN a.status = 'completed' THEN COALESCE(a.paid_amount, a.price) ELSE 0 END), 0) AS ltv,
                MAX(CASE WHEN a.status = 'completed' THEN a.start_utc ELSE NULL END) AS last_visit_utc
            FROM clients c
            LEFT JOIN appointments a ON a.client_id = c.id
            WHERE c.id = ? AND c.master_id = ?
            GROUP BY c.id
            """,
            (now_iso, client_id, master_id),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        return ClientWithStats(
            client=_row_to_client(row),
            visits_count=int(row["visits_count"]),
            upcoming_count=int(row["upcoming_count"]),
            no_shows_count=int(row["no_shows_count"]),
            ltv=int(row["ltv"]),
            last_visit_utc=row["last_visit_utc"],
        )

    async def update_client_notes(self, client_id: int, master_id: int, notes: str) -> Client | None:
        await self.conn.execute(
            "UPDATE clients SET notes = ? WHERE id = ? AND master_id = ?",
            (notes.strip(), client_id, master_id),
        )
        await self.conn.commit()
        return await self.get_client(client_id, master_id)

    async def update_client_tags(self, client_id: int, master_id: int, tags: str) -> Client | None:
        normalized = ", ".join(t.strip() for t in tags.split(",") if t.strip())
        await self.conn.execute(
            "UPDATE clients SET tags = ? WHERE id = ? AND master_id = ?",
            (normalized, client_id, master_id),
        )
        await self.conn.commit()
        return await self.get_client(client_id, master_id)

    async def update_client_contact(
        self,
        client_id: int,
        master_id: int,
        *,
        name: str | None = None,
        phone: str | None = None,
    ) -> Client | None:
        fields: list[str] = []
        params: list[object] = []
        if name is not None:
            fields.append("name = ?")
            params.append(name.strip())
        if phone is not None:
            fields.append("phone = ?")
            params.append(phone.strip())
        if fields:
            params.extend([client_id, master_id])
            await self.conn.execute(
                f"UPDATE clients SET {', '.join(fields)} WHERE id = ? AND master_id = ?",
                params,
            )
            await self.conn.commit()
        return await self.get_client(client_id, master_id)

    async def delete_client(self, client_id: int, master_id: int) -> bool:
        """Delete a client only if they have zero appointments; returns True if deleted."""
        cur = await self.conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE client_id = ? AND master_id = ?",
            (client_id, master_id),
        )
        cnt = int((await cur.fetchone())[0])
        if cnt > 0:
            return False
        res = await self.conn.execute(
            "DELETE FROM clients WHERE id = ? AND master_id = ?",
            (client_id, master_id),
        )
        await self.conn.commit()
        return res.rowcount > 0

    async def list_client_masters(self, tg_user_id: int) -> list[Master]:
        """List active masters that a Telegram user has booked or been registered with as a client."""
        cur = await self.conn.execute(
            """
            SELECT DISTINCT m.*
            FROM masters m
            INNER JOIN clients c ON c.master_id = m.id
            WHERE c.tg_user_id = ? AND m.is_archived = 0
            ORDER BY m.id DESC
            """,
            (tg_user_id,),
        )
        rows = await cur.fetchall()
        return [_row_to_master(r) for r in rows]

    # ------------------------------------------------------------------
    # Appointments
    # ------------------------------------------------------------------

    async def create_appointment(
        self,
        *,
        master_id: int,
        client_id: int,
        service_id: int,
        service_name: str,
        price: int,
        duration_min: int,
        start_utc: datetime,
        end_utc: datetime,
        status: str = "confirmed",
        client_comment: str = "",
        master_note: str = "",
        buffer_min: int = 0,
        exclude_appointment_id: int | None = None,
    ) -> Appointment:
        """Create an appointment atomically after checking overlap against active bookings."""
        if end_utc <= start_utc:
            raise ValueError("end_utc must be after start_utc")
        start_iso = format_utc(start_utc)
        end_iso = format_utc(end_utc)
        buf_delta = timedelta(minutes=max(0, buffer_min))
        check_start_iso = format_utc(start_utc - buf_delta)
        check_end_iso = format_utc(end_utc + buf_delta)
        now_iso = format_utc(utc_now())

        # Begin immediate transaction to serialize concurrent booking checks
        await self.conn.execute("BEGIN IMMEDIATE")
        try:
            sql = """
                SELECT id FROM appointments
                WHERE master_id = ?
                  AND status IN ('pending', 'confirmed')
                  AND start_utc < ?
                  AND end_utc > ?
            """
            params: list[object] = [master_id, check_end_iso, check_start_iso]
            if exclude_appointment_id is not None:
                sql += " AND id != ?"
                params.append(exclude_appointment_id)

            cur = await self.conn.execute(sql, params)
            if await cur.fetchone() is not None:
                raise SlotConflictError("Selected time slot overlaps an existing booking.")

            ins = await self.conn.execute(
                """
                INSERT INTO appointments (
                    master_id, client_id, service_id, service_name, price, duration_min,
                    start_utc, end_utc, status, payment_method, paid_amount,
                    client_comment, master_note, reminded_24h, reminded_2h, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, 0, 0, ?)
                """,
                (
                    master_id,
                    client_id,
                    service_id,
                    service_name,
                    price,
                    duration_min,
                    start_iso,
                    end_iso,
                    status,
                    client_comment.strip(),
                    master_note.strip(),
                    now_iso,
                ),
            )
            await self.conn.commit()
        except Exception:
            await self.conn.rollback()
            raise

        cur2 = await self.conn.execute("SELECT * FROM appointments WHERE id = ?", (ins.lastrowid,))
        row = await cur2.fetchone()
        assert row is not None
        return _row_to_appointment(row)

    async def reschedule_appointment(
        self,
        appointment_id: int,
        master_id: int,
        *,
        new_start_utc: datetime,
        new_end_utc: datetime,
        buffer_min: int = 0,
    ) -> AppointmentDetail | None:
        """Atomically move an active appointment to a new time window and reset reminders."""
        if new_end_utc <= new_start_utc:
            raise ValueError("new_end_utc must be after new_start_utc")
        start_iso = format_utc(new_start_utc)
        end_iso = format_utc(new_end_utc)
        buf_delta = timedelta(minutes=max(0, buffer_min))
        check_start_iso = format_utc(new_start_utc - buf_delta)
        check_end_iso = format_utc(new_end_utc + buf_delta)

        await self.conn.execute("BEGIN IMMEDIATE")
        try:
            cur_a = await self.conn.execute(
                "SELECT status FROM appointments WHERE id = ? AND master_id = ?",
                (appointment_id, master_id),
            )
            row_a = await cur_a.fetchone()
            if row_a is None or row_a["status"] not in ("pending", "confirmed"):
                await self.conn.rollback()
                return None

            cur_ov = await self.conn.execute(
                """
                SELECT id FROM appointments
                WHERE master_id = ?
                  AND id != ?
                  AND status IN ('pending', 'confirmed')
                  AND start_utc < ?
                  AND end_utc > ?
                """,
                (master_id, appointment_id, check_end_iso, check_start_iso),
            )
            if await cur_ov.fetchone() is not None:
                raise SlotConflictError("Selected time slot overlaps an existing booking.")

            await self.conn.execute(
                """
                UPDATE appointments
                SET start_utc = ?, end_utc = ?, reminded_24h = 0, reminded_2h = 0
                WHERE id = ? AND master_id = ?
                """,
                (start_iso, end_iso, appointment_id, master_id),
            )
            await self.conn.commit()
        except Exception:
            await self.conn.rollback()
            raise

        return await self.get_appointment_detail(appointment_id)

    async def count_month_bookings(self, master_id: int, month_start_utc: datetime, month_end_utc: datetime) -> int:
        """Count non-cancelled bookings whose start_utc falls within [month_start_utc, month_end_utc)."""
        cur = await self.conn.execute(
            """
            SELECT COUNT(*) FROM appointments
            WHERE master_id = ?
              AND start_utc >= ?
              AND start_utc < ?
              AND status IN ('pending', 'confirmed', 'completed', 'no_show')
            """,
            (master_id, format_utc(month_start_utc), format_utc(month_end_utc)),
        )
        row = await cur.fetchone()
        return int(row[0])

    async def list_master_appointments(
        self,
        master_id: int,
        *,
        start_from_utc: datetime | None = None,
        start_to_utc: datetime | None = None,
        statuses: tuple[str, ...] | None = None,
        client_id: int | None = None,
        descending: bool = False,
        limit: int | None = None,
    ) -> list[AppointmentDetail]:
        sql = """
            SELECT
                a.*,
                c.name AS client_name,
                c.tg_user_id AS client_tg_user_id,
                c.tg_username AS client_tg_username,
                c.phone AS client_phone,
                m.display_name AS master_name,
                m.business_title AS master_business_title,
                m.tg_user_id AS master_tg_user_id,
                m.timezone AS master_timezone,
                m.slug AS master_slug,
                m.plan AS master_plan,
                m.pro_until AS master_pro_until
            FROM appointments a
            INNER JOIN clients c ON c.id = a.client_id
            INNER JOIN masters m ON m.id = a.master_id
            WHERE a.master_id = ?
        """
        params: list[object] = [master_id]
        if start_from_utc is not None:
            sql += " AND a.start_utc >= ?"
            params.append(format_utc(start_from_utc))
        if start_to_utc is not None:
            sql += " AND a.start_utc < ?"
            params.append(format_utc(start_to_utc))
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql += f" AND a.status IN ({placeholders})"
            params.extend(statuses)
        if client_id is not None:
            sql += " AND a.client_id = ?"
            params.append(client_id)

        order = "DESC" if descending else "ASC"
        sql += f" ORDER BY a.start_utc {order}, a.id {order}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)

        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        return [_row_to_appointment_detail(r) for r in rows]

    async def list_client_appointments(
        self,
        tg_user_id: int,
        *,
        upcoming_only: bool = True,
        now_utc: datetime | None = None,
        limit: int = 20,
    ) -> list[AppointmentDetail]:
        now_iso = format_utc(now_utc or utc_now())
        sql = """
            SELECT
                a.*,
                c.name AS client_name,
                c.tg_user_id AS client_tg_user_id,
                c.tg_username AS client_tg_username,
                c.phone AS client_phone,
                m.display_name AS master_name,
                m.business_title AS master_business_title,
                m.tg_user_id AS master_tg_user_id,
                m.timezone AS master_timezone,
                m.slug AS master_slug,
                m.plan AS master_plan,
                m.pro_until AS master_pro_until
            FROM appointments a
            INNER JOIN clients c ON c.id = a.client_id
            INNER JOIN masters m ON m.id = a.master_id
            WHERE c.tg_user_id = ?
        """
        params: list[object] = [tg_user_id]
        if upcoming_only:
            sql += " AND a.start_utc >= ? AND a.status IN ('pending', 'confirmed')"
            params.append(now_iso)
            sql += " ORDER BY a.start_utc ASC LIMIT ?"
        else:
            sql += " ORDER BY a.start_utc DESC LIMIT ?"
        params.append(limit)

        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        return [_row_to_appointment_detail(r) for r in rows]

    async def get_appointment_detail(self, appointment_id: int) -> AppointmentDetail | None:
        cur = await self.conn.execute(
            """
            SELECT
                a.*,
                c.name AS client_name,
                c.tg_user_id AS client_tg_user_id,
                c.tg_username AS client_tg_username,
                c.phone AS client_phone,
                m.display_name AS master_name,
                m.business_title AS master_business_title,
                m.tg_user_id AS master_tg_user_id,
                m.timezone AS master_timezone,
                m.slug AS master_slug,
                m.plan AS master_plan,
                m.pro_until AS master_pro_until
            FROM appointments a
            INNER JOIN clients c ON c.id = a.client_id
            INNER JOIN masters m ON m.id = a.master_id
            WHERE a.id = ?
            """,
            (appointment_id,),
        )
        row = await cur.fetchone()
        return _row_to_appointment_detail(row) if row else None

    async def update_appointment_status(self, appointment_id: int, status: str) -> AppointmentDetail | None:
        await self.conn.execute(
            "UPDATE appointments SET status = ? WHERE id = ?",
            (status, appointment_id),
        )
        await self.conn.commit()
        return await self.get_appointment_detail(appointment_id)

    async def complete_and_pay_appointment(
        self,
        appointment_id: int,
        *,
        payment_method: str,
        paid_amount: int,
    ) -> AppointmentDetail | None:
        await self.conn.execute(
            """
            UPDATE appointments
            SET status = 'completed', payment_method = ?, paid_amount = ?
            WHERE id = ?
            """,
            (payment_method, paid_amount, appointment_id),
        )
        await self.conn.commit()
        return await self.get_appointment_detail(appointment_id)

    async def update_appointment_note(self, appointment_id: int, master_note: str) -> AppointmentDetail | None:
        await self.conn.execute(
            "UPDATE appointments SET master_note = ? WHERE id = ?",
            (master_note.strip(), appointment_id),
        )
        await self.conn.commit()
        return await self.get_appointment_detail(appointment_id)

    async def get_due_reminders_24h(self, now_utc: datetime) -> list[AppointmentDetail]:
        win_start = format_utc(now_utc + timedelta(hours=23))
        win_end = format_utc(now_utc + timedelta(hours=24, minutes=30))
        return await self._query_due_reminders("reminded_24h", win_start, win_end)

    async def get_due_reminders_2h(self, now_utc: datetime) -> list[AppointmentDetail]:
        win_start = format_utc(now_utc + timedelta(hours=1, minutes=30))
        win_end = format_utc(now_utc + timedelta(hours=2, minutes=15))
        return await self._query_due_reminders("reminded_2h", win_start, win_end)

    async def _query_due_reminders(
        self,
        flag_column: str,
        win_start_iso: str,
        win_end_iso: str,
    ) -> list[AppointmentDetail]:
        assert flag_column in ("reminded_24h", "reminded_2h")
        cur = await self.conn.execute(
            f"""
            SELECT
                a.*,
                c.name AS client_name,
                c.tg_user_id AS client_tg_user_id,
                c.tg_username AS client_tg_username,
                c.phone AS client_phone,
                m.display_name AS master_name,
                m.business_title AS master_business_title,
                m.tg_user_id AS master_tg_user_id,
                m.timezone AS master_timezone,
                m.slug AS master_slug,
                m.plan AS master_plan,
                m.pro_until AS master_pro_until
            FROM appointments a
            INNER JOIN clients c ON c.id = a.client_id
            INNER JOIN masters m ON m.id = a.master_id
            WHERE a.{flag_column} = 0
              AND a.status IN ('pending', 'confirmed')
              AND c.tg_user_id IS NOT NULL
              AND a.start_utc >= ?
              AND a.start_utc <= ?
            ORDER BY a.start_utc ASC
            """,
            (win_start_iso, win_end_iso),
        )
        rows = await cur.fetchall()
        return [_row_to_appointment_detail(r) for r in rows]

    async def mark_reminded(self, appointment_id: int, *, kind: str) -> None:
        col = "reminded_24h" if kind == "24h" else "reminded_2h"
        await self.conn.execute(f"UPDATE appointments SET {col} = 1 WHERE id = ?", (appointment_id,))
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Billing & Promo
    # ------------------------------------------------------------------

    async def record_payment_event(
        self,
        *,
        master_id: int,
        provider: str,
        amount: int,
        currency: str,
        days_granted: int,
        payload: str = "",
        telegram_charge_id: str = "",
    ) -> PaymentEvent:
        now_iso = format_utc(utc_now())
        ins = await self.conn.execute(
            """
            INSERT INTO payment_events (
                master_id, provider, amount, currency, days_granted, payload, telegram_charge_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (master_id, provider, amount, currency, days_granted, payload, telegram_charge_id, now_iso),
        )
        await self.conn.commit()
        cur = await self.conn.execute("SELECT * FROM payment_events WHERE id = ?", (ins.lastrowid,))
        row = await cur.fetchone()
        assert row is not None
        return PaymentEvent(
            id=row["id"],
            master_id=row["master_id"],
            provider=row["provider"],
            amount=row["amount"],
            currency=row["currency"],
            days_granted=row["days_granted"],
            payload=row["payload"],
            telegram_charge_id=row["telegram_charge_id"],
            created_at=row["created_at"],
        )

    async def redeem_promo(self, master_id: int, code: str, days_granted: int) -> None:
        normalized = code.strip().upper()
        now_iso = format_utc(utc_now())
        try:
            await self.conn.execute(
                """
                INSERT INTO promo_redemptions (master_id, code, days_granted, redeemed_at)
                VALUES (?, ?, ?, ?)
                """,
                (master_id, normalized, days_granted, now_iso),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError as exc:
            raise PromoAlreadyRedeemedError("Promo code already used by this master.") from exc

    # ------------------------------------------------------------------
    # Reviews
    # ------------------------------------------------------------------

    async def create_review(
        self,
        *,
        master_id: int,
        client_id: int,
        appointment_id: int,
        rating: int,
        comment: str = "",
    ) -> Review:
        """Store a verified post-visit review for a completed appointment."""
        now_iso = format_utc(utc_now())
        try:
            ins = await self.conn.execute(
                """
                INSERT INTO reviews (master_id, client_id, appointment_id, rating, comment, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (master_id, client_id, appointment_id, rating, comment.strip(), now_iso),
            )
            await self.conn.commit()
        except aiosqlite.IntegrityError as exc:
            raise ReviewAlreadyExistsError("Review for this appointment already exists.") from exc

        cur = await self.conn.execute(
            """
            SELECT r.*, c.name AS client_name, a.service_name AS service_name
            FROM reviews r
            INNER JOIN clients c ON c.id = r.client_id
            INNER JOIN appointments a ON a.id = r.appointment_id
            WHERE r.id = ?
            """,
            (ins.lastrowid,),
        )
        row = await cur.fetchone()
        assert row is not None
        return Review(
            id=row["id"],
            master_id=row["master_id"],
            client_id=row["client_id"],
            appointment_id=row["appointment_id"],
            client_name=row["client_name"],
            service_name=row["service_name"],
            rating=int(row["rating"]),
            comment=row["comment"],
            created_at=row["created_at"],
        )

    async def list_master_reviews(self, master_id: int, *, limit: int = 20) -> list[Review]:
        cur = await self.conn.execute(
            """
            SELECT r.*, c.name AS client_name, a.service_name AS service_name
            FROM reviews r
            INNER JOIN clients c ON c.id = r.client_id
            INNER JOIN appointments a ON a.id = r.appointment_id
            WHERE r.master_id = ?
            ORDER BY r.created_at DESC, r.id DESC
            LIMIT ?
            """,
            (master_id, limit),
        )
        rows = await cur.fetchall()
        return [
            Review(
                id=r["id"],
                master_id=r["master_id"],
                client_id=r["client_id"],
                appointment_id=r["appointment_id"],
                client_name=r["client_name"],
                service_name=r["service_name"],
                rating=int(r["rating"]),
                comment=r["comment"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def get_master_rating_summary(self, master_id: int) -> tuple[float | None, int]:
        cur = await self.conn.execute(
            "SELECT AVG(rating) AS avg_rating, COUNT(*) AS cnt FROM reviews WHERE master_id = ?",
            (master_id,),
        )
        row = await cur.fetchone()
        cnt = int(row["cnt"])
        if cnt == 0 or row["avg_rating"] is None:
            return None, 0
        return round(float(row["avg_rating"]), 1), cnt

    async def get_reviewed_appointment_ids(self, tg_user_id: int) -> set[int]:
        cur = await self.conn.execute(
            """
            SELECT r.appointment_id
            FROM reviews r
            INNER JOIN clients c ON c.id = r.client_id
            WHERE c.tg_user_id = ?
            """,
            (tg_user_id,),
        )
        rows = await cur.fetchall()
        return {int(r["appointment_id"]) for r in rows}

    async def get_platform_analytics(
        self,
        *,
        days: int = 30,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Aggregate platform-wide metrics across all specialists, bookings, clients, and payments."""
        from datetime import timedelta, timezone

        days = max(7, min(int(days), 90))
        now = now_utc or utc_now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        else:
            now = now.astimezone(timezone.utc)

        today_date = now.date()
        period_start_date = today_date - timedelta(days=days - 1)
        prev_start_date = period_start_date - timedelta(days=days)

        period_start_dt = datetime(
            period_start_date.year, period_start_date.month, period_start_date.day, tzinfo=timezone.utc
        )
        prev_start_dt = datetime(
            prev_start_date.year, prev_start_date.month, prev_start_date.day, tzinfo=timezone.utc
        )
        period_start_iso = format_utc(period_start_dt)
        prev_start_iso = format_utc(prev_start_dt)
        active_30d_cutoff_iso = format_utc(now - timedelta(days=30))
        active_7d_cutoff_iso = format_utc(now - timedelta(days=7))
        now_iso = format_utc(now)

        def _parse_iso_safe(value: str | None) -> datetime | None:
            if not value:
                return None
            try:
                parsed = parse_utc(value)
                return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except Exception:
                return None

        def _is_pro_active(m: Master) -> bool:
            if m.plan != "pro" or not m.pro_until:
                return False
            until_dt = _parse_iso_safe(m.pro_until)
            return until_dt is not None and until_dt > now

        masters_all = await self.get_all_masters(include_archived=True)

        # Active service counts per master
        svc_cur = await self.conn.execute(
            "SELECT master_id, COUNT(*) AS cnt FROM services WHERE is_active = 1 GROUP BY master_id"
        )
        services_by_master = {int(r["master_id"]): int(r["cnt"]) for r in await svc_cur.fetchall()}

        # Client counts per master + global distinct Telegram users
        cli_cur = await self.conn.execute(
            "SELECT master_id, COUNT(*) AS cnt FROM clients GROUP BY master_id"
        )
        clients_by_master = {int(r["master_id"]): int(r["cnt"]) for r in await cli_cur.fetchall()}

        cli_totals_cur = await self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_clients,
                COUNT(DISTINCT tg_user_id) AS unique_tg_clients
            FROM clients
            """
        )
        cli_totals_row = await cli_totals_cur.fetchone()
        total_client_records = int(cli_totals_row["total_clients"] or 0) if cli_totals_row else 0
        unique_tg_clients = int(cli_totals_row["unique_tg_clients"] or 0) if cli_totals_row else 0

        # Reviews per master + platform totals
        rev_cur = await self.conn.execute(
            "SELECT master_id, COUNT(*) AS cnt, AVG(rating) AS avg_rating FROM reviews GROUP BY master_id"
        )
        reviews_by_master: dict[int, tuple[int, float]] = {}
        total_reviews = 0
        rating_weighted_sum = 0.0
        for r in await rev_cur.fetchall():
            cnt = int(r["cnt"] or 0)
            avg_val = float(r["avg_rating"] or 0.0)
            reviews_by_master[int(r["master_id"])] = (cnt, avg_val)
            total_reviews += cnt
            rating_weighted_sum += avg_val * cnt
        avg_platform_rating = round(rating_weighted_sum / total_reviews, 2) if total_reviews > 0 else 0.0

        # Per-master appointment totals
        appt_master_cur = await self.conn.execute(
            """
            SELECT
                master_id,
                COUNT(*) AS total_appts,
                SUM(CASE WHEN status IN ('pending', 'confirmed') THEN 1 ELSE 0 END) AS active_upcoming,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_appts,
                SUM(CASE WHEN status IN ('cancelled_client', 'cancelled_master', 'no_show') THEN 1 ELSE 0 END) AS cancelled_appts,
                SUM(CASE WHEN status = 'completed' THEN COALESCE(paid_amount, price, 0) ELSE 0 END) AS gmv_total,
                SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS period_appts,
                SUM(CASE WHEN status = 'completed' AND start_utc >= ? AND start_utc <= ? THEN COALESCE(paid_amount, price, 0) ELSE 0 END) AS period_gmv,
                MAX(created_at) AS last_appt_created_at
            FROM appointments
            GROUP BY master_id
            """,
            (period_start_iso, period_start_iso, now_iso),
        )
        appts_by_master: dict[int, dict[str, Any]] = {}
        for r in await appt_master_cur.fetchall():
            appts_by_master[int(r["master_id"])] = {
                "total_appts": int(r["total_appts"] or 0),
                "active_upcoming": int(r["active_upcoming"] or 0),
                "completed_appts": int(r["completed_appts"] or 0),
                "cancelled_appts": int(r["cancelled_appts"] or 0),
                "gmv_total": int(r["gmv_total"] or 0),
                "period_appts": int(r["period_appts"] or 0),
                "period_gmv": int(r["period_gmv"] or 0),
                "last_appt_created_at": r["last_appt_created_at"],
            }

        # Global appointment totals (lifetime + status distribution)
        appt_global_cur = await self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_appts,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending_appts,
                SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed_appts,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_appts,
                SUM(CASE WHEN status IN ('cancelled_client', 'cancelled_master') THEN 1 ELSE 0 END) AS cancelled_appts,
                SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) AS no_show_appts,
                SUM(CASE WHEN status = 'completed' THEN COALESCE(paid_amount, price, 0) ELSE 0 END) AS gmv_total
            FROM appointments
            """
        )
        ag_row = await appt_global_cur.fetchone()
        total_bookings = int(ag_row["total_appts"] or 0) if ag_row else 0
        completed_bookings = int(ag_row["completed_appts"] or 0) if ag_row else 0
        cancelled_bookings = int(ag_row["cancelled_appts"] or 0) if ag_row else 0
        no_show_bookings = int(ag_row["no_show_appts"] or 0) if ag_row else 0
        gmv_total = int(ag_row["gmv_total"] or 0) if ag_row else 0
        avg_ticket = round(gmv_total / completed_bookings) if completed_bookings > 0 else 0

        # Prepare daily series buckets covering [period_start_date .. today_date]
        daily_map: dict[str, dict[str, Any]] = {}
        for idx in range(days):
            day = period_start_date + timedelta(days=idx)
            day_iso = day.isoformat()
            daily_map[day_iso] = {
                "date": day_iso,
                "label": day.strftime("%d.%m"),
                "bookings_created": 0,
                "completed_count": 0,
                "gmv": 0,
                "new_masters": 0,
                "pro_stars": 0,
            }

        # Windowed appointments for daily chart and prev-period deltas
        win_appt_cur = await self.conn.execute(
            """
            SELECT status, price, paid_amount, start_utc, created_at
            FROM appointments
            WHERE created_at >= ? OR start_utc >= ?
            """,
            (prev_start_iso, prev_start_iso),
        )
        bookings_period = 0
        bookings_prev = 0
        gmv_period = 0
        gmv_prev = 0
        completed_period = 0
        cancelled_period = 0

        for r in await win_appt_cur.fetchall():
            status = r["status"]
            amount = int(r["paid_amount"] if r["paid_amount"] is not None else (r["price"] or 0))
            created_dt = _parse_iso_safe(r["created_at"])
            start_dt = _parse_iso_safe(r["start_utc"])

            if created_dt is not None:
                c_date = created_dt.date()
                if period_start_date <= c_date <= today_date:
                    bookings_period += 1
                    if status in ("cancelled_client", "cancelled_master", "no_show"):
                        cancelled_period += 1
                    day_key = c_date.isoformat()
                    if day_key in daily_map:
                        daily_map[day_key]["bookings_created"] += 1
                elif prev_start_date <= c_date < period_start_date:
                    bookings_prev += 1

            if status == "completed" and start_dt is not None:
                s_date = start_dt.date()
                if period_start_date <= s_date <= today_date and start_dt <= now:
                    completed_period += 1
                    gmv_period += amount
                    day_key = s_date.isoformat()
                    if day_key in daily_map:
                        daily_map[day_key]["completed_count"] += 1
                        daily_map[day_key]["gmv"] += amount
                elif prev_start_date <= s_date < period_start_date:
                    gmv_prev += amount

        # Payment events (Stars / Pro grants / Trials)
        pay_cur = await self.conn.execute(
            """
            SELECT
                p.id, p.master_id, p.provider, p.amount, p.currency, p.days_granted, p.payload, p.created_at,
                m.display_name AS master_name, m.business_title AS master_business_title, m.slug AS master_slug
            FROM payment_events p
            LEFT JOIN masters m ON m.id = p.master_id
            ORDER BY p.created_at DESC
            """
        )
        stars_total = 0
        stars_period = 0
        paid_pro_master_ids: set[int] = set()
        recent_payments: list[dict[str, Any]] = []
        for r in await pay_cur.fetchall():
            currency = str(r["currency"] or "")
            amount = int(r["amount"] or 0)
            provider = str(r["provider"] or "")
            c_dt = _parse_iso_safe(r["created_at"])
            if currency == "XTR" and amount > 0:
                stars_total += amount
                if provider != "demo_stars":
                    paid_pro_master_ids.add(int(r["master_id"]))
                if c_dt is not None and period_start_date <= c_dt.date() <= today_date:
                    stars_period += amount
                    day_key = c_dt.date().isoformat()
                    if day_key in daily_map:
                        daily_map[day_key]["pro_stars"] += amount
            if len(recent_payments) < 25:
                recent_payments.append(
                    {
                        "id": int(r["id"]),
                        "master_id": int(r["master_id"]),
                        "master_name": r["master_name"] or "Удалённый мастер",
                        "master_business_title": r["master_business_title"] or "",
                        "master_slug": r["master_slug"] or "",
                        "provider": provider,
                        "amount": amount,
                        "currency": currency,
                        "days_granted": int(r["days_granted"] or 0),
                        "payload": r["payload"] or "",
                        "created_at": r["created_at"],
                    }
                )

        # Recent appointments across platform
        recent_cur = await self.conn.execute(
            """
            SELECT
                a.id, a.service_name, a.price, a.paid_amount, a.status,
                a.start_utc, a.created_at, a.payment_method,
                c.name AS client_name,
                m.id AS master_id, m.display_name AS master_name,
                m.business_title AS master_business_title, m.slug AS master_slug, m.niche AS master_niche
            FROM appointments a
            INNER JOIN clients c ON c.id = a.client_id
            INNER JOIN masters m ON m.id = a.master_id
            ORDER BY a.created_at DESC
            LIMIT 25
            """
        )
        recent_appointments = [
            {
                "id": int(r["id"]),
                "service_name": r["service_name"],
                "price": int(r["price"] or 0),
                "paid_amount": int(r["paid_amount"]) if r["paid_amount"] is not None else None,
                "status": r["status"],
                "start_utc": r["start_utc"],
                "created_at": r["created_at"],
                "payment_method": r["payment_method"],
                "client_name": r["client_name"],
                "master_id": int(r["master_id"]),
                "master_name": r["master_name"],
                "master_business_title": r["master_business_title"],
                "master_slug": r["master_slug"],
                "master_niche": r["master_niche"],
            }
            for r in await recent_cur.fetchall()
        ]

        # Aggregate master rows, active cohorts, funnel, and niche breakdown
        active_masters_count = 0
        accepting_masters_count = 0
        archived_masters_count = 0
        pro_active_count = 0
        trial_used_count = 0
        new_masters_period = 0
        new_masters_prev = 0
        active_7d_masters = 0
        active_30d_masters = 0
        masters_with_services = 0
        masters_with_bookings = 0

        niche_acc: dict[str, dict[str, Any]] = {
            key: {
                "key": key,
                "label": preset.label,
                "masters_count": 0,
                "active_masters": 0,
                "pro_count": 0,
                "bookings_total": 0,
                "completed_total": 0,
                "gmv_total": 0,
            }
            for key, preset in NICHE_PRESETS.items()
        }

        master_rows: list[dict[str, Any]] = []
        for m in masters_all:
            is_pro_now = _is_pro_active(m)
            svc_cnt = services_by_master.get(m.id, 0)
            cli_cnt = clients_by_master.get(m.id, 0)
            rev_cnt, rev_avg = reviews_by_master.get(m.id, (0, 0.0))
            ap = appts_by_master.get(
                m.id,
                {
                    "total_appts": 0,
                    "active_upcoming": 0,
                    "completed_appts": 0,
                    "cancelled_appts": 0,
                    "gmv_total": 0,
                    "period_appts": 0,
                    "period_gmv": 0,
                    "last_appt_created_at": None,
                },
            )

            if m.is_archived:
                archived_masters_count += 1
            else:
                active_masters_count += 1
                if m.is_accepting_bookings:
                    accepting_masters_count += 1

            if is_pro_now:
                pro_active_count += 1
            if m.trial_used:
                trial_used_count += 1
            if svc_cnt > 0:
                masters_with_services += 1
            if ap["total_appts"] > 0:
                masters_with_bookings += 1

            m_created_dt = _parse_iso_safe(m.created_at)
            if m_created_dt is not None:
                c_date = m_created_dt.date()
                if period_start_date <= c_date <= today_date:
                    new_masters_period += 1
                    day_key = c_date.isoformat()
                    if day_key in daily_map:
                        daily_map[day_key]["new_masters"] += 1
                elif prev_start_date <= c_date < period_start_date:
                    new_masters_prev += 1

            last_act = ap["last_appt_created_at"] or m.created_at
            is_act_7d = (m.created_at >= active_7d_cutoff_iso) or (
                ap["last_appt_created_at"] is not None and ap["last_appt_created_at"] >= active_7d_cutoff_iso
            )
            is_act_30d = (m.created_at >= active_30d_cutoff_iso) or (
                ap["last_appt_created_at"] is not None and ap["last_appt_created_at"] >= active_30d_cutoff_iso
            )
            if is_act_7d and not m.is_archived:
                active_7d_masters += 1
            if is_act_30d and not m.is_archived:
                active_30d_masters += 1

            niche_key = m.niche if m.niche in niche_acc else "other"
            niche_label = NICHE_PRESETS[niche_key].label if niche_key in NICHE_PRESETS else m.niche
            nb = niche_acc[niche_key]
            nb["masters_count"] += 1
            if not m.is_archived:
                nb["active_masters"] += 1
            if is_pro_now:
                nb["pro_count"] += 1
            nb["bookings_total"] += ap["total_appts"]
            nb["completed_total"] += ap["completed_appts"]
            nb["gmv_total"] += ap["gmv_total"]

            master_rows.append(
                {
                    "id": m.id,
                    "tg_user_id": m.tg_user_id,
                    "slug": m.slug,
                    "display_name": m.display_name,
                    "business_title": m.business_title,
                    "niche": m.niche,
                    "niche_label": niche_label,
                    "timezone": m.timezone,
                    "plan": "pro" if is_pro_now else "free",
                    "is_pro": is_pro_now,
                    "pro_until": m.pro_until,
                    "trial_used": m.trial_used,
                    "is_accepting_bookings": m.is_accepting_bookings,
                    "is_archived": m.is_archived,
                    "is_banned": m.is_banned,
                    "ban_reason": m.ban_reason,
                    "services_count": svc_cnt,
                    "clients_count": cli_cnt,
                    "bookings_total": ap["total_appts"],
                    "active_upcoming": ap["active_upcoming"],
                    "completed_total": ap["completed_appts"],
                    "cancelled_total": ap["cancelled_appts"],
                    "bookings_period": ap["period_appts"],
                    "gmv_total": ap["gmv_total"],
                    "gmv_period": ap["period_gmv"],
                    "rating_avg": round(rev_avg, 2) if rev_cnt > 0 else None,
                    "reviews_count": rev_cnt,
                    "last_activity_at": last_act,
                    "created_at": m.created_at,
                }
            )

        master_rows.sort(
            key=lambda x: (x["gmv_period"], x["bookings_period"], x["gmv_total"], x["bookings_total"]),
            reverse=True,
        )

        total_masters = len(masters_all)
        pro_conversion_pct = round((pro_active_count / active_masters_count) * 100, 1) if active_masters_count > 0 else 0.0
        cancellation_rate_pct = (
            round(((cancelled_bookings + no_show_bookings) / total_bookings) * 100, 1) if total_bookings > 0 else 0.0
        )

        def _delta_pct(curr: int, prev: int) -> float | None:
            if prev <= 0:
                return 100.0 if curr > 0 else 0.0
            return round(((curr - prev) / prev) * 100, 1)

        niche_breakdown = []
        for nb in niche_acc.values():
            nb["share_pct"] = round((nb["masters_count"] / total_masters) * 100, 1) if total_masters > 0 else 0.0
            niche_breakdown.append(nb)
        niche_breakdown.sort(key=lambda x: (x["masters_count"], x["gmv_total"]), reverse=True)

        funnel = [
            {"key": "registered", "label": "Регистрация мастера", "count": total_masters},
            {"key": "active_cabinet", "label": "Активный профиль", "count": active_masters_count},
            {"key": "with_services", "label": "Добавил услуги", "count": masters_with_services},
            {"key": "with_bookings", "label": "Есть записи", "count": masters_with_bookings},
            {"key": "pro_active", "label": "Тариф Pro сейчас", "count": pro_active_count},
        ]

        open_reports = await self.list_reports(status="open", limit=30)
        recent_mod_events = await self.list_moderation_events(limit=30)
        banned_masters_count = sum(1 for m in masters_all if m.is_banned)
        mod_cnt_cur = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM moderation_events WHERE action = 'blocked' AND created_at >= ?",
            (period_start_iso,),
        )
        mod_cnt_row = await mod_cnt_cur.fetchone()
        blocked_events_period = int(mod_cnt_row["cnt"] or 0) if mod_cnt_row else 0

        src_cur = await self.conn.execute(
            """
            SELECT COALESCE(NULLIF(acquisition_source, ''), 'organic') AS src, COUNT(*) AS cnt
            FROM masters
            GROUP BY src
            ORDER BY cnt DESC
            """
        )
        acquisition_sources = [
            {"source": str(r["src"]), "count": int(r["cnt"] or 0)}
            for r in await src_cur.fetchall()
        ]

        return {
            "generated_at": now_iso,
            "days": days,
            "kpis": {
                "total_masters": total_masters,
                "active_masters": active_masters_count,
                "accepting_masters": accepting_masters_count,
                "archived_masters": archived_masters_count,
                "banned_masters_count": banned_masters_count,
                "open_reports_count": len(open_reports),
                "blocked_events_period": blocked_events_period,
                "active_7d_masters": active_7d_masters,
                "active_30d_masters": active_30d_masters,
                "new_masters_period": new_masters_period,
                "new_masters_delta_pct": _delta_pct(new_masters_period, new_masters_prev),
                "pro_active": pro_active_count,
                "paid_pro_masters": len(paid_pro_master_ids),
                "trial_used_count": trial_used_count,
                "pro_conversion_pct": pro_conversion_pct,
                "total_client_records": total_client_records,
                "unique_tg_clients": unique_tg_clients,
                "total_bookings": total_bookings,
                "completed_bookings": completed_bookings,
                "cancelled_bookings": cancelled_bookings,
                "no_show_bookings": no_show_bookings,
                "cancellation_rate_pct": cancellation_rate_pct,
                "bookings_period": bookings_period,
                "bookings_delta_pct": _delta_pct(bookings_period, bookings_prev),
                "completed_period": completed_period,
                "gmv_total": gmv_total,
                "gmv_period": gmv_period,
                "gmv_delta_pct": _delta_pct(gmv_period, gmv_prev),
                "avg_ticket": avg_ticket,
                "stars_total": stars_total,
                "stars_period": stars_period,
                "avg_rating": avg_platform_rating,
                "total_reviews": total_reviews,
            },
            "daily_series": list(daily_map.values()),
            "niche_breakdown": niche_breakdown,
            "acquisition_sources": acquisition_sources,
            "funnel": funnel,
            "masters": master_rows,
            "recent_payments": recent_payments,
            "recent_appointments": recent_appointments,
            "moderation": {
                "open_reports_count": len(open_reports),
                "banned_masters_count": banned_masters_count,
                "blocked_events_period": blocked_events_period,
                "open_reports": open_reports,
                "recent_events": recent_mod_events,
            },
        }

    # ------------------------------------------------------------------
    # Moderation, Bans, Reviews & Reports
    # ------------------------------------------------------------------

    async def log_moderation_event(
        self,
        tg_user_id: int,
        *,
        master_id: int | None = None,
        source: str,
        field_name: str = "",
        category: str,
        snippet: str = "",
        action: str = "blocked",
    ) -> int:
        now_iso = format_utc(utc_now())
        cur = await self.conn.execute(
            """
            INSERT INTO moderation_events (tg_user_id, master_id, source, field_name, category, snippet, action, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tg_user_id, master_id, source[:40], field_name[:40], category[:40], snippet[:160], action[:32], now_iso),
        )
        await self.conn.commit()
        return int(cur.lastrowid)

    async def set_master_ban(self, master_id: int, *, banned: bool, reason: str = "") -> Master | None:
        existing = await self.get_master_by_id(master_id)
        if existing is None:
            return None
        now_iso = format_utc(utc_now())
        if banned:
            await self.conn.execute(
                """
                UPDATE masters
                SET is_banned = 1, ban_reason = ?, banned_at = ?, is_accepting_bookings = 0
                WHERE id = ?
                """,
                (reason.strip()[:240], now_iso, master_id),
            )
        else:
            await self.conn.execute(
                """
                UPDATE masters
                SET is_banned = 0, ban_reason = '', banned_at = NULL, is_accepting_bookings = 1
                WHERE id = ?
                """,
                (master_id,),
            )
        await self.conn.commit()
        return await self.get_master_by_id(master_id)

    async def get_review_by_id(self, review_id: int) -> Review | None:
        cur = await self.conn.execute(
            """
            SELECT r.*, c.name AS client_name, a.service_name AS service_name
            FROM reviews r
            INNER JOIN clients c ON c.id = r.client_id
            INNER JOIN appointments a ON a.id = r.appointment_id
            WHERE r.id = ?
            """,
            (review_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        return Review(
            id=int(row["id"]),
            master_id=int(row["master_id"]),
            client_id=int(row["client_id"]),
            appointment_id=int(row["appointment_id"]),
            client_name=str(row["client_name"]),
            service_name=str(row["service_name"]),
            rating=int(row["rating"]),
            comment=str(row["comment"] or ""),
            created_at=str(row["created_at"]),
        )

    async def delete_review(self, review_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def create_report(
        self,
        *,
        reporter_tg_user_id: int,
        target_type: str,
        target_id: int,
        master_id: int | None,
        reason: str,
        details: str = "",
    ) -> tuple[bool, str, int | None]:
        cur = await self.conn.execute(
            """
            SELECT id FROM reports
            WHERE reporter_tg_user_id = ? AND target_type = ? AND target_id = ? AND status = 'open'
            """,
            (reporter_tg_user_id, target_type, target_id),
        )
        if await cur.fetchone() is not None:
            return False, "Вы уже отправили жалобу — она находится на проверке", None

        now_iso = format_utc(utc_now())
        ins = await self.conn.execute(
            """
            INSERT INTO reports (reporter_tg_user_id, target_type, target_id, master_id, reason, details, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (reporter_tg_user_id, target_type, target_id, master_id, reason[:32], details[:300], now_iso),
        )
        await self.conn.commit()
        return True, "", int(ins.lastrowid)

    async def get_report(self, report_id: int) -> dict[str, object] | None:
        cur = await self.conn.execute(
            """
            SELECT
                rp.*,
                m.display_name AS master_name, m.business_title AS master_business_title,
                m.slug AS master_slug, m.tg_user_id AS master_tg_user_id,
                rv.rating AS review_rating, rv.comment AS review_comment
            FROM reports rp
            LEFT JOIN masters m ON m.id = rp.master_id
            LEFT JOIN reviews rv ON rp.target_type = 'review' AND rv.id = rp.target_id
            WHERE rp.id = ?
            """,
            (report_id,),
        )
        r = await cur.fetchone()
        if r is None:
            return None
        return {
            "id": int(r["id"]),
            "reporter_tg_user_id": int(r["reporter_tg_user_id"]),
            "target_type": str(r["target_type"]),
            "target_id": int(r["target_id"]),
            "master_id": int(r["master_id"]) if r["master_id"] is not None else None,
            "master_name": str(r["master_name"] or ""),
            "master_business_title": str(r["master_business_title"] or ""),
            "master_slug": str(r["master_slug"] or ""),
            "master_tg_user_id": int(r["master_tg_user_id"]) if r["master_tg_user_id"] is not None else None,
            "review_rating": int(r["review_rating"]) if r["review_rating"] is not None else None,
            "review_comment": str(r["review_comment"] or ""),
            "reason": str(r["reason"]),
            "details": str(r["details"] or ""),
            "status": str(r["status"]),
            "resolved_by": str(r["resolved_by"] or ""),
            "created_at": str(r["created_at"]),
            "resolved_at": r["resolved_at"],
        }

    async def list_reports(self, *, status: str | None = "open", limit: int = 30) -> list[dict[str, object]]:
        where = "WHERE rp.status = ?" if status else ""
        params: list[object] = [status, limit] if status else [limit]
        cur = await self.conn.execute(
            f"""
            SELECT
                rp.*,
                m.display_name AS master_name, m.business_title AS master_business_title,
                m.slug AS master_slug, m.tg_user_id AS master_tg_user_id,
                rv.rating AS review_rating, rv.comment AS review_comment
            FROM reports rp
            LEFT JOIN masters m ON m.id = rp.master_id
            LEFT JOIN reviews rv ON rp.target_type = 'review' AND rv.id = rp.target_id
            {where}
            ORDER BY rp.created_at DESC
            LIMIT ?
            """,
            params,
        )
        rows = await cur.fetchall()
        return [
            {
                "id": int(r["id"]),
                "reporter_tg_user_id": int(r["reporter_tg_user_id"]),
                "target_type": str(r["target_type"]),
                "target_id": int(r["target_id"]),
                "master_id": int(r["master_id"]) if r["master_id"] is not None else None,
                "master_name": str(r["master_name"] or "Удалённый мастер"),
                "master_business_title": str(r["master_business_title"] or ""),
                "master_slug": str(r["master_slug"] or ""),
                "review_rating": int(r["review_rating"]) if r["review_rating"] is not None else None,
                "review_comment": str(r["review_comment"] or ""),
                "reason": str(r["reason"]),
                "details": str(r["details"] or ""),
                "status": str(r["status"]),
                "resolved_by": str(r["resolved_by"] or ""),
                "created_at": str(r["created_at"]),
                "resolved_at": r["resolved_at"],
            }
            for r in rows
        ]

    async def resolve_report(self, report_id: int, *, status: str, resolved_by: str) -> bool:
        now_iso = format_utc(utc_now())
        cur = await self.conn.execute(
            """
            UPDATE reports
            SET status = ?, resolved_by = ?, resolved_at = ?
            WHERE id = ?
            """,
            (status, resolved_by[:64], now_iso, report_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_moderation_events(self, *, limit: int = 30) -> list[dict[str, object]]:
        cur = await self.conn.execute(
            """
            SELECT e.*, m.display_name AS master_name, m.slug AS master_slug
            FROM moderation_events e
            LEFT JOIN masters m ON m.id = e.master_id
            ORDER BY e.created_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
        return [
            {
                "id": int(r["id"]),
                "tg_user_id": int(r["tg_user_id"]),
                "master_id": int(r["master_id"]) if r["master_id"] is not None else None,
                "master_name": str(r["master_name"] or ""),
                "master_slug": str(r["master_slug"] or ""),
                "source": str(r["source"]),
                "field_name": str(r["field_name"] or ""),
                "category": str(r["category"]),
                "snippet": str(r["snippet"] or ""),
                "action": str(r["action"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
