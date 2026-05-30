from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from redis.asyncio import Redis

from bot.config import Settings
from bot.services.files import remove_directory
from bot.services.jobs import get_last_job, get_queue_position, request_cancel
from bot.states import UploadStates

router = Router()


async def _start_upload(message: Message, state: FSMContext, settings: Settings) -> None:
    data = await state.get_data()
    old_workspace_raw = data.get("upload_workspace")

    if old_workspace_raw:
        remove_directory(Path(old_workspace_raw))

    upload_id = uuid.uuid4().hex[:12]
    workspace = settings.uploads_dir / str(message.from_user.id) / upload_id
    (workspace / "input").mkdir(parents=True, exist_ok=False)

    await state.clear()
    await state.set_state(UploadStates.waiting_for_voice_json)
    await state.update_data(upload_workspace=str(workspace))

    await message.answer(
        "Отправь файл <b>voice.json</b> с голосами персонажей.",
        parse_mode="HTML",
    )


@router.message(CommandStart())
async def start_command(message: Message, state: FSMContext, settings: Settings) -> None:
    await message.answer(
        "🎙 <b>ElevenLabs Dialogue Bot</b>\n\n"
        "Бот принимает два файла и отправляет готовые сцены по мере генерации.",
        parse_mode="HTML",
    )
    await _start_upload(message, state, settings)


@router.message(Command("new"))
async def new_command(message: Message, state: FSMContext, settings: Settings) -> None:
    await _start_upload(message, state, settings)


@router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Формат работы:\n"
        "1. Отправь <b>voice.json</b>.\n"
        "2. Отправь <b>dialogue.txt</b>.\n"
        "3. Дождись отправки scene_N.mp3.\n\n"
        "Команды:\n"
        "/new — начать новую загрузку\n"
        "/status — статус последней задачи\n"
        "/cancel — запросить отмену",
        parse_mode="HTML",
    )


@router.message(Command("status"))
async def status_command(message: Message, redis: Redis, settings: Settings) -> None:
    data = await get_last_job(redis, message.from_user.id)

    if not data:
        await message.answer("У тебя пока нет задач.")
        return

    job_id = data["job_id"]
    status = data.get("status", "unknown")
    completed = data.get("completed_scenes", "0")
    total = data.get("total_scenes", "?")

    lines = [
        f"Задача: #{job_id}",
        f"Статус: {status}",
        f"Готово сцен: {completed} из {total}",
    ]

    if status == "queued":
        position = await get_queue_position(redis, settings, job_id)
        if position is not None:
            lines.append(f"Позиция в очереди: {position}")

    if data.get("error"):
        lines.append(f"Ошибка: {data['error']}")

    await message.answer("\n".join(lines))


@router.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext, redis: Redis, settings: Settings) -> None:
    current_state = await state.get_state()

    if current_state is not None:
        data = await state.get_data()
        workspace_raw = data.get("upload_workspace")
        remove_directory(Path(workspace_raw) if workspace_raw else None)
        await state.clear()
        await message.answer("Текущая загрузка файлов отменена.")
        return

    _, text = await request_cancel(redis, settings, message.from_user.id)
    await message.answer(text)
