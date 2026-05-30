from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .config import resolve_voice_id
from .constants import MAX_UNIQUE_VOICES_PER_REQUEST
from .models import Scene


def split_text_by_limit(text: str, limit: int) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()

    if len(text) <= limit:
        return [text]

    sentence_parts = re.split(r"(?<=[.!?…])\s+", text)
    chunks: list[str] = []
    current = ""

    for part in sentence_parts:
        part = part.strip()
        if not part:
            continue

        if len(part) > limit:
            if current:
                chunks.append(current)
                current = ""

            words = part.split()
            word_chunk = ""

            for word in words:
                candidate = f"{word_chunk} {word}".strip()

                if len(candidate) <= limit:
                    word_chunk = candidate
                else:
                    if word_chunk:
                        chunks.append(word_chunk)
                    word_chunk = word

            if word_chunk:
                chunks.append(word_chunk)

            continue

        candidate = f"{current} {part}".strip()

        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = part

    if current:
        chunks.append(current)

    return chunks


def scene_to_inputs(
    scene: Scene,
    voices: dict[str, str],
    max_chars_per_request: int,
) -> list[dict[str, str]]:
    inputs: list[dict[str, str]] = []

    for utterance in scene.utterances:
        voice_id = resolve_voice_id(utterance.speaker, voices)

        for text_chunk in split_text_by_limit(utterance.text, max_chars_per_request):
            inputs.append(
                {
                    "text": text_chunk,
                    "voice_id": voice_id,
                }
            )

    return inputs


def count_chars(inputs: list[dict[str, str]]) -> int:
    return sum(len(item["text"]) for item in inputs)


def count_unique_voices(inputs: list[dict[str, str]]) -> int:
    return len({item["voice_id"] for item in inputs})


def batch_inputs(
    inputs: list[dict[str, str]],
    max_chars_per_request: int,
) -> list[list[dict[str, str]]]:
    batches: list[list[dict[str, str]]] = []
    current: list[dict[str, str]] = []

    for item in inputs:
        candidate = current + [item]

        too_many_chars = count_chars(candidate) > max_chars_per_request
        too_many_voices = count_unique_voices(candidate) > MAX_UNIQUE_VOICES_PER_REQUEST

        if current and (too_many_chars or too_many_voices):
            batches.append(current)
            current = [item]
        else:
            current = candidate

    if current:
        batches.append(current)

    return batches


def detect_audio_extension(output_format: str) -> str:
    if output_format.startswith("mp3_"):
        return ".mp3"
    if output_format.startswith("wav_"):
        return ".wav"
    if output_format.startswith("pcm_"):
        return ".pcm"
    if output_format.startswith("ulaw_"):
        return ".ulaw"
    return ".audio"


def output_path_for_scene(out_dir: Path, scene_index: int, output_format: str) -> Path:
    return out_dir / f"scene_{scene_index}{detect_audio_extension(output_format)}"


def concat_audio_files(parts: list[Path], output_path: Path) -> None:
    if len(parts) == 1:
        shutil.copyfile(parts[0], output_path)
        return

    ffmpeg_path = shutil.which("ffmpeg")

    if not ffmpeg_path:
        raise RuntimeError(
            "Сцена разбита на несколько частей, но ffmpeg не найден. "
            "Установи ffmpeg или уменьши размер сцены."
        )

    concat_list = output_path.with_suffix(".concat.txt")

    with concat_list.open("w", encoding="utf-8") as file:
        for part in parts:
            safe_path = str(part.resolve()).replace("\\", "/").replace("'", r"'\''")
            file.write(f"file '{safe_path}'\n")

    command_copy = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-c",
        "copy",
        str(output_path),
    ]

    result = subprocess.run(command_copy, capture_output=True, text=True)

    if result.returncode == 0:
        concat_list.unlink(missing_ok=True)
        return

    if output_path.suffix.lower() != ".mp3":
        concat_list.unlink(missing_ok=True)
        raise RuntimeError(
            "FFmpeg stream copy не сработал. Автоматическое перекодирование "
            "сейчас поддерживается только для mp3."
        )

    command_reencode = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        str(output_path),
    ]

    result = subprocess.run(command_reencode, capture_output=True, text=True)
    concat_list.unlink(missing_ok=True)

    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg concat error:\n{result.stderr}")
