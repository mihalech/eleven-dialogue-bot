from __future__ import annotations

import sys
import threading
import time
from typing import Any

import requests

from .audio import count_chars
from .constants import API_URL, RETRYABLE_HTTP_STATUSES, USER_URL
from .network import build_requests_proxies, mask_proxy
from .progress import show_waiting_progress


def mask_api_key(api_key: str) -> str:
    if len(api_key) <= 12:
        return "***"
    return f"{api_key[:6]}...{api_key[-4:]}"


def get_elevenlabs_quota(
    api_key: str,
    timeout: int = 20,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    response = requests.get(
        USER_URL,
        headers={"xi-api-key": api_key},
        timeout=timeout,
        proxies=build_requests_proxies(proxy_url),
    )

    if response.status_code >= 400:
        raise RuntimeError(
            f"Не удалось получить лимиты ElevenLabs для ключа {mask_api_key(api_key)}: "
            f"HTTP {response.status_code}: {response.text[:1000]}"
        )

    data = response.json()
    subscription = data.get("subscription") or {}

    used = int(subscription.get("character_count") or 0)
    limit = int(subscription.get("character_limit") or 0)
    remaining = max(limit - used, 0)

    return {
        "tier": subscription.get("tier"),
        "status": subscription.get("status"),
        "used": used,
        "limit": limit,
        "remaining": remaining,
        "reset_unix": subscription.get("next_character_count_reset_unix"),
    }


def should_switch_api_key(error: Exception) -> bool:
    text = str(error).lower()

    switch_markers = [
        "http 401",
        "http 402",
        "payment_required",
        "quota",
        "character",
        "character_limit",
        "limit_exceeded",
        "not enough",
        "subscription",
        "paid_plan_required",
        "proxyerror",
        "proxy",
        "socks",
        "failed to establish a new connection",
        "connection refused",
        "tunnel connection failed",
        "name resolution",
        "max retries exceeded",
    ]

    return any(marker in text for marker in switch_markers)


def request_dialogue_audio(
    api_key: str,
    inputs: list[dict[str, str]],
    model_id: str,
    output_format: str,
    language_code: str | None,
    retries: int,
    timeout: int,
    proxy_url: str | None = None,
) -> bytes:
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
    }

    payload: dict[str, Any] = {
        "inputs": inputs,
        "model_id": model_id,
    }

    if language_code:
        payload["language_code"] = language_code

    params = {
        "output_format": output_format,
    }

    last_error: str | None = None

    for attempt in range(1, retries + 1):
        label = (
            f"запрос {attempt}/{retries}, "
            f"реплик: {len(inputs)}, "
            f"символов: {count_chars(inputs)}, "
            f"proxy: {mask_proxy(proxy_url)}"
        )

        stop_event = threading.Event()
        progress_thread = threading.Thread(
            target=show_waiting_progress,
            args=(stop_event, label),
            daemon=True,
        )

        try:
            progress_thread.start()

            response = requests.post(
                API_URL,
                headers=headers,
                params=params,
                json=payload,
                timeout=(10, timeout),
                stream=True,
                proxies=build_requests_proxies(proxy_url),
            )

            stop_event.set()
            progress_thread.join(timeout=1)

            print(f"  <- HTTP {response.status_code}")

            if response.status_code < 400:
                audio_chunks: list[bytes] = []
                downloaded = 0

                content_length_raw = response.headers.get("Content-Length")
                content_length = (
                    int(content_length_raw)
                    if content_length_raw and content_length_raw.isdigit()
                    else None
                )

                for chunk in response.iter_content(chunk_size=8192):
                    if not chunk:
                        continue

                    audio_chunks.append(chunk)
                    downloaded += len(chunk)

                    if content_length:
                        percent = downloaded / content_length * 100
                        sys.stdout.write(
                            f"\r  <- Скачивание аудио: {downloaded / 1024:.1f} KB / "
                            f"{content_length / 1024:.1f} KB ({percent:.1f}%)"
                        )
                    else:
                        sys.stdout.write(
                            f"\r  <- Скачивание аудио: {downloaded / 1024:.1f} KB"
                        )

                    sys.stdout.flush()

                sys.stdout.write("\n")
                sys.stdout.flush()

                audio_bytes = b"".join(audio_chunks)

                if not audio_bytes:
                    raise RuntimeError("ElevenLabs вернул пустой аудиофайл.")

                print(f"  <- Аудио получено: {len(audio_bytes) / 1024:.1f} KB")
                return audio_bytes

            error_text = response.text[:1500]
            last_error = f"HTTP {response.status_code}: {error_text}"

            if response.status_code not in RETRYABLE_HTTP_STATUSES:
                break

        except requests.Timeout:
            stop_event.set()
            progress_thread.join(timeout=1)
            last_error = f"timeout после {timeout} сек"

        except requests.RequestException as exc:
            stop_event.set()
            progress_thread.join(timeout=1)
            last_error = str(exc)

            if should_switch_api_key(RuntimeError(last_error)):
                break

        except Exception:
            stop_event.set()
            progress_thread.join(timeout=1)
            raise

        if attempt < retries:
            sleep_seconds = min(2 ** attempt, 30)
            print(f"  Ошибка запроса: {last_error}")
            print(f"  Повтор через {sleep_seconds} сек. Попытка {attempt}/{retries}")
            time.sleep(sleep_seconds)

    raise RuntimeError(f"ElevenLabs API error: {last_error}")
