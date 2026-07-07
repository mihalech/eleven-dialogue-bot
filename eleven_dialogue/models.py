from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto


class KeyStatus(Enum):
    FREE = auto()
    BUSY = auto()
    DISABLED = auto()


@dataclass
class Utterance:
    speaker: str
    text: str
    line_no: int


@dataclass
class Scene:
    title: str
    utterances: list[Utterance] = field(default_factory=list)


@dataclass
class ApiKeyState:
    key: str
    index: int
    proxy_url: str | None = None
    remaining: int | None = None
    used_estimate: int = 0
    disabled: bool = False
    reason: str | None = None
    _status: KeyStatus = field(default=KeyStatus.FREE, repr=False)

    @property
    def status(self) -> KeyStatus:
        if self.disabled:
            return KeyStatus.DISABLED
        return self._status

    def set_free(self) -> None:
        self._status = KeyStatus.FREE

    def set_busy(self) -> None:
        self._status = KeyStatus.BUSY


class OutOfApiKeysError(RuntimeError):
    pass


class DetectedUnusualActivityError(RuntimeError):
    pass
