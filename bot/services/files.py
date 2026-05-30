from __future__ import annotations

import shutil
from pathlib import Path


def ensure_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def remove_directory(path: Path | None) -> None:
    if path is None:
        return

    shutil.rmtree(path, ignore_errors=True)


def safe_filename(name: str | None) -> str:
    if not name:
        return ""

    return Path(name).name


def ensure_file_extension(filename: str | None, expected_suffix: str) -> None:
    safe_name = safe_filename(filename)

    if Path(safe_name).suffix.lower() != expected_suffix.lower():
        raise ValueError(f"Ожидается файл с расширением {expected_suffix}.")
