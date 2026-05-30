from __future__ import annotations

from dataclasses import dataclass, field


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


class OutOfApiKeysError(RuntimeError):
    pass


class DetectedUnusualActivityError(RuntimeError):
    pass
