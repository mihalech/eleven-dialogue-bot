from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from loguru import logger

from .audio import (
    batch_inputs,
    concat_audio_files,
    count_chars,
    detect_audio_extension,
    output_path_for_scene,
    scene_to_inputs,
)
from .key_pool import ApiKeyPool, request_dialogue_audio_with_key_pool
from .models import Scene


logger_wrapper: Any = logger


def generate_scene_audio(
    scene: Scene,
    scene_index: int,
    voices: dict[str, str],
    key_pool: ApiKeyPool | None,
    out_dir: Path,
    model_id: str,
    output_format: str,
    language_code: str | None,
    max_chars_per_request: int,
    retries: int,
    timeout: int,
    sleep_between_requests: float,
    dry_run: bool,
    log: Any = None,
    max_download_retries: int = 3,
) -> dict[str, Any]:
    """Генерирует аудио для одной сцены. Поддерживает многопоточность."""
    if log is None:
        log = logger_wrapper

    output_path = output_path_for_scene(out_dir, scene_index, output_format)

    inputs = scene_to_inputs(scene, voices, max_chars_per_request)
    batches = batch_inputs(inputs, max_chars_per_request)

    # Логируем через loguru (один вывод в лог)
    log.info(f"[SCENE {scene_index}] {scene.title} | реплик: {len(scene.utterances)}, запросов: {len(batches)}, символов: {count_chars(inputs)}")

    if dry_run:
        return {
            "scene_index": scene_index,
            "title": scene.title,
            "output_file": str(output_path),
            "requests": len(batches),
            "chars": count_chars(inputs),
            "dry_run": True,
            "skipped": False,
        }

    if output_path.exists() and output_path.stat().st_size > 0:
        log.info(f"[SCENE {scene_index}] Пропускаю (файл уже существует)")
        return {
            "scene_index": scene_index,
            "title": scene.title,
            "output_file": str(output_path),
            "requests": 0,
            "chars": 0,
            "dry_run": False,
            "skipped": True,
        }

    if key_pool is None:
        raise RuntimeError("Key pool не инициализирован. Невозможно генерировать аудио.")

    extension = detect_audio_extension(output_format)
    temp_dir = out_dir / "_parts" / f"scene_{scene_index}"
    temp_dir.mkdir(parents=True, exist_ok=True)

    part_files: list[Path] = []

    log.info(f"[SCENE {scene_index}] Начинаю генерацию в {output_path}")

    try:
        for batch_index, batch in enumerate(batches, start=1):
            part_path = temp_dir / f"part_{batch_index:03d}{extension}"

            audio_bytes = request_dialogue_audio_with_key_pool(
                key_pool=key_pool,
                inputs=batch,
                model_id=model_id,
                output_format=output_format,
                language_code=language_code,
                retries=retries,
                timeout=timeout,
                scene_index=scene_index,
                logger=log,
                max_download_retries=max_download_retries,
            )

            part_path.write_bytes(audio_bytes)
            part_files.append(part_path)

            if sleep_between_requests > 0:
                time.sleep(sleep_between_requests)

        concat_audio_files(part_files, output_path)

    except Exception:
        raise

    shutil.rmtree(temp_dir, ignore_errors=True)

    parts_root = out_dir / "_parts"
    if parts_root.exists() and not any(parts_root.iterdir()):
        parts_root.rmdir()

    log.success(f"[SCENE {scene_index}] Готово: {output_path}")

    return {
        "scene_index": scene_index,
        "title": scene.title,
        "output_file": str(output_path),
        "requests": len(batches),
        "chars": count_chars(inputs),
        "dry_run": False,
        "skipped": False,
    }


def count_planned_chars_for_generation(
    scenes: list[Scene],
    voices: dict[str, str],
    out_dir: Path,
    output_format: str,
    max_chars_per_request: int,
) -> int:
    planned = 0

    for scene_index, scene in enumerate(scenes, start=1):
        output_path = output_path_for_scene(out_dir, scene_index, output_format)

        if output_path.exists() and output_path.stat().st_size > 0:
            continue

        inputs = scene_to_inputs(scene, voices, max_chars_per_request)
        planned += count_chars(inputs)

    return planned


def write_manifest(path: Path, manifest: list[dict[str, Any]]) -> None:
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def generate_scene_audio_async(
    scene_index: int,
    scene: Scene,
    voices: dict[str, str],
    key_pool: ApiKeyPool,
    out_dir: Path,
    model_id: str,
    output_format: str,
    language_code: str | None,
    max_chars_per_request: int,
    retries: int,
    timeout: int,
    log: Any = None,
    max_download_retries: int = 3,
) -> dict[str, Any]:
    """Обёртка для использования с ThreadPoolExecutor."""
    return generate_scene_audio(
        scene=scene,
        scene_index=scene_index,
        voices=voices,
        key_pool=key_pool,
        out_dir=out_dir,
        model_id=model_id,
        output_format=output_format,
        language_code=language_code,
        max_chars_per_request=max_chars_per_request,
        retries=retries,
        timeout=timeout,
        sleep_between_requests=0.0,  # Без задержек в async режиме
        dry_run=False,
        log=log,
        max_download_retries=max_download_retries,
    )
