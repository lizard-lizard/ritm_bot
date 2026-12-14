"""Async SQLite connection and schema initialization."""

from __future__ import annotations

from pathlib import Path
import secrets
import aiosqlite


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS masters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_user_id INTEGER NOT NULL UNIQUE,
    slug TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    business_title TEXT NOT NULL,
    niche TEXT NOT NULL DEFAULT 'other',
    bio TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT 'Europe/Moscow',
    slot_step_min INTEGER NOT NULL DEFAULT 30,
    buffer_min INTEGER NOT NULL DEFAULT 15,
    auto_confirm INTEGER NOT NULL DEFAULT 1,
    cancel_limit_hours INTEGER NOT NULL DEFAULT 3,
    plan TEXT NOT NULL DEFAULT 'free',
    pro_until TEXT NULL,
    trial_used INTEGER NOT NULL DEFAULT 0,
    morning_digest_hour INTEGER NOT NULL DEFAULT 8,
    last_digest_date TEXT NULL,
    is_accepting_bookings INTEGER NOT NULL DEFAULT 1,
    is_archived INTEGER NOT NULL DEFAULT 0,
    archived_at TEXT NULL,
    is_banned INTEGER NOT NULL DEFAULT 0,
    ban_reason TEXT NOT NULL DEFAULT '',
    banned_at TEXT NULL,
    calendar_token TEXT NOT NULL DEFAULT '',
    external_ics_url TEXT NOT NULL DEFAULT '',
    external_ics_synced_at TEXT NULL,
    external_ics_error TEXT NOT NULL DEFAULT '',
    acquisition_source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    duration_min INTEGER NOT NULL,
    price INTEGER NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS working_hours (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
    is_working INTEGER NOT NULL DEFAULT 1,
    start_time TEXT NOT NULL DEFAULT '10:00',
    end_time TEXT NOT NULL DEFAULT '20:00',
    break_start TEXT NULL,
    break_end TEXT NULL,
    UNIQUE(master_id, weekday)
);

CREATE TABLE IF NOT EXISTS blocked_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    block_date TEXT NOT NULL,
    start_time TEXT NULL,
    end_time TEXT NULL,
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    tg_user_id INTEGER NULL,
    tg_username TEXT NULL,
    name TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(master_id, tg_user_id)
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE RESTRICT,
    service_name TEXT NOT NULL,
    price INTEGER NOT NULL,
    duration_min INTEGER NOT NULL,
    start_utc TEXT NOT NULL,
    end_utc TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed',
    payment_method TEXT NULL,
    paid_amount INTEGER NULL,
    client_comment TEXT NOT NULL DEFAULT '',
    master_note TEXT NOT NULL DEFAULT '',
    reminded_24h INTEGER NOT NULL DEFAULT 0,
    reminded_2h INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL,
    days_granted INTEGER NOT NULL,
    payload TEXT NOT NULL DEFAULT '',
    telegram_charge_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS promo_redemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    days_granted INTEGER NOT NULL,
    redeemed_at TEXT NOT NULL,
    UNIQUE(master_id, code)
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    appointment_id INTEGER NOT NULL UNIQUE REFERENCES appointments(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_services_master ON services(master_id, is_active);
CREATE INDEX IF NOT EXISTS idx_blocked_master_date ON blocked_slots(master_id, block_date);
CREATE INDEX IF NOT EXISTS idx_clients_master ON clients(master_id);
CREATE INDEX IF NOT EXISTS idx_clients_tg ON clients(tg_user_id);
CREATE INDEX IF NOT EXISTS idx_appointments_master_start ON appointments(master_id, start_utc);
CREATE INDEX IF NOT EXISTS idx_appointments_status_start ON appointments(status, start_utc);
CREATE INDEX IF NOT EXISTS idx_appointments_client ON appointments(client_id, start_utc);
CREATE INDEX IF NOT EXISTS idx_reviews_master ON reviews(master_id, created_at);

CREATE TABLE IF NOT EXISTS moderation_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_user_id INTEGER NOT NULL,
    master_id INTEGER NULL REFERENCES masters(id) ON DELETE SET NULL,
    source TEXT NOT NULL,
    field_name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    snippet TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT 'blocked',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reporter_tg_user_id INTEGER NOT NULL,
    target_type TEXT NOT NULL,
    target_id INTEGER NOT NULL,
    master_id INTEGER NULL REFERENCES masters(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    resolved_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_mod_events_created ON moderation_events(created_at);
CREATE INDEX IF NOT EXISTS idx_reports_status ON reports(status, created_at);

CREATE TABLE IF NOT EXISTS external_calendar_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
    uid TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    start_utc TEXT NOT NULL,
    end_utc TEXT NOT NULL,
    is_all_day INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_ext_cal_master_time ON external_calendar_events(master_id, start_utc, end_utc);
"""


class Database:
    """Manages an async SQLite connection for the application lifecycle."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        return self._conn

    async def connect(self) -> None:
        """Open connection, configure pragmas, and initialize schema."""
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        await self._ensure_migrations()
        await self._conn.commit()

    async def _ensure_migrations(self) -> None:
        """Apply idempotent column migrations for pre-existing SQLite databases."""
        assert self._conn is not None
        cur = await self._conn.execute("PRAGMA table_info(masters)")
        existing_cols = {str(row["name"]) for row in await cur.fetchall()}
        migrations = (
            ("is_accepting_bookings", "INTEGER NOT NULL DEFAULT 1"),
            ("is_archived", "INTEGER NOT NULL DEFAULT 0"),
            ("archived_at", "TEXT NULL"),
            ("is_banned", "INTEGER NOT NULL DEFAULT 0"),
            ("ban_reason", "TEXT NOT NULL DEFAULT ''"),
            ("banned_at", "TEXT NULL"),
            ("calendar_token", "TEXT NOT NULL DEFAULT ''"),
            ("external_ics_url", "TEXT NOT NULL DEFAULT ''"),
            ("external_ics_synced_at", "TEXT NULL"),
            ("external_ics_error", "TEXT NOT NULL DEFAULT ''"),
            ("acquisition_source", "TEXT NOT NULL DEFAULT ''"),
        )
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                await self._conn.execute(f"ALTER TABLE masters ADD COLUMN {col_name} {col_def}")

        # Backfill secret calendar subscription tokens for existing masters
        cur_tok = await self._conn.execute(
            "SELECT id FROM masters WHERE calendar_token IS NULL OR calendar_token = ''"
        )
        rows = await cur_tok.fetchall()
        for row in rows:
            await self._conn.execute(
                "UPDATE masters SET calendar_token = ? WHERE id = ?",
                (secrets.token_urlsafe(24), int(row["id"])),
            )
        await self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_masters_calendar_token "
            "ON masters(calendar_token) WHERE calendar_token != ''"
        )

    async def close(self) -> None:
        """Close the SQLite connection if open."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
