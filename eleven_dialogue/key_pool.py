from __future__ import annotations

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
from .models import ApiKeyState, DetectedUnusualActivityError, OutOfApiKeysError
from .network import mask_proxy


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
        print("Проверка лимитов ElevenLabs:")

        for state in self.states:
            try:
                quota = self.refresh_quota(state)
                total_remaining += int(quota["remaining"])

                print(
                    f"  key #{state.index} {mask_api_key(state.key)} | "
                    f"proxy: {mask_proxy(state.proxy_url)} | "
                    f"тариф: {quota['tier']} | "
                    f"использовано: {quota['used']} | "
                    f"лимит: {quota['limit']} | "
                    f"осталось: {quota['remaining']}"
                )

            except Exception as exc:
                self.handle_failed_state(state, str(exc))

        print(f"Суммарно доступно символов: {total_remaining}")
        print()

        return total_remaining

    def get_key_for_chars(self, required_chars: int) -> ApiKeyState:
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

    def disable_state(self, state: ApiKeyState, reason: str) -> None:
        state.disabled = True
        state.reason = reason
        state.remaining = 0

        print(
            f"  API key #{state.index} {mask_api_key(state.key)} отключён для текущего запуска. "
            f"Причина: {reason[:300]}"
        )

        current_array_index = state.index - 1

        if self.current_position <= current_array_index:
            self.current_position = current_array_index + 1

    def handle_failed_state(self, state: ApiKeyState, reason: str) -> None:
        error_kind = classify_credential_error(reason)

        if error_kind == "unusual_activity":
            print(
                "  [STOP] ElevenLabs вернул detected_unusual_activity. "
                "Удаляю проблемную пару API-ключ + прокси из рабочих файлов."
            )
            self.purge_state_from_files(state)
            self.disable_state(state, reason)
            raise DetectedUnusualActivityError(
                "ElevenLabs остановил Free Tier для текущего подключения из-за unusual activity. "
                "Проблемные ключ и прокси удалены из рабочих файлов."
            )

        if error_kind == "unauthorized":
            print(
                "  [PURGE] ElevenLabs вернул обычную ошибку HTTP 401. "
                "Удаляю невалидную пару API-ключ + прокси и продолжаю со следующим ключом."
            )
            self.purge_state_from_files(state)

        self.disable_state(state, reason)


def request_dialogue_audio_with_key_pool(
    key_pool: ApiKeyPool,
    inputs: list[dict[str, str]],
    model_id: str,
    output_format: str,
    language_code: str | None,
    retries: int,
    timeout: int,
) -> bytes:
    required_chars = count_chars(inputs)

    while True:
        state = key_pool.get_key_for_chars(required_chars)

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
            )

            key_pool.mark_success(state, required_chars)
            return audio_bytes

        except RuntimeError as exc:
            if should_switch_api_key(exc):
                print()
                print("[KEY SWITCH] Ошибка лимита/доступа/прокси на текущем ключе.")
                key_pool.handle_failed_state(state, str(exc))
                print("Эта же часть диалога будет повторно сгенерирована на следующем ключе.")
                continue

            raise
