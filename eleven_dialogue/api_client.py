from __future__ import annotations

import sys
import threading
import time
from typing import Any

import requests

from .audio import count_chars
from .constants import API_URL, RETRYABLE_HTTP_STATUSES, USER_URL, DOWNLOAD_TIMEOUT_THRESHOLD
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
    scene_index: int | None = None,
    max_download_retries: int = 3,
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

    total_attempts = retries * max_download_retries
    last_error: str | None = None

    for attempt in range(1, total_attempts + 1):
        req_attempt = (attempt - 1) // max_download_retries + 1
        dl_attempt = (attempt - 1) % max_download_retries + 1

        label = (
            f"запрос {req_attempt}/{max_download_retries}, "
            f"реплик: {len(inputs)}, "
            f"символов: {count_chars(inputs)}, "
            f"proxy: {mask_proxy(proxy_url)}"
        )

        stop_event = threading.Event()
        progress_thread = threading.Thread(
            target=show_waiting_progress,
            args=(stop_event, label, scene_index),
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

            if response.status_code >= 400:
                print(f"  ❌ HTTP {response.status_code}")
                error_text = response.text[:1500]
                last_error = f"HTTP {response.status_code}: {error_text}"

                if response.status_code not in RETRYABLE_HTTP_STATUSES:
                    if "detected_unusual_activity" in error_text.lower() or "unusual activity" in error_text.lower():
                        # Переключаемся на следующий ключ сразу
                        raise RuntimeError(f"detected_unusual_activity: {error_text[:200]}")
                    if response.status_code == 401:
                        # Невалидный ключ - переключаемся
                        raise RuntimeError(f"unauthorized: HTTP 401")
                    break

                if req_attempt < retries:
                    sleep_seconds = min(2 ** req_attempt, 30)
                    print(f"  Ошибка запроса: {last_error}")
                    print(f"  Повтор через {sleep_seconds} сек. Попытка {req_attempt}/{retries}")
                    time.sleep(sleep_seconds)
                continue

            # HTTP 200 - пробуем скачать
            print(f"  📥 Скачивание (попытка {dl_attempt}/{max_download_retries})...")
            audio_chunks: list[bytes] = []
            downloaded = 0

            try:
                for chunk in response.iter_content(chunk_size=8192):
                    if not chunk:
                        continue

                    audio_chunks.append(chunk)
                    downloaded += len(chunk)

                    kb = downloaded / 1024
                    sys.stdout.write(
                        f"\r  <- {kb:.1f} KB"
                    )
                    sys.stdout.flush()

                sys.stdout.write("\n")
                sys.stdout.flush()

                audio_bytes = b"".join(audio_chunks)

                if not audio_bytes:
                    last_error = "ElevenLabs вернул пустой аудиофайл"
                    print(f"  [!] {last_error}")
                    raise RuntimeError(last_error)

                print(f"  ✅ Аудио получено: {len(audio_bytes) / 1024:.1f} KB")
                return audio_bytes

            except requests.RequestException as exc:
                last_error = f"download_error: {exc}"
                print(f"  [!] Ошибка скачивания: {exc}")

                if dl_attempt < max_download_retries:
                    print(f"  Повтор через 1 сек...")
                    time.sleep(1)
                    continue

        except requests.Timeout:
            stop_event.set()
            progress_thread.join(timeout=1)
            last_error = f"timeout после {timeout} сек"

            if (attempt % max_download_retries) == 0 and req_attempt < retries:
                sleep_seconds = min(2 ** req_attempt, 30)
                print(f"  Ошибка запроса: {last_error}")
                print(f"  Повтор через {sleep_seconds} сек. Попытка {req_attempt}/{retries}")
                time.sleep(sleep_seconds)

        except RuntimeError:
            # Это наши ошибки (пустой файл, unusual_activity) - переключаем ключ
            raise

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

    raise RuntimeError(f"ElevenLabs API error: {last_error}")
