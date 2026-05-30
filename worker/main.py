from __future__ import annotations

import logging
import socket
import time

from redis import Redis
from redis.exceptions import ResponseError

from worker.config import get_settings
from worker.processor import process_job

logger = logging.getLogger(__name__)

JOB_GROUP = "dialogue-workers"
JOB_CONSUMER = f"worker-{socket.gethostname()}"


def ensure_group(redis: Redis, stream: str, group: str) -> None:
    try:
        redis.xgroup_create(stream, group, id="0-0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def read_new_jobs(redis: Redis, stream: str) -> list[tuple[str, dict[str, str]]]:
    result = redis.xreadgroup(
        groupname=JOB_GROUP,
        consumername=JOB_CONSUMER,
        streams={stream: ">"},
        count=1,
        block=5000,
    )

    if not result:
        return []

    return result[0][1]


def claim_pending_jobs(redis: Redis, stream: str) -> list[tuple[str, dict[str, str]]]:
    result = redis.xautoclaim(
        stream,
        JOB_GROUP,
        JOB_CONSUMER,
        min_idle_time=60_000,
        start_id="0-0",
        count=1,
    )

    if not result:
        return []

    return result[1]


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    settings = get_settings()
    settings.workspaces_dir.mkdir(parents=True, exist_ok=True)

    redis = Redis.from_url(settings.redis_url, decode_responses=True)

    while True:
        try:
            redis.ping()
            break
        except Exception:
            logger.warning("Redis пока недоступен. Повтор через 3 секунды.")
            time.sleep(3)

    ensure_group(redis, settings.jobs_stream, JOB_GROUP)
    logger.info("Dialogue worker запущен.")

    while True:
        messages = read_new_jobs(redis, settings.jobs_stream)

        if not messages:
            messages = claim_pending_jobs(redis, settings.jobs_stream)

        for message_id, fields in messages:
            try:
                process_job(redis, settings, fields)
            except Exception:
                logger.exception(
                    "Необработанная ошибка worker-а для сообщения %s. "
                    "Сообщение оставлено pending для повторной обработки.",
                    message_id,
                )
                time.sleep(3)
            else:
                redis.xack(settings.jobs_stream, JOB_GROUP, message_id)


if __name__ == "__main__":
    main()
