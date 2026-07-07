from __future__ import annotations

import asyncio
import logging
import socket
from contextlib import suppress
from pathlib import Path

from aiogram import Bot
from aiogram.types import FSInputFile
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from bot.config import Settings

logger = logging.getLogger(__name__)

EVENT_GROUP = "telegram-bot"
EVENT_CONSUMER = f"bot-{socket.gethostname()}"


async def ensure_group(redis: Redis, stream: str, group: str) -> None:
    try:
        await redis.xgroup_create(stream, group, id="0-0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _safe_storage_path(settings: Settings, raw_path: str) -> Path:
    root = settings.storage_root.resolve()
    path = Path(raw_path).resolve()
    path.relative_to(root)
    return path


async def _send_event(
    bot: Bot,
    redis: Redis,
    settings: Settings,
    event_id: str,
    fields: dict[str, str],
) -> None:
    event_type = fields.get("event", "")
    chat_id = int(fields["telegram_chat_id"])
    job_id = fields.get("job_id", "unknown")

    if event_type == "job_started":
        job_type = await redis.hget(f"dialogue:job:{job_id}", "job_type") or "dialogue"
        if job_type == "text":
            msg_text = f"▶️ Задача #{job_id} (генерация текста) запущена."
        else:
            msg_text = f"▶️ Задача #{job_id} запущена.\nСцен: {fields.get('total_scenes', '?')}."
        await bot.send_message(chat_id, msg_text)
        return

    if event_type == "scene_ready":
        scene_index = fields["scene_index"]
        total_scenes = fields["total_scenes"]
        delivered_key = f"dialogue:job:{job_id}:delivered_scenes"

        if await redis.sismember(delivered_key, scene_index):
            return

        path = _safe_storage_path(settings, fields["file_path"])

        if not path.exists():
            raise FileNotFoundError(f"Не найден готовый аудиофайл: {path}")

        job_type = await redis.hget(f"dialogue:job:{job_id}", "job_type") or "dialogue"
        if job_type == "text":
            caption = "✅ Аудиофайл успешно сгенерирован!"
        else:
            caption = f"📤 Сцена {scene_index} из {total_scenes} готова. Отправляю..."

        # Отправляем по мере готовности (не накапливаем)
        await bot.send_document(
            chat_id,
            FSInputFile(path),
            caption=caption,
        )
        await redis.sadd(delivered_key, scene_index)
        # Небольшая пауза между отправками, чтобы не спамить Telegram
        await asyncio.sleep(0.1)
        return

    if event_type == "job_completed":
        job_type = await redis.hget(f"dialogue:job:{job_id}", "job_type") or "dialogue"
        if job_type == "text":
            msg_text = f"✅ Задача #{job_id} завершена."
        else:
            msg_text = f"✅ Задача #{job_id} завершена.\nГотово сцен: {fields.get('total_scenes', '?')}."
        await bot.send_message(chat_id, msg_text)
        return

    if event_type == "job_cancelled":
        await bot.send_message(chat_id, f"⛔ Задача #{job_id} отменена.")
        return

    if event_type == "job_failed":
        await bot.send_message(
            chat_id,
            f"❌ Задача #{job_id} завершилась ошибкой.\n"
            f"{fields.get('error', 'Неизвестная ошибка')}",
        )
        return

    logger.warning("Неизвестный тип события %s: %s", event_type, fields)


async def _read_new_events(
    redis: Redis,
    settings: Settings,
) -> list[tuple[str, dict[str, str]]]:
    result = await redis.xreadgroup(
        groupname=EVENT_GROUP,
        consumername=EVENT_CONSUMER,
        streams={settings.events_stream: ">"},
        count=10,
        block=5000,
    )

    if not result:
        return []

    return result[0][1]


async def _claim_pending_events(
    redis: Redis,
    settings: Settings,
) -> list[tuple[str, dict[str, str]]]:
    result = await redis.xautoclaim(
        settings.events_stream,
        EVENT_GROUP,
        EVENT_CONSUMER,
        min_idle_time=60_000,
        start_id="0-0",
        count=10,
    )

    if not result:
        return []

    return result[1]


async def listen_for_worker_events(
    bot: Bot,
    redis: Redis,
    settings: Settings,
) -> None:
    await ensure_group(redis, settings.events_stream, EVENT_GROUP)
    logger.info("Слушатель событий worker-а запущен.")

    while True:
        messages = await _read_new_events(redis, settings)

        if not messages:
            messages = await _claim_pending_events(redis, settings)

        for event_id, fields in messages:
            try:
                await _send_event(bot, redis, settings, event_id, fields)
                await redis.xack(settings.events_stream, EVENT_GROUP, event_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Не удалось обработать событие %s", event_id)
                await asyncio.sleep(3)


async def cancel_listener(task: asyncio.Task[None]) -> None:
    task.cancel()

    with suppress(asyncio.CancelledError):
        await task
