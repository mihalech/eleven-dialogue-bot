import json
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


def get_premade_voices() -> list[dict[str, str]]:
    path = Path("config/available_voices.json")
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        free_voices = []
        for voice in data.get("voices", []):
            if voice.get("category") == "premade":
                raw_name = voice.get("name", "")
                # Очищаем имя от описания после дефиса
                clean_name = raw_name.split(" - ")[0].strip()
                
                labels = voice.get("labels", {})
                free_voices.append({
                    "voice_id": voice.get("voice_id"),
                    "name": clean_name,
                    "gender": labels.get("gender", "unknown"),
                    "age": labels.get("age", "unknown"),
                    "accent": labels.get("accent", "unknown"),
                })
        return sorted(free_voices, key=lambda x: x["name"])
    except Exception:
        return []
