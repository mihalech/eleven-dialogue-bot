from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests

# Позволяет запускать утилиту напрямую: python scripts/get_voices.py
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eleven_dialogue.config import load_api_keys
from eleven_dialogue.constants import DEFAULT_API_KEYS_FILE, VOICES_URL
from eleven_dialogue.network import build_requests_proxies


DEFAULT_OUTPUT_FILE = Path("config/available_voices.json")


def resolve_api_key(cli_api_key: str | None, api_keys_file: Path) -> str:
    if cli_api_key:
        return cli_api_key.strip()

    env_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if env_key:
        return env_key

    return load_api_keys(api_keys_file)[0]


def fetch_voices(
    api_key: str,
    category: str | None,
    timeout: int,
) -> list[dict[str, Any]]:
    voices: list[dict[str, Any]] = []
    next_page_token: str | None = None

    while True:
        params: dict[str, Any] = {
            "page_size": 100,
            "include_total_count": "false",
        }

        if category:
            params["category"] = category

        if next_page_token:
            params["next_page_token"] = next_page_token

        response = requests.get(
            VOICES_URL,
            headers={"xi-api-key": api_key},
            params=params,
            timeout=timeout,
            proxies=build_requests_proxies(None),
        )
        response.raise_for_status()

        payload = response.json()
        voices.extend(payload.get("voices") or [])

        if not payload.get("has_more"):
            break

        next_page_token = payload.get("next_page_token")
        if not next_page_token:
            break

    return voices


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Получение списка доступных голосов ElevenLabs без хранения API-ключа в исходниках."
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="API-ключ ElevenLabs. Безопаснее использовать ELEVENLABS_API_KEY или config/api_eleven.txt.",
    )
    parser.add_argument(
        "--api-keys-file",
        type=Path,
        default=DEFAULT_API_KEYS_FILE,
        help=f"Файл API-ключей. По умолчанию: {DEFAULT_API_KEYS_FILE}",
    )
    parser.add_argument(
        "--category",
        default="premade",
        choices=["premade", "cloned", "generated", "professional", "all"],
        help="Категория голосов. По умолчанию: premade.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT_FILE,
        help=f"Куда сохранить полный JSON-список голосов. По умолчанию: {DEFAULT_OUTPUT_FILE}",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Таймаут HTTP-запроса в секундах.",
    )
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    api_key = resolve_api_key(args.api_key, args.api_keys_file)
    category = None if args.category == "all" else args.category

    voices = fetch_voices(
        api_key=api_key,
        category=category,
        timeout=args.timeout,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps({"voices": voices}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Получено голосов: {len(voices)}")
    print(f"JSON сохранён: {args.out}")
    print()

    for voice in voices:
        labels = voice.get("labels") or {}
        print(
            f"Имя: {voice.get('name')} | "
            f"ID: {voice.get('voice_id')} | "
            f"Категория: {voice.get('category')} | "
            f"Пол: {labels.get('gender')}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
