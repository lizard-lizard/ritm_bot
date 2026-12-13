"""Standalone local Mini App preview server (DEMO_MODE=true, no BOT_TOKEN needed)."""

from __future__ import annotations

import asyncio
import logging
from aiohttp import web

from bot.config import get_settings
from bot.db.database import Database
from bot.db.repository import CRMRepository
from bot.services.freemium import PlanGuard
from bot.web.api import create_web_app
from bot.web.demo_seed import seed_demo_data

logger = logging.getLogger(__name__)


async def run_web_only() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    base_settings = get_settings()
    settings = base_settings.model_copy(
        update={
            "demo_mode": True,
            "db_path": "data/demo_crm.db" if base_settings.db_path == "data/crm.db" else base_settings.db_path,
        }
    )

    db = Database(settings.db_path)
    await db.connect()
    repo = CRMRepository(db.conn)
    plan_guard = PlanGuard(repo=repo, settings=settings)
    await seed_demo_data(repo, plan_guard)

    app = create_web_app(repo=repo, settings=settings, plan_guard=plan_guard, bot=None)
    runner = web.AppRunner(app)
    await runner.setup()
    host = "127.0.0.1" if settings.webapp_host == "0.0.0.0" else settings.webapp_host
    site = web.TCPSite(runner, host, settings.webapp_port)
    await site.start()

    url = f"http://{host}:{settings.webapp_port}"
    logger.info("Ритм Mini App Demo Server running at %s", url)
    print(f"\n  Ритм Mini App Demo ready: {url}\n")

    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await runner.cleanup()
        await db.close()


def main() -> None:
    asyncio.run(run_web_only())


if __name__ == "__main__":
    main()
