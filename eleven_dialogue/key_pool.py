from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .api_client import (
    get_elevenlabs_quota,
    mask_api_key,
    request_dialogue_audio,
    should_switch_api_key,
)
from .audio import count_chars
from .credential_store import (
    classify_credential_error,
    remove_api_key_from_file,
    remove_proxy_from_file,
)
from .models import ApiKeyState, DetectedUnusualActivityError, KeyStatus, OutOfApiKeysError
from .network import mask_proxy


def _format_key_status(state: ApiKeyState) -> str:
    """Форматирует статус ключа для вывода."""
    status_text = "FREE" if state.status == KeyStatus.FREE else "BUSY" if state.status == KeyStatus.BUSY else "DISABLED"
    return f"key #{state.index} {mask_api_key(state.key)[:10]}... | proxy: {mask_proxy(state.proxy_url)} | {status_text} | лимит: {state.remaining}"


class ApiKeyPool:
    def __init__(
        self,
        keys: list[str],
        proxies: list[str] | None = None,
        quota_timeout: int = 20,
        api_keys_path: Path | None = None,
        proxies_path: Path | None = None,
    ) -> None:
        proxies = proxies or []
        self.states: list[ApiKeyState] = []
        self.api_keys_path = api_keys_path
        self.proxies_path = proxies_path
        self._lock = threading.Lock()

        for index, key in enumerate(keys, start=1):
            proxy_url = None

            if proxies:
                proxy_url = proxies[(index - 1) % len(proxies)]

            self.states.append(
                ApiKeyState(
                    key=key,
                    index=index,
                    proxy_url=proxy_url,
                )
            )

        self.current_position = 0
        self.quota_timeout = quota_timeout

    def get_status_snapshot(self) -> list[dict[str, Any]]:
        """Возвращает снимок статуса всех ключей и прокси."""
        with self._lock:
            return [
                {
                    "index": state.index,
                    "key_masked": mask_api_key(state.key),
                    "proxy_masked": mask_proxy(state.proxy_url),
                    "remaining": state.remaining,
                    "status": state.status.name,
                }
                for state in self.states
            ]

    def refresh_quota(self, state: ApiKeyState) -> dict[str, Any]:
        quota = get_elevenlabs_quota(
            api_key=state.key,
            timeout=self.quota_timeout,
            proxy_url=state.proxy_url,
        )
        state.remaining = int(quota["remaining"])
        return quota

    def refresh_all_quotas(self) -> int:
        total_remaining = 0

        print()
        print("=" * 60)
        print("🔑 Проверка лимитов ElevenLabs")
        print("=" * 60)

        for state in self.states:
            try:
                quota = self.refresh_quota(state)
                total_remaining += int(quota["remaining"])

                print(
                    f"  #{state.index} | {mask_api_key(state.key)} | "
                    f"proxy: {mask_proxy(state.proxy_url)} | "
                    f"⭐ {quota['tier']} | "
                    f"исп: {quota['used']} | "
                    f"лимит: {quota['limit']} | "
                    f"🎯 осталось: {quota['remaining']}"
                )

            except Exception as exc:
                self.handle_failed_state(state, str(exc))

        print("-" * 60)
        print(f"📊 Суммарно доступно символов: {total_remaining}")
        print("=" * 60)
        print()

        return total_remaining

    def get_key_for_chars(self, required_chars: int) -> ApiKeyState:
        """Поиск ключа с достаточным лимитом (не thread-safe, используется внутри acquire)."""
        if required_chars <= 0:
            required_chars = 1

        for position in range(self.current_position, len(self.states)):
            state = self.states[position]

            if state.disabled:
                continue

            if state.remaining is None:
                try:
                    self.refresh_quota(state)
                except Exception as exc:
                    print(
                        f"  API key #{state.index} {mask_api_key(state.key)} отключён. "
                        f"Не удалось проверить лимит: {exc}"
                    )
                    self.handle_failed_state(state, str(exc))
                    continue

            if state.remaining is not None and state.remaining >= required_chars:
                self.current_position = position

                print(
                    f"  API key #{state.index} {mask_api_key(state.key)} | "
                    f"proxy: {mask_proxy(state.proxy_url)} | "
                    f"осталось: {state.remaining} | "
                    f"нужно на запрос: {required_chars}"
                )

                return state

            print(
                f"  API key #{state.index} {mask_api_key(state.key)} не хватает: "
                f"осталось {state.remaining}, нужно {required_chars}. Переключаюсь дальше."
            )

        raise OutOfApiKeysError(
            "Не осталось API-ключей, на которых хватает символов для следующей части диалога. "
            "Генерация остановлена, чтобы не пропустить часть сюжета."
        )

    def acquire_key_for_chars(self, required_chars: int) -> ApiKeyState:
        """Thread-safe захват ключа: ищет доступный ключ и сразу помечает его как BUSY."""
        with self._lock:
            for position in range(len(self.states)):
                state = self.states[position]

                if state.disabled or state.status == KeyStatus.BUSY:
                    continue

                if state.remaining is None:
                    try:
                        self.refresh_quota(state)
                    except Exception:
                        continue

                if state.remaining is not None and state.remaining >= required_chars:
                    state.set_busy()
                    return state

            raise OutOfApiKeysError(
                "Не осталось свободных API-ключей с достаточным лимитом."
            )

    def release_key(self, state: ApiKeyState) -> None:
        """Thread-safe освобождение ключа (помечает как FREE)."""
        with self._lock:
            state.set_free()

    def mark_success(self, state: ApiKeyState, used_chars: int) -> None:
        state.used_estimate += used_chars

        if state.remaining is not None:
            state.remaining = max(state.remaining - used_chars, 0)

    def purge_state_from_files(self, state: ApiKeyState) -> None:
        print("  [PURGE] Удаляю пару из активных файлов:")
        print(f"    API-ключ: {mask_api_key(state.key)}")
        print(f"    Прокси: {mask_proxy(state.proxy_url)}")

        api_key_removed = remove_api_key_from_file(self.api_keys_path, state.key)
        proxy_removed = remove_proxy_from_file(self.proxies_path, state.proxy_url)

        print(
            "  [PURGE] Результат удаления: "
            f"API-ключ={'удалён' if api_key_removed else 'не найден'} | "
            f"прокси={'удалён' if proxy_removed else 'не найден или не назначен'}"
        )

    def disable_state(self, state: ApiKeyState, reason: str, logger: Any = None) -> None:
        state.disabled = True
        state.reason = reason
        state.remaining = 0
        state.set_free()  # На случай если был BUSY

        print(
            f"  API key #{state.index} {mask_api_key(state.key)} отключён для текущего запуска. "
            f"Причина: {reason[:300]}"
        )

        if logger:
            logger.warning(f"Ключ #{state.index} отключён: {reason[:100]}")

        current_array_index = state.index - 1

        with self._lock:
            if self.current_position <= current_array_index:
                self.current_position = current_array_index + 1

    def handle_failed_state(self, state: ApiKeyState, reason: str, logger: Any = None) -> None:
        error_kind = classify_credential_error(reason)

        if error_kind == "unusual_activity":
            print(
                "  [STOP] ElevenLabs вернул detected_unusual_activity. "
                "Удаляю проблемную пару API-ключ + прокси из рабочих файлов."
            )
            self.purge_state_from_files(state)
            self.disable_state(state, reason, logger)
            return

        # Для всех остальных ошибок - просто переключаемся на следующий ключ,
        # не удаляя его из файлов (он может работать позже или с другим прокси)
        print(
            f"  [SKIP] Ошибка доступа/лимита. Пропускаю ключ #{state.index} "
            f"и пробую следующий (ключ сохранён в файле)."
        )
        self.disable_state(state, reason, logger)


