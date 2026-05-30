from __future__ import annotations

import shutil
from pathlib import Path


PRESERVED_OUTPUT_NAMES = {".gitkeep"}


def list_existing_output_entries(out_dir: Path) -> list[Path]:
    """Возвращает локальные результаты генерации, не затрагивая .gitkeep."""
    if not out_dir.exists():
        return []

    return sorted(
        (
            entry
            for entry in out_dir.iterdir()
            if entry.name not in PRESERVED_OUTPUT_NAMES
        ),
        key=lambda entry: entry.name.lower(),
    )


def count_files(entries: list[Path]) -> int:
    """Считает файлы внутри списка путей, включая вложенные временные части."""
    total = 0

    for entry in entries:
        if entry.is_file() or entry.is_symlink():
            total += 1
            continue

        if entry.is_dir():
            total += sum(1 for path in entry.rglob("*") if path.is_file())

    return total


def clear_output_directory(out_dir: Path) -> int:
    """Удаляет результаты генерации из output-папки и сохраняет .gitkeep."""
    entries = list_existing_output_entries(out_dir)
    deleted_files = count_files(entries)

    for entry in entries:
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink(missing_ok=True)

    return deleted_files


def ask_yes_no(question: str, default: bool = False) -> bool:
    """Запрашивает подтверждение в консоли. При пустом ответе использует default."""
    hint = "[Y/n]" if default else "[y/N]"

    while True:
        try:
            answer = input(f"{question} {hint}: ").strip().lower()
        except EOFError:
            print("Ввод недоступен. Существующие файлы сохранены.")
            return default

        if not answer:
            return default

        if answer in {"y", "yes", "д", "да"}:
            return True

        if answer in {"n", "no", "н", "нет"}:
            return False

        print("Введите y/yes/да для удаления или n/no/нет для сохранения файлов.")


def handle_existing_output(
    out_dir: Path,
    *,
    clear_output: bool = False,
    keep_output: bool = False,
) -> bool:
    """
    Обрабатывает уже существующие результаты генерации.

    Возвращает True, если файлы были удалены, иначе False.
    """
    entries = list_existing_output_entries(out_dir)

    if not entries:
        return False

    file_count = count_files(entries)

    print()
    print("[OUTPUT] В папке результатов уже есть файлы от предыдущего запуска.")
    print(f"Папка: {out_dir}")
    print(f"Найдено файлов: {file_count}")

    if clear_output:
        should_clear = True
    elif keep_output:
        should_clear = False
    else:
        should_clear = ask_yes_no(
            "Удалить все файлы из папки результатов перед новой генерацией?"
        )

    if not should_clear:
        print("Существующие файлы сохранены. Готовые сцены будут пропущены.")
        print()
        return False

    deleted_files = clear_output_directory(out_dir)
    print(f"Удалено файлов: {deleted_files}")
    print("Папка результатов очищена. Генерация начнётся с первой сцены.")
    print()
    return True
