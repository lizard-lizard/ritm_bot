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
    Master,
    PaymentEvent,
    Review,
    Service,
    WorkingHours,
)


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
    ) -> Master:
        """Create a new master (or reactivate an archived one) with default schedule and starter services."""
        existing = await self.get_master_by_tg_id(tg_user_id, include_archived=True)
        preset = NICHE_PRESETS.get(niche, NICHE_PRESETS["other"])
        resolved_title = business_title.strip() or preset.default_title
        resolved_bio = bio.strip() if bio.strip() else preset.default_bio

        if existing is not None:
            if not existing.is_archived:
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

        cur = await self.conn.execute(
            """
            INSERT INTO masters (
                tg_user_id, slug, display_name, business_title, niche, bio,
                timezone, slot_step_min, buffer_min, auto_confirm, cancel_limit_hours,
                plan, pro_until, trial_used, morning_digest_hour, last_digest_date,
                is_accepting_bookings, is_archived, archived_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 30, 15, 1, 3, 'free', NULL, 0, 8, NULL, 1, 0, NULL, ?)
            """,
            (tg_user_id, slug, display_name.strip(), resolved_title, niche, resolved_bio, timezone_name, now_iso),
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
        if existing is None or not existing.is_archived:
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
            WHERE m.is_archived = 0 AND m.is_accepting_bookings = 1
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