def request_dialogue_audio_with_key_pool(
    key_pool: ApiKeyPool,
    inputs: list[dict[str, str]],
    model_id: str,
    output_format: str,
    language_code: str | None,
    retries: int,
    timeout: int,
    scene_index: int | None = None,
    logger: Any = None,
    max_download_retries: int = 3,
) -> bytes:
    """Генерирует аудио используя пул ключей. Thread-safe захват/освобождение."""
    required_chars = count_chars(inputs)

    while True:
        state = key_pool.acquire_key_for_chars(required_chars)

        if logger:
            logger.info(f"🔑 Захват ключа #{state.index}")

        try:
            audio_bytes = request_dialogue_audio(
                api_key=state.key,
                inputs=inputs,
                model_id=model_id,
                output_format=output_format,
                language_code=language_code,
                retries=retries,
                timeout=timeout,
                proxy_url=state.proxy_url,
                scene_index=scene_index,
                max_download_retries=max_download_retries,
            )

            key_pool.mark_success(state, required_chars)
            key_pool.release_key(state)

            if logger:
                logger.success(f"✅ Ключ #{state.index} освобождён после успешного запроса")

            return audio_bytes

        except RuntimeError as exc:
            key_pool.release_key(state)

            if logger:
                logger.warning(f"⚠️ Ключ #{state.index} освобождён после ошибки: {exc}")

            if should_switch_api_key(exc):
                print()
                print("🔄 [KEY SWITCH] Ошибка лимита/доступа/прокси на текущем ключе.")
                key_pool.handle_failed_state(state, str(exc), logger)
                print("🔁 Эта же часть диалога будет повторно сгенерирована на следующем ключе.")
                continue

            raise
