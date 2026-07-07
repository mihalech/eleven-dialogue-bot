#!/usr/bin/env python3
"""Очистка зависших задач из очереди Redis."""

import asyncio
import os
import sys
from pathlib import Path

# Добавляем корень проекта в PATH
sys.path.insert(0, str(Path(__file__).parent.parent))

from redis.asyncio import Redis
from worker.config import get_settings


async def clear_all_queued_jobs() -> None:
    """Очищает все задачи со статусом queued."""
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)

    try:
        # Получаем все job_id из очереди
        job_ids = await redis.zrange(settings.queue_index, 0, -1)
        print(f"Найдено задач в очереди: {len(job_ids)}")

        for job_id in job_ids:
            key = f"dialogue:job:{job_id}"
            data = await redis.hgetall(key)
            status = data.get("status", "unknown")
            print(f"  - #{job_id}: статус={status}")

            if status == "queued":
                # Удаляем из очереди и хеша
                await redis.zrem(settings.queue_index, job_id)
                await redis.delete(key)
                print(f"    ❌ Задача #{job_id} удалена")

    finally:
        await redis.aclose()

    print("Готово.")


if __name__ == "__main__":
    asyncio.run(clear_all_queued_jobs())