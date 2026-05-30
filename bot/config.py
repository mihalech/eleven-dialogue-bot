from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: SecretStr = Field(alias="BOT_TOKEN")
    redis_url: str = Field(default="redis://redis:6379/0", alias="REDIS_URL")
    allowed_user_ids_raw: str = Field(default="", alias="ALLOWED_USER_IDS")

    storage_root: Path = Field(default=Path("storage"), alias="STORAGE_ROOT")
    api_keys_file: Path = Field(
        default=Path("config/api_eleven.txt"),
        alias="API_KEYS_FILE",
    )
    proxies_file: Path = Field(
        default=Path("config/proxies.txt"),
        alias="PROXIES_FILE",
    )

    jobs_stream: str = Field(default="dialogue:jobs", alias="JOBS_STREAM")
    events_stream: str = Field(default="dialogue:events", alias="EVENTS_STREAM")
    queue_index: str = Field(default="dialogue:queue", alias="QUEUE_INDEX")

    max_voice_json_bytes: int = Field(default=100_000, alias="MAX_VOICE_JSON_BYTES")
    max_dialogue_txt_bytes: int = Field(default=1_000_000, alias="MAX_DIALOGUE_TXT_BYTES")

    @property
    def allowed_user_ids(self) -> set[int]:
        result: set[int] = set()

        for raw in self.allowed_user_ids_raw.split(","):
            value = raw.strip()
            if value:
                result.add(int(value))

        return result

    @property
    def uploads_dir(self) -> Path:
        return self.storage_root / "uploads"

    @property
    def workspaces_dir(self) -> Path:
        return self.storage_root / "workspaces"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
