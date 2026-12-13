"""Dependency injection middleware for repository, settings, and plan_guard."""

from __future__ import annotations

from typing import Any, Awaitable, Callable
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from bot.config import Settings
from bot.db.repository import CRMRepository
from bot.services.freemium import PlanGuard


class DIMiddleware(BaseMiddleware):
    """Inject repo, settings, and plan_guard into every handler call."""

    def __init__(self, repo: CRMRepository, settings: Settings, plan_guard: PlanGuard) -> None:
        self.repo = repo
        self.settings = settings
        self.plan_guard = plan_guard

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["repo"] = self.repo
        data["settings"] = self.settings
        data["plan_guard"] = self.plan_guard
        return await handler(event, data)
