"""Shared pytest fixtures for in-memory SQLite CRM testing."""

from __future__ import annotations

import pytest
import pytest_asyncio

from bot.config import Settings
from bot.db.database import Database
from bot.db.repository import CRMRepository
from bot.services.freemium import PlanGuard


@pytest.fixture
def settings() -> Settings:
    return Settings(
        BOT_TOKEN="123:test",
        DB_PATH=":memory:",
        ADMIN_IDS="999",
        PRO_PRICE_STARS=150,
        PRO_PRICE_RUB=299,
        PRO_DURATION_DAYS=30,
        TRIAL_DAYS=14,
        PROMO_CODES="STARTPRO:30,DEMO7:7",
    )


@pytest_asyncio.fixture
async def db():
    database = Database(":memory:")
    await database.connect()
    yield database
    await database.close()


@pytest.fixture
def repo(db: Database) -> CRMRepository:
    return CRMRepository(db.conn)


@pytest.fixture
def plan_guard(repo: CRMRepository, settings: Settings) -> PlanGuard:
    return PlanGuard(repo=repo, settings=settings)
