from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .audio import concat_audio_files, detect_audio_extension, split_text_by_limit
from .generation import logger_wrapper
from .config import load_api_keys, load_proxies, load_voices
from .constants import (
    DEFAULT_LANGUAGE_CODE,
    DEFAULT_MAX_CHARS_PER_REQUEST,
    DEFAULT_MAX_DOWNLOAD_RETRIES,
    DEFAULT_MODEL_ID,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_RETRIES,
    DEFAULT_SLEEP_BETWEEN_REQUESTS,
    DEFAULT_TIMEOUT,
)
from .generation import generate_scene_audio_async, write_manifest
from .key_pool import ApiKeyPool, request_dialogue_audio_with_key_pool
from .parsing import (
    count_total_dialogue_chars,
    count_total_replicas,
    parse_dialogue_file,
)


class GenerationCancelledError(RuntimeError):
    pass


@dataclass(frozen=True)
class DialogueValidationResult:
    total_scenes: int
    total_replicas: int
    total_chars: int


@dataclass(frozen=True)
class DialogueGenerationResult:
    total_scenes: int
    generated_scenes: int
    audio_files: list[Path]
    manifest_file: Path


SceneReadyCallback = Callable[[Path, int, int], None]
CancelCheck = Callable[[], bool]


def validate_dialogue_files(
    dialogue_file: Path,
    voices_file: Path,
) -> DialogueValidationResult:
    scenes = parse_dialogue_file(dialogue_file)
    voices = load_voices(voices_file)

    # Прогоняем resolve_voice_id для каждой реплики до постановки задачи в очередь.
    # Генерация не начнётся, если хотя бы для одного персонажа отсутствует voice_id.
    from .config import resolve_voice_id

    for scene in scenes:
        for utterance in scene.utterances:
            resolve_voice_id(utterance.speaker, voices)

    return DialogueValidationResult(
        total_scenes=len(scenes),
        total_replicas=count_total_replicas(scenes),
        total_chars=count_total_dialogue_chars(scenes),
    )


def generate_dialogue_task(
    *,
    dialogue_file: Path,
    voices_file: Path,
    api_keys_file: Path,
    proxies_file: Path,
    out_dir: Path,
    on_scene_ready: SceneReadyCallback | None = None,
    should_cancel: CancelCheck | None = None,
    model_id: str = DEFAULT_MODEL_ID,
    output_format: str = DEFAULT_OUTPUT_FORMAT,
    language_code: str | None = DEFAULT_LANGUAGE_CODE,
    max_chars_per_request: int = DEFAULT_MAX_CHARS_PER_REQUEST,
    retries: int = DEFAULT_RETRIES,
    timeout: int = DEFAULT_TIMEOUT,
    sleep_between_requests: float = DEFAULT_SLEEP_BETWEEN_REQUESTS,
    max_download_retries: int = DEFAULT_MAX_DOWNLOAD_RETRIES,
) -> DialogueGenerationResult:
    """
    Программная точка входа для worker-а (диалоги).
    Генерирует сцены в 5 параллельных потоков.
    """
    scenes = parse_dialogue_file(dialogue_file)
    voices = load_voices(voices_file)
    api_keys = load_api_keys(api_keys_file)
    proxies = load_proxies(proxies_file)

    out_dir.mkdir(parents=True, exist_ok=True)

    key_pool = ApiKeyPool(
        api_keys,
        proxies,
        api_keys_path=api_keys_file,
        proxies_path=proxies_file,
    )

    manifest: list[dict[str, object]] = []
    audio_files: list[Path] = []

    # Используем 5 параллельных потоков
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {}
        for scene_index, scene in enumerate(scenes, start=1):
            if should_cancel is not None and should_cancel():
                raise GenerationCancelledError("Задача отменена пользователем.")

            future = executor.submit(
                generate_scene_audio_async,
                scene_index=scene_index,
                scene=scene,
                voices=voices,
                key_pool=key_pool,
                out_dir=out_dir,
                model_id=model_id,
                output_format=output_format,
                language_code=language_code,
                max_chars_per_request=max_chars_per_request,
                retries=retries,
                timeout=timeout,
                log=logger_wrapper,
                max_download_retries=max_download_retries,
            )
            futures[future] = scene_index

        results = {}
        for future in as_completed(futures):
            scene_index = futures[future]
            if should_cancel is not None and should_cancel():
                raise GenerationCancelledError("Задача отменена пользователем.")

            try:
                item = future.result()
                results[scene_index] = item

                scene_path = Path(str(item["output_file"]))
                if on_scene_ready is not None:
                    on_scene_ready(scene_path, scene_index, len(scenes))
            except Exception as exc:
                raise exc

        # Собираем манифест в правильном порядке
        for idx in sorted(results.keys()):
            item = results[idx]
            manifest.append(item)
            scene_path = Path(str(item["output_file"]))
            audio_files.append(scene_path)

    manifest_file = out_dir / "manifest.json"
    write_manifest(manifest_file, manifest)

    return DialogueGenerationResult(
        total_scenes=len(scenes),
        generated_scenes=len(audio_files),
        audio_files=audio_files,
        manifest_file=manifest_file,
    )


def generate_text_task(
    *,
    text_file: Path,
    voice_id: str,
    api_keys_file: Path,
    proxies_file: Path,
    out_file: Path,
    should_cancel: CancelCheck | None = None,
    model_id: str = DEFAULT_MODEL_ID,
    output_format: str = DEFAULT_OUTPUT_FORMAT,
    max_chars_per_request: int = DEFAULT_MAX_CHARS_PER_REQUEST,
    retries: int = DEFAULT_RETRIES,
    timeout: int = DEFAULT_TIMEOUT,
) -> Path:
    """
    Программная точка входа для генерации простого текста одним голосом.
    Генерирует части текста в 5 параллельных потоков.
    """
    text = text_file.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("Текстовый файл пуст.")

    api_keys = load_api_keys(api_keys_file)
    proxies = load_proxies(proxies_file)

    key_pool = ApiKeyPool(
        api_keys,
        proxies,
        api_keys_path=api_keys_file,
        proxies_path=proxies_file,
    )

    chunks = split_text_by_limit(text, max_chars_per_request)

    out_file.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = out_file.parent / "_parts" / f"text_{out_file.stem}"
    shutil.rmtree(temp_dir, ignore_errors=True)
    temp_dir.mkdir(parents=True, exist_ok=True)

    extension = detect_audio_extension(output_format)
    part_files: list[Path] = []

    # Используем 5 параллельных потоков
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {}
        for idx, chunk in enumerate(chunks, start=1):
            if should_cancel is not None and should_cancel():
                raise GenerationCancelledError("Задача отменена пользователем.")

            future = executor.submit(
                request_dialogue_audio_with_key_pool,
                key_pool=key_pool,
                inputs=[{"text": chunk, "voice_id": voice_id}],
                model_id=model_id,
                output_format=output_format,
                language_code=None,
                retries=retries,
                timeout=timeout,
                max_download_retries=3,
            )
            futures[future] = idx

        results = {}
        for future in as_completed(futures):
            part_idx = futures[future]
            if should_cancel is not None and should_cancel():
                raise GenerationCancelledError("Задача отменена пользователем.")

            try:
                results[part_idx] = future.result()
            except Exception as exc:
                raise exc

        for idx in sorted(results.keys()):
            part_path = temp_dir / f"part_{idx:03d}{extension}"
            part_path.write_bytes(results[idx])
            part_files.append(part_path)

    concat_audio_files(part_files, out_file)
    shutil.rmtree(temp_dir, ignore_errors=True)
    return out_file
