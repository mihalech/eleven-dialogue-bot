from __future__ import annotations

from pathlib import Path
from typing import Literal

from .api_client import mask_api_key
from .network import mask_proxy, normalize_proxy_url

CredentialErrorKind = Literal["unusual_activity", "unauthorized", "other"]

UNUSUAL_ACTIVITY_MARKERS = (
    "detected_unusual_activity",
    "unusual activity detected",
    "free tier usage disabled",
)

UNAUTHORIZED_MARKERS = (
    "http 401",
    "invalid_api_key",
    "unauthorized",
    "authentication failed",
)


def classify_credential_error(reason: str) -> CredentialErrorKind:
    text = reason.lower()

    if any(marker in text for marker in UNUSUAL_ACTIVITY_MARKERS):
        return "unusual_activity"

    if any(marker in text for marker in UNAUTHORIZED_MARKERS):
        return "unauthorized"

    return "other"


def _write_lines(path: Path, lines: list[str]) -> None:
    text = "\n".join(lines)
    if lines:
        text += "\n"
    path.write_text(text, encoding="utf-8")


def remove_api_key_from_file(path: Path | None, api_key: str) -> bool:
    if path is None or not path.exists():
        return False

    original_lines = path.read_text(encoding="utf-8").splitlines()
    kept_lines: list[str] = []
    removed = False

    for raw_line in original_lines:
        stripped = raw_line.strip()

        if not stripped or stripped.startswith("#"):
            kept_lines.append(raw_line)
            continue

        candidate = stripped.split("#", 1)[0].strip()

        if candidate == api_key and not removed:
            removed = True
            continue

        kept_lines.append(raw_line)

    if removed:
        _write_lines(path, kept_lines)
        print(f"  [PURGE] API-ключ удалён из файла: {path} | {mask_api_key(api_key)}")

    return removed


def remove_proxy_from_file(path: Path | None, proxy_url: str | None) -> bool:
    if not proxy_url or path is None or not path.exists():
        return False

    original_lines = path.read_text(encoding="utf-8").splitlines()
    kept_lines: list[str] = []
    removed = False

    for raw_line in original_lines:
        stripped = raw_line.strip()

        if not stripped or stripped.startswith("#"):
            kept_lines.append(raw_line)
            continue

        candidate = stripped.split("#", 1)[0].strip()

        try:
            normalized_candidate = normalize_proxy_url(candidate)
        except Exception:
            normalized_candidate = None

        if normalized_candidate == proxy_url and not removed:
            removed = True
            continue

        kept_lines.append(raw_line)

    if removed:
        _write_lines(path, kept_lines)
        print(f"  [PURGE] Прокси удалён из файла: {path} | {mask_proxy(proxy_url)}")

    return removed
