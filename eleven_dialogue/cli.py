from __future__ import annotations

import argparse
from pathlib import Path

from .config import load_api_keys, load_proxies, load_voices
from .constants import (
    DEFAULT_API_KEYS_FILE,
    DEFAULT_DIALOGUE_FILE,
    DEFAULT_LANGUAGE_CODE,
    DEFAULT_MAX_CHARS_PER_REQUEST,
    DEFAULT_MAX_DOWNLOAD_RETRIES,
    DEFAULT_MODEL_ID,
    DEFAULT_OUT_DIR,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_PROXIES_FILE,
    DEFAULT_RETRIES,
    DEFAULT_SLEEP_BETWEEN_REQUESTS,
    DEFAULT_TIMEOUT,
    DEFAULT_VOICES_FILE,
)
from .generation import (
    count_planned_chars_for_generation,
    generate_scene_audio,
    write_manifest,
)
from .key_pool import ApiKeyPool
from .models import DetectedUnusualActivityError, OutOfApiKeysError
from .output_cleanup import handle_existing_output
from .parsing import (
    count_total_dialogue_chars,
    count_total_replicas,
    parse_dialogue_file,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Генерация озвученных диалогов ElevenLabs по сценам."
    )

    parser.add_argument(
        "dialogue_file",
        type=Path,
        nargs="?",
        default=DEFAULT_DIALOGUE_FILE,
        help=f"TXT-файл с диалогом и сценами. По умолчанию: {DEFAULT_DIALOGUE_FILE}",
    )
    parser.add_argument(
        "--voices",
        type=Path,
        default=DEFAULT_VOICES_FILE,
        help=f"JSON-файл соответствия персонажей и voice_id. По умолчанию: {DEFAULT_VOICES_FILE}",
    )
    parser.add_argument(
        "--api-keys",
        type=Path,
        default=DEFAULT_API_KEYS_FILE,
        help=f"Файл с API-ключами ElevenLabs. По умолчанию: {DEFAULT_API_KEYS_FILE}",
    )
    parser.add_argument(
        "--proxies",
        type=Path,
        default=DEFAULT_PROXIES_FILE,
        help=f"Файл с SOCKS5-прокси. По умолчанию: {DEFAULT_PROXIES_FILE}",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Папка для готовых аудиофайлов. По умолчанию: {DEFAULT_OUT_DIR}",
    )
    parser.add_argument(
        "--model-id",
        default=DEFAULT_MODEL_ID,
        help=f"Модель ElevenLabs. По умолчанию: {DEFAULT_MODEL_ID}",
    )
    parser.add_argument(
        "--output-format",
        default=DEFAULT_OUTPUT_FORMAT,
        help=f"Формат аудио. По умолчанию: {DEFAULT_OUTPUT_FORMAT}",
    )
    parser.add_argument(
        "--language-code",
        default=DEFAULT_LANGUAGE_CODE,
        help=f"Код языка. По умолчанию: {DEFAULT_LANGUAGE_CODE}",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=DEFAULT_MAX_CHARS_PER_REQUEST,
        help=f"Максимум символов на запрос. По умолчанию: {DEFAULT_MAX_CHARS_PER_REQUEST}",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help=f"Количество повторов при временной ошибке API. По умолчанию: {DEFAULT_RETRIES}",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"Таймаут ожидания ответа API в секундах. По умолчанию: {DEFAULT_TIMEOUT}",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=DEFAULT_SLEEP_BETWEEN_REQUESTS,
        help=f"Пауза между запросами к API в секундах. По умолчанию: {DEFAULT_SLEEP_BETWEEN_REQUESTS}",
    )
    parser.add_argument(
        "--max-download-retries",
        type=int,
        default=DEFAULT_MAX_DOWNLOAD_RETRIES,
        help=f"Повторные попытки скачивания аудио. По умолчанию: {DEFAULT_MAX_DOWNLOAD_RETRIES}",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только проверить разбор сцен, голосов и символов, без генерации аудио.",
    )

    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument(
        "--clear-output",
        action="store_true",
        help="Удалить старые файлы из выходной папки без дополнительного вопроса.",
    )
    output_group.add_argument(
        "--keep-output",
        action="store_true",
        help="Сохранить старые файлы без дополнительного вопроса и пропустить готовые сцены.",
    )

    return parser


