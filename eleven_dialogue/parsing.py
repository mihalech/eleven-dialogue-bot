from __future__ import annotations

import re
from pathlib import Path

from .models import Scene, Utterance


SCENE_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?"
    r"(?:\[?\s*)"
    r"(scene|сцена)"
    r"\s*[№#:]?\s*"
    r"([0-9]+)?"
    r"(?:\s*[-–—:.]\s*(.*?))?"
    r"(?:\s*\]?)\s*$",
    re.IGNORECASE,
)


def parse_scene_title(line: str, scene_count: int) -> str | None:
    match = SCENE_RE.match(line)
    if not match:
        return None

    number = match.group(2)
    custom_title = match.group(3)

    if number and custom_title:
        return f"Scene {number} - {custom_title.strip()}"
    if number:
        return f"Scene {number}"
    if custom_title:
        return custom_title.strip()
    return f"Scene {scene_count + 1}"


def normalize_speaker_name(speaker: str) -> str:
    speaker = speaker.strip()
    speaker = re.sub(r"\s*\([^)]*\)\s*$", "", speaker).strip()

    aliases = {
        "группа хором": "Группа",
        "кто-то из группы": "Кто-то из группы",
        "кто-то": "Кто-то",
        "рассказчик": "Рассказчик",
    }

    return aliases.get(speaker.lower(), speaker)


def parse_dialogue_line(line: str) -> tuple[str, str] | None:
    if ":" not in line:
        return None

    speaker_raw, text_raw = line.split(":", 1)
    speaker = normalize_speaker_name(speaker_raw)
    text = text_raw.strip()

    if not speaker or not text:
        return None

    return speaker, text


def parse_dialogue_file(path: Path) -> list[Scene]:
    text = path.read_text(encoding="utf-8")
    scenes: list[Scene] = []

    current_scene: Scene | None = None
    last_utterance: Utterance | None = None

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()

        if not line:
            continue

        scene_title = parse_scene_title(line, len(scenes))
        if scene_title is not None:
            current_scene = Scene(title=scene_title)
            scenes.append(current_scene)
            last_utterance = None
            continue

        if current_scene is None:
            current_scene = Scene(title="Scene 1")
            scenes.append(current_scene)

        parsed = parse_dialogue_line(line)
        if parsed is not None:
            speaker, spoken_text = parsed
            utterance = Utterance(speaker=speaker, text=spoken_text, line_no=line_no)
            current_scene.utterances.append(utterance)
            last_utterance = utterance
            continue

        if last_utterance is not None:
            last_utterance.text += " " + line
        else:
            raise ValueError(
                f"Строка {line_no} не распознана как сцена или реплика:\n{raw_line}"
            )

    scenes = [scene for scene in scenes if scene.utterances]

    if not scenes:
        raise ValueError("Не найдено ни одной сцены с репликами.")

    return scenes


def count_total_dialogue_chars(scenes: list[Scene]) -> int:
    return sum(
        len(utterance.text)
        for scene in scenes
        for utterance in scene.utterances
    )


def count_total_replicas(scenes: list[Scene]) -> int:
    return sum(len(scene.utterances) for scene in scenes)
