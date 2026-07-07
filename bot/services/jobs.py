from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from bot.services.files import remove_directory

from redis.asyncio import Redis

from bot.config import Settings


@dataclass(frozen=True)
class EnqueuedJob:
    job_id: str
    workspace: Path
    queue_position: int


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def job_key(job_id: str) -> str:
    return f"dialogue:job:{job_id}"


def last_job_key(user_id: int) -> str:
    return f"dialogue:user:{user_id}:last_job"


async def enqueue_job(
    redis: Redis,
    settings: Settings,
    *,
    upload_workspace: Path,
    telegram_user_id: int,
    telegram_chat_id: int,
    total_scenes: int,
    total_replicas: int,
    total_chars: int,
) -> EnqueuedJob:
    job_id = uuid.uuid4().hex[:12]
    workspace = settings.workspaces_dir / job_id
    input_dir = workspace / "input"
    audio_dir = workspace / "audio"

    input_dir.mkdir(parents=True, exist_ok=False)
    audio_dir.mkdir(parents=True, exist_ok=False)

    shutil.move(str(upload_workspace / "input" / "voice.json"), str(input_dir / "voice.json"))
    shutil.move(str(upload_workspace / "input" / "dialogue.txt"), str(input_dir / "dialogue.txt"))
    shutil.rmtree(upload_workspace, ignore_errors=True)

    created_at = utc_now_iso()
    created_score = time.time()

    mapping = {
        "job_id": job_id,
        "telegram_user_id": str(telegram_user_id),
        "telegram_chat_id": str(telegram_chat_id),
        "workspace": str(workspace),
        "status": "queued",
        "total_scenes": str(total_scenes),
        "completed_scenes": "0",
        "total_replicas": str(total_replicas),
        "total_chars": str(total_chars),
        "created_at": created_at,
        "started_at": "",
        "finished_at": "",
        "error": "",
    }

    await redis.hset(job_key(job_id), mapping=mapping)
    await redis.set(last_job_key(telegram_user_id), job_id)
    await redis.zadd(settings.queue_index, {job_id: created_score})
    await redis.xadd(
        settings.jobs_stream,
        {
            "job_id": job_id,
            "telegram_user_id": str(telegram_user_id),
            "telegram_chat_id": str(telegram_chat_id),
            "workspace": str(workspace),
            "created_at": created_at,
        },
        maxlen=10_000,
        approximate=True,
    )

    rank = await redis.zrank(settings.queue_index, job_id)
    queue_position = int(rank) + 1 if rank is not None else 1

    return EnqueuedJob(
        job_id=job_id,
        workspace=workspace,
        queue_position=queue_position,
    )


async def enqueue_text_job(
    redis: Redis,
    settings: Settings,
    *,
    upload_workspace: Path,
    telegram_user_id: int,
    telegram_chat_id: int,
    voice_id: str,
    total_chars: int,
) -> EnqueuedJob:
    job_id = uuid.uuid4().hex[:12]
    workspace = settings.workspaces_dir / job_id
    input_dir = workspace / "input"
    audio_dir = workspace / "audio"

    input_dir.mkdir(parents=True, exist_ok=False)
    audio_dir.mkdir(parents=True, exist_ok=False)

    shutil.move(str(upload_workspace / "input" / "text.txt"), str(input_dir / "text.txt"))
    shutil.rmtree(upload_workspace, ignore_errors=True)

    created_at = utc_now_iso()
    created_score = time.time()

    mapping = {
        "job_id": job_id,
        "job_type": "text",
        "voice_id": voice_id,
        "telegram_user_id": str(telegram_user_id),
        "telegram_chat_id": str(telegram_chat_id),
        "workspace": str(workspace),
        "status": "queued",
        "total_scenes": "1",
        "completed_scenes": "0",
        "total_replicas": "1",
        "total_chars": str(total_chars),
        "created_at": created_at,
        "started_at": "",
        "finished_at": "",
        "error": "",
    }

    await redis.hset(job_key(job_id), mapping=mapping)
    await redis.set(last_job_key(telegram_user_id), job_id)
    await redis.zadd(settings.queue_index, {job_id: created_score})
    await redis.xadd(
        settings.jobs_stream,
        {
            "job_id": job_id,
            "telegram_user_id": str(telegram_user_id),
            "telegram_chat_id": str(telegram_chat_id),
            "workspace": str(workspace),
            "created_at": created_at,
        },
        maxlen=10_000,
        approximate=True,
    )

    rank = await redis.zrank(settings.queue_index, job_id)
    queue_position = int(rank) + 1 if rank is not None else 1

    return EnqueuedJob(
        job_id=job_id,
        workspace=workspace,
        queue_position=queue_position,
    )


async def get_last_job(redis: Redis, user_id: int) -> dict[str, str] | None:
    job_id = await redis.get(last_job_key(user_id))

    if not job_id:
        return None

    data = await redis.hgetall(job_key(job_id))
    return data or None


async def get_queue_position(
    redis: Redis,
    settings: Settings,
    job_id: str,
) -> int | None:
    rank = await redis.zrank(settings.queue_index, job_id)
    return int(rank) + 1 if rank is not None else None


async def force_delete_job(
    redis: Redis,
    settings: Settings,
    user_id: int,
) -> tuple[bool, str]:
    """Полностью удаляет задачу из очереди и файловой системы (нужен для зависших задач)."""
    data = await get_last_job(redis, user_id)

    if not data:
        return False, "У вас пока нет задач."

    job_id = data["job_id"]

    # Удаляем из очереди
    await redis.zrem(settings.queue_index, job_id)

    # Удаляем workspace
    workspace_raw = data.get("workspace")
    if workspace_raw:
        remove_directory(Path(workspace_raw))

    # Удаляем хеш задачи
    await redis.delete(job_key(job_id))

    return True, f"Задача #{job_id} полностью удалена."


async def request_cancel(
    redis: Redis,
    settings: Settings,
    user_id: int,
) -> tuple[bool, str]:
    data = await get_last_job(redis, user_id)

    if not data:
        return False, "У вас пока нет задач."

    job_id = data["job_id"]
    status = data.get("status", "")

    if status in {"completed", "failed", "cancelled"}:
        return False, f"Задача #{job_id} уже завершена со статусом: {status}."

    if status == "queued":
        await redis.hset(job_key(job_id), mapping={"status": "cancelled", "finished_at": utc_now_iso()})
        await redis.zrem(settings.queue_index, job_id)
        return True, f"Задача #{job_id} отменена до начала генерации."

    await redis.hset(job_key(job_id), mapping={"cancel_requested": "1"})
    return True, (
        f"Для задачи #{job_id} запрошена отмена. "
        "Worker остановится перед началом следующей сцены."
    )
