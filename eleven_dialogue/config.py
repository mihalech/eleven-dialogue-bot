from __future__ import annotations

import json
from pathlib import Path

from .network import normalize_proxy_url
from .parsing import normalize_speaker_name


def load_voices(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(data, dict):
        raise ValueError('voice.json должен быть объектом вида: {"Speaker": "voice_id"}')

    voices: dict[str, str] = {}

    for speaker, voice_id in data.items():
        if not isinstance(speaker, str) or not isinstance(voice_id, str):
            raise ValueError("В voice.json и имена персонажей, и voice_id должны быть строками.")

        voices[normalize_speaker_name(speaker)] = voice_id.strip()

    if not voices:
        raise ValueError("voice.json пустой.")

    return voices


def resolve_voice_id(speaker: str, voices: dict[str, str]) -> str:
    speaker = normalize_speaker_name(speaker)

    if speaker in voices:
        return voices[speaker]

    speaker_lower = speaker.lower()
    for name, voice_id in voices.items():
        if name.lower() == speaker_lower:
            return voice_id

    available = ", ".join(sorted(voices.keys()))
    raise KeyError(
        f"Для персонажа '{speaker}' не найден voice_id в voice.json. "
        f"Доступные персонажи: {available}"
    )


def load_api_keys(path: Path) -> list[str]:
    if not path.exists():
        raise FileNotFoundError(f"Не найден файл API-ключей: {path}")

    keys: list[str] = []

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()

        if not line or line.startswith("#"):
            continue

        line = line.split("#", 1)[0].strip()

        if line:
            keys.append(line)

    unique_keys: list[str] = []
    seen: set[str] = set()

    for key in keys:
        if key not in seen:
            unique_keys.append(key)
            seen.add(key)

    if not unique_keys:
        raise ValueError(f"В файле {path} нет ни одного API-ключа.")

    return unique_keys


def load_proxies(path: Path) -> list[str]:
    if not path.exists():
        print(f"[WARNING] Файл прокси не найден: {path}. Запросы будут идти без прокси.")
        return []

    proxies: list[str] = []

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()

        if not line or line.startswith("#"):
            continue

        line = line.split("#", 1)[0].strip()

        if line:
            proxies.append(normalize_proxy_url(line))

    if not proxies:
        print(f"[WARNING] В файле {path} нет прокси. Запросы будут идти без прокси.")

    return proxies
