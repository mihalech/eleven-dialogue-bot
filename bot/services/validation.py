from __future__ import annotations

from pathlib import Path

from eleven_dialogue.service import DialogueValidationResult, validate_dialogue_files
from eleven_dialogue.config import load_voices


def validate_voice_json(path: Path) -> int:
    voices = load_voices(path)
    return len(voices)


def validate_dialogue_and_voices(
    dialogue_path: Path,
    voices_path: Path,
) -> DialogueValidationResult:
    return validate_dialogue_files(dialogue_path, voices_path)
