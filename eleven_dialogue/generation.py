from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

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
) -> dict[str, Any]:
    output_path = output_path_for_scene(out_dir, scene_index, output_format)

    inputs = scene_to_inputs(scene, voices, max_chars_per_request)
    batches = batch_inputs(inputs, max_chars_per_request)

    print()
    print(f"[SCENE {scene_index}] {scene.title}")
    print(f"Реплик: {len(scene.utterances)}")
    print(f"Запросов к API: {len(batches)}")
    print(f"Символов всего: {count_chars(inputs)}")
    print(f"Файл: {output_path}")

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
        print(f"Уже готово, пропускаю: {output_path}")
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

    try:
        for batch_index, batch in enumerate(batches, start=1):
            part_path = temp_dir / f"part_{batch_index:03d}{extension}"

            print(
                f"  -> Генерация части {batch_index}/{len(batches)} "
                f"({count_chars(batch)} символов)"
            )

            audio_bytes = request_dialogue_audio_with_key_pool(
                key_pool=key_pool,
                inputs=batch,
                model_id=model_id,
                output_format=output_format,
                language_code=language_code,
                retries=retries,
                timeout=timeout,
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
