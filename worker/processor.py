from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from redis import Redis

from eleven_dialogue.service import GenerationCancelledError, generate_dialogue_task
from worker.config import WorkerSettings
from worker.security import sanitize_error_message


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def job_key(job_id: str) -> str:
    return f"dialogue:job:{job_id}"


def _safe_workspace(settings: WorkerSettings, raw_workspace: str) -> Path:
    root = settings.workspaces_dir.resolve()
    workspace = Path(raw_workspace).resolve()
    workspace.relative_to(root)
    return workspace


def _publish_event(
    redis: Redis,
    settings: WorkerSettings,
    *,
    event: str,
    job_id: str,
    telegram_chat_id: str,
    **fields: str,
) -> None:
    payload = {
        "event": event,
        "job_id": job_id,
        "telegram_chat_id": telegram_chat_id,
        **fields,
    }
    redis.xadd(
        settings.events_stream,
        payload,
        maxlen=10_000,
        approximate=True,
    )


def process_job(
    redis: Redis,
    settings: WorkerSettings,
    fields: dict[str, str],
) -> None:
    job_id = fields["job_id"]
    telegram_chat_id = fields["telegram_chat_id"]
    key = job_key(job_id)

    current_status = redis.hget(key, "status")

    if current_status == "cancelled":
        redis.zrem(settings.queue_index, job_id)
        _publish_event(
            redis,
            settings,
            event="job_cancelled",
            job_id=job_id,
            telegram_chat_id=telegram_chat_id,
        )
        return

    workspace = _safe_workspace(settings, fields["workspace"])
    dialogue_file = workspace / "input" / "dialogue.txt"
    voices_file = workspace / "input" / "voice.json"
    out_dir = workspace / "audio"

    redis.zrem(settings.queue_index, job_id)
    redis.hset(
        key,
        mapping={
            "status": "processing",
            "started_at": utc_now_iso(),
            "error": "",
        },
    )

    total_scenes = redis.hget(key, "total_scenes") or "?"
    _publish_event(
        redis,
        settings,
        event="job_started",
        job_id=job_id,
        telegram_chat_id=telegram_chat_id,
        total_scenes=str(total_scenes),
    )

    def should_cancel() -> bool:
        return redis.hget(key, "cancel_requested") == "1"

    def on_scene_ready(path: Path, scene_index: int, total: int) -> None:
        redis.hset(key, mapping={"completed_scenes": str(scene_index)})
        _publish_event(
            redis,
            settings,
            event="scene_ready",
            job_id=job_id,
            telegram_chat_id=telegram_chat_id,
            scene_index=str(scene_index),
            total_scenes=str(total),
            file_path=str(path),
        )

    try:
        result = generate_dialogue_task(
            dialogue_file=dialogue_file,
            voices_file=voices_file,
            api_keys_file=settings.api_keys_file,
            proxies_file=settings.proxies_file,
            out_dir=out_dir,
            on_scene_ready=on_scene_ready,
            should_cancel=should_cancel,
        )

        redis.hset(
            key,
            mapping={
                "status": "completed",
                "completed_scenes": str(result.generated_scenes),
                "finished_at": utc_now_iso(),
            },
        )
        _publish_event(
            redis,
            settings,
            event="job_completed",
            job_id=job_id,
            telegram_chat_id=telegram_chat_id,
            total_scenes=str(result.total_scenes),
        )

    except GenerationCancelledError:
        redis.hset(
            key,
            mapping={
                "status": "cancelled",
                "finished_at": utc_now_iso(),
            },
        )
        _publish_event(
            redis,
            settings,
            event="job_cancelled",
            job_id=job_id,
            telegram_chat_id=telegram_chat_id,
        )

    except Exception as exc:
        safe_error = sanitize_error_message(str(exc))
        redis.hset(
            key,
            mapping={
                "status": "failed",
                "finished_at": utc_now_iso(),
                "error": safe_error,
            },
        )
        _publish_event(
            redis,
            settings,
            event="job_failed",
            job_id=job_id,
            telegram_chat_id=telegram_chat_id,
            error=safe_error,
        )
