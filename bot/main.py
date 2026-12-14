"""Application entrypoint: wires database, DI middleware, routers, scheduler, and Mini App server."""

from __future__ import annotations

import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from aiohttp import web

from bot.config import Settings, get_settings
from bot.db.database import Database
from bot.db.repository import CRMRepository
from bot.handlers import (
    billing,
    client_booking,
    master_analytics,
    master_bookings,
    master_broadcast,
    master_clients,
    master_menu,
    master_schedule,
    master_services,
    start,
)
from bot.middlewares.di import DIMiddleware
from bot.services.freemium import PlanGuard
from bot.services.scheduler import ReminderScheduler
from bot.web.api import create_web_app

logger = logging.getLogger(__name__)


def build_dispatcher(*, repo: CRMRepository, settings: Settings, plan_guard: PlanGuard) -> Dispatcher:
    """Create and configure Dispatcher with middleware and all routers."""
    dp = Dispatcher(storage=MemoryStorage())
    di = DIMiddleware(repo=repo, settings=settings, plan_guard=plan_guard)
    dp.update.outer_middleware(di)

    dp.include_routers(
        start.router,
        billing.router,
        master_menu.router,
        master_services.router,
        master_schedule.router,
        master_bookings.router,
        master_clients.router,
        master_analytics.router,
        master_broadcast.router,
        client_booking.router,
    )
    return dp


async def run_bot() -> None:
    """Initialize DB, start Mini App HTTP server + scheduler, and begin long-polling."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    settings = get_settings()
    if not settings.bot_token or "YOUR_BOT_TOKEN" in settings.bot_token:
        raise RuntimeError("Укажите корректный BOT_TOKEN в файле .env")

    db = Database(settings.db_path)
    await db.connect()
    repo = CRMRepository(db.conn)
    plan_guard = PlanGuard(repo=repo, settings=settings)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = build_dispatcher(repo=repo, settings=settings, plan_guard=plan_guard)
    scheduler = ReminderScheduler(
        bot=bot,
        repo=repo,
        plan_guard=plan_guard,
        poll_seconds=settings.reminder_poll_seconds,
    )

    web_app = create_web_app(repo=repo, settings=settings, plan_guard=plan_guard, bot=bot)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, settings.webapp_host, settings.webapp_port)
    await site.start()
    logger.info("Mini App server listening on http://%s:%s", settings.webapp_host, settings.webapp_port)

    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Запуск / Главный экран"),
                BotCommand(command="menu", description="Кабинет мастера / Мои записи"),
                BotCommand(command="link", description="Моя ссылка и QR-код для записи"),
                BotCommand(command="pro", description="Тариф Free / Pro и подписка"),
                BotCommand(command="cancel", description="Отменить текущее действие"),
            ]
        )
        try:
            await bot.set_my_short_description(
                short_description=(
                    "Ритм — онлайн-запись 24/7 и личная мини-CRM в Telegram для мастеров, репетиторов и их клиентов."
                )
            )
            await bot.set_my_description(
                description=(
                    "Ритм наводит порядок в расписании и записях прямо в Telegram — без таблиц, сайтов и лишних звонков.\n\n"
                    "Специалистам:\n"
                    "• Календарь, свободные окна и личная ссылка для записи\n"
                    "• Карточки клиентов с историей визитов и выручкой\n"
                    "• Автоматические напоминания клиентам до визита\n"
                    "• Простая смена сферы или пауза без потери базы\n\n"
                    "Клиентам:\n"
                    "• Поиск мастера по направлению и отзывам\n"
                    "• Запись за 30 секунд без паролей и звонков\n"
                    "• Перенос и отмена в один клик\n\n"
                    "Нажмите «Запустить», чтобы открыть приложение."
                )
            )
        except Exception as exc:
            logger.warning("Failed to update Telegram bot descriptions: %s", exc)
        if settings.webapp_url.startswith("https://"):
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Открыть Ритм",
                    web_app=WebAppInfo(url=settings.webapp_url),
                )
            )
            logger.info("Configured Telegram MenuButtonWebApp: %s", settings.webapp_url)
        else:
            logger.warning(
                "WEBAPP_URL / RAILWAY_PUBLIC_DOMAIN не заданы — Mini App кнопки отключены (включите Generate Domain в Railway)"
            )

        scheduler.start()
        logger.info("Ритм bot started")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await scheduler.stop()
        await runner.cleanup()
        await db.close()
        await bot.session.close()


def main() -> None:
    asyncio.run(run_bot())


if __name__ == "__main__":
    main()
