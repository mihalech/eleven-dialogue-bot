from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.redis import RedisStorage
from redis.asyncio import Redis

from bot.config import get_settings
from bot.handlers import build_router
from bot.middleware import AllowedUsersMiddleware
from bot.services.event_listener import cancel_listener, listen_for_worker_events


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    settings = get_settings()

    if not settings.allowed_user_ids:
        raise RuntimeError("ALLOWED_USER_IDS пуст. Укажи Telegram ID разрешённых пользователей в .env.")

    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.workspaces_dir.mkdir(parents=True, exist_ok=True)

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    await redis.ping()

    storage = RedisStorage(redis=redis)
    bot = Bot(settings.bot_token.get_secret_value())
    dp = Dispatcher(storage=storage)

    router = build_router()
    router.message.outer_middleware(AllowedUsersMiddleware(settings))
    dp.include_router(router)

    listener = asyncio.create_task(
        listen_for_worker_events(bot, redis, settings),
        name="dialogue-event-listener",
    )

    try:
        await dp.start_polling(
            bot,
            settings=settings,
            redis=redis,
        )
    finally:
        await cancel_listener(listener)
        await storage.close()
        await redis.aclose()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