def main() -> int:
    args = build_arg_parser().parse_args()

    print("=" * 50)
    print("🔧 Настройки запуска:")
    print(f"  📄 Диалог: {args.dialogue_file}")
    print(f"  🎤 Голоса: {args.voices}")
    print(f"  🔑 API-ключи: {args.api_keys}")
    print(f"  🌐 Прокси: {args.proxies}")
    print(f"  📁 Выход: {args.out}")
    print(f"  🤖 Модель: {args.model_id}")
    print(f"  🔊 Формат: {args.output_format}")
    print(f"  🌍 Язык: {args.language_code}")
    print(f"  📏 Max chars: {args.max_chars}")
    print(f"  ⏱ Timeout: {args.timeout} сек")
    print(f"  🔁 Retries: {args.retries}")
    print(f"  🔽 Download retries: {args.max_download_retries}")
    print(f"  💤 Sleep: {args.sleep} сек")
    print(f"  🏃 Dry run: {args.dry_run}")
    print("=" * 50)
    print()

    if not args.dialogue_file.exists():
        raise FileNotFoundError(f"Не найден файл диалога: {args.dialogue_file}")

    if not args.voices.exists():
        raise FileNotFoundError(f"Не найден файл голосов: {args.voices}")

    scenes = parse_dialogue_file(args.dialogue_file)
    voices = load_voices(args.voices)
    args.out.mkdir(parents=True, exist_ok=True)

    if not args.dry_run:
        handle_existing_output(
            args.out,
            clear_output=args.clear_output,
            keep_output=args.keep_output,
        )

    total_chars = count_total_dialogue_chars(scenes)
    total_replicas = count_total_replicas(scenes)
    planned_chars = count_planned_chars_for_generation(
        scenes=scenes,
        voices=voices,
        out_dir=args.out,
        output_format=args.output_format,
        max_chars_per_request=args.max_chars,
    )

    print()
    print("📊 Статистика:")
    print(f"  🎬 Найдено сцен: {len(scenes)}")
    print(f"  🗣 Всего реплик: {total_replicas}")
    print(f"  🔤 Всего символов в диалоге: {total_chars}")
    print(f"  🔤 Символов к генерации сейчас: {planned_chars}")

    key_pool: ApiKeyPool | None = None

    if not args.dry_run:
        api_keys = load_api_keys(args.api_keys)
        proxies = load_proxies(args.proxies)

        print()
        print(f"Загружено API-ключей: {len(api_keys)}")
        print(f"Загружено прокси: {len(proxies)}")

        key_pool = ApiKeyPool(
            api_keys,
            proxies,
            api_keys_path=args.api_keys,
            proxies_path=args.proxies,
        )

        print("Проверка общего баланса символов пропущена. Начинаем генерацию.")

    print()

    manifest: list[dict[str, object]] = []

    try:
        for scene_index, scene in enumerate(scenes, start=1):
            item = generate_scene_audio(
                scene=scene,
                scene_index=scene_index,
                voices=voices,
                key_pool=key_pool,
                out_dir=args.out,
                model_id=args.model_id,
                output_format=args.output_format,
                language_code=args.language_code,
                max_chars_per_request=args.max_chars,
                retries=args.retries,
                timeout=args.timeout,
                sleep_between_requests=args.sleep,
                dry_run=args.dry_run,
                max_download_retries=args.max_download_retries,
            )

            manifest.append(item)

    except DetectedUnusualActivityError as exc:
        print()
        print(f"[STOP] {exc}")

        if manifest:
            manifest_path = args.out / "manifest_partial.json"
            write_manifest(manifest_path, manifest)
            print(f"Частичный manifest сохранён: {manifest_path}")

        return 3

    except OutOfApiKeysError as exc:
        print()
        print(f"[STOP] {exc}")

        if manifest:
            manifest_path = args.out / "manifest_partial.json"
            write_manifest(manifest_path, manifest)
            print(f"Частичный manifest сохранён: {manifest_path}")

        return 2

    except KeyboardInterrupt:
        print("\n\n[STOP] Остановлено пользователем через Ctrl+C.")

        if manifest:
            manifest_path = args.out / "manifest_partial.json"
            write_manifest(manifest_path, manifest)
            print(f"Частичный manifest сохранён: {manifest_path}")

        return 130

    print()

    if args.dry_run:
        print("Dry run завершён. Файлы в папке результатов не изменены.")
        return 0

    manifest_path = args.out / "manifest.json"
    write_manifest(manifest_path, manifest)

    print("Готово.")
    print(f"Manifest: {manifest_path}")

    return 0
