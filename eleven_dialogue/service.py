from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import load_api_keys, load_proxies, load_voices
from .constants import (
    DEFAULT_LANGUAGE_CODE,
    DEFAULT_MAX_CHARS_PER_REQUEST,
    DEFAULT_MODEL_ID,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_RETRIES,
    DEFAULT_SLEEP_BETWEEN_REQUESTS,
    DEFAULT_TIMEOUT,
)
from .generation import generate_scene_audio, write_manifest
from .key_pool import ApiKeyPool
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
) -> DialogueGenerationResult:
    """
    Программная точка входа для worker-а.

    В отличие от CLI:
    - не задаёт интерактивных вопросов;
    - работает в отдельной workspace-папке;
    - сообщает о готовности каждой сцены через callback.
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

    for scene_index, scene in enumerate(scenes, start=1):
        if should_cancel is not None and should_cancel():
            raise GenerationCancelledError("Задача отменена пользователем.")

        item = generate_scene_audio(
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
            sleep_between_requests=sleep_between_requests,
            dry_run=False,
        )

        manifest.append(item)
        partial_manifest = out_dir / "manifest_partial.json"
        write_manifest(partial_manifest, manifest)

        scene_path = Path(str(item["output_file"]))
        audio_files.append(scene_path)

        if on_scene_ready is not None:
            on_scene_ready(scene_path, scene_index, len(scenes))

    manifest_file = out_dir / "manifest.json"
    write_manifest(manifest_file, manifest)
    (out_dir / "manifest_partial.json").unlink(missing_ok=True)

    return DialogueGenerationResult(
        total_scenes=len(scenes),
        generated_scenes=len(audio_files),
        audio_files=audio_files,
        manifest_file=manifest_file,
    )
