from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    redis_url: str = Field(default="redis://redis:6379/0", alias="REDIS_URL")
    storage_root: Path = Field(default=Path("storage"), alias="STORAGE_ROOT")
    api_keys_file: Path = Field(default=Path("config/api_eleven.txt"), alias="API_KEYS_FILE")
    proxies_file: Path = Field(default=Path("config/proxies.txt"), alias="PROXIES_FILE")
    jobs_stream: str = Field(default="dialogue:jobs", alias="JOBS_STREAM")
    events_stream: str = Field(default="dialogue:events", alias="EVENTS_STREAM")
    queue_index: str = Field(default="dialogue:queue", alias="QUEUE_INDEX")

    @property
    def workspaces_dir(self) -> Path:
        return self.storage_root / "workspaces"


@lru_cache(maxsize=1)
def get_settings() -> WorkerSettings:
    return WorkerSettings()
