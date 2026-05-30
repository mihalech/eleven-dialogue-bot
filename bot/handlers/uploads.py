from __future__ import annotations

from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from redis.asyncio import Redis

from bot.config import Settings
from bot.services.files import ensure_file_extension, remove_directory
from bot.services.jobs import enqueue_job
from bot.services.validation import validate_dialogue_and_voices, validate_voice_json
from bot.states import UploadStates

router = Router()


def _validate_size(file_size: int | None, max_size: int, filename: str) -> None:
    if file_size is not None and file_size > max_size:
        raise ValueError(
            f"Файл {filename} слишком большой: {file_size} байт. "
            f"Максимум: {max_size} байт."
        )


@router.message(UploadStates.waiting_for_voice_json, F.document)
async def receive_voice_json(
    message: Message,
    state: FSMContext,
    bot: Bot,
    settings: Settings,
) -> None:
    document = message.document

    try:
        ensure_file_extension(document.file_name, ".json")
        _validate_size(document.file_size, settings.max_voice_json_bytes, "voice.json")

        data = await state.get_data()
        workspace = Path(data["upload_workspace"])
        target = workspace / "input" / "voice.json"

        await bot.download(document, destination=target)
        voice_count = validate_voice_json(target)

        await state.update_data(voices_file=str(target))
        await state.set_state(UploadStates.waiting_for_dialogue_txt)

        await message.answer(
            f"✅ voice.json принят. Голосов: {voice_count}.\n"
            "Теперь отправь файл <b>dialogue.txt</b>.",
            parse_mode="HTML",
        )

    except Exception as exc:
        await message.answer(f"❌ Не удалось принять voice.json:\n{exc}")


@router.message(UploadStates.waiting_for_dialogue_txt, F.document)
async def receive_dialogue_txt(
    message: Message,
    state: FSMContext,
    bot: Bot,
    redis: Redis,
    settings: Settings,
) -> None:
    document = message.document

    try:
        ensure_file_extension(document.file_name, ".txt")
        _validate_size(document.file_size, settings.max_dialogue_txt_bytes, "dialogue.txt")

        data = await state.get_data()
        workspace = Path(data["upload_workspace"])
        voices_path = workspace / "input" / "voice.json"
        dialogue_path = workspace / "input" / "dialogue.txt"

        await bot.download(document, destination=dialogue_path)
        validation = validate_dialogue_and_voices(dialogue_path, voices_path)

        job = await enqueue_job(
            redis,
            settings,
            upload_workspace=workspace,
            telegram_user_id=message.from_user.id,
            telegram_chat_id=message.chat.id,
            total_scenes=validation.total_scenes,
            total_replicas=validation.total_replicas,
            total_chars=validation.total_chars,
        )

        await state.clear()

        await message.answer(
            f"✅ Файлы проверены.\n"
            f"Задача: <code>#{job.job_id}</code>\n"
            f"Сцен: {validation.total_scenes}\n"
            f"Реплик: {validation.total_replicas}\n"
            f"Символов: {validation.total_chars}\n"
            f"Позиция в очереди: {job.queue_position}",
            parse_mode="HTML",
        )

    except Exception as exc:
        await message.answer(f"❌ Не удалось принять dialogue.txt:\n{exc}")


@router.message(UploadStates.waiting_for_voice_json)
async def voice_json_expected(message: Message) -> None:
    await message.answer("Ожидаю документ voice.json.")


@router.message(UploadStates.waiting_for_dialogue_txt)
async def dialogue_txt_expected(message: Message) -> None:
    await message.answer("Ожидаю документ dialogue.txt.")
