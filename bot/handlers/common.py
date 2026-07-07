from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from redis.asyncio import Redis

from bot.config import Settings
from bot.services.files import remove_directory
from bot.services.jobs import force_delete_job, get_last_job, get_queue_position, request_cancel
from bot.states import UploadStates

router = Router()


async def _start_upload(message: Message, state: FSMContext, settings: Settings) -> None:
    # НЕ чистим workspace - позволяем создавать несколько задач
    upload_id = uuid.uuid4().hex[:12]
    workspace = settings.uploads_dir / str(message.from_user.id) / upload_id
    (workspace / "input").mkdir(parents=True, exist_ok=False)

    await state.clear()
    await state.set_state(UploadStates.waiting_for_mode)
    await state.update_data(upload_workspace=str(workspace))

    keyboard = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎙 Диалог"), KeyboardButton(text="📝 Текст")]
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
    )

    await message.answer(
        "Выберите режим генерации:",
        reply_markup=keyboard,
    )


@router.message(CommandStart())
async def start_command(message: Message, state: FSMContext, settings: Settings) -> None:
    await message.answer(
        "🎙 <b>ElevenLabs Dialogue & Text Bot</b>\n\n"
        "Бот поддерживает два режима работы:\n"
        "- <b>🎙 Диалог</b>: озвучка по ролям с использованием voice.json и dialogue.txt.\n"
        "- <b>📝 Текст</b>: озвучка простого текста одним голосом (выбор голоса интерактивно + отправка текста).",
        parse_mode="HTML",
    )
    await _start_upload(message, state, settings)


@router.message(Command("new"))
async def new_command(message: Message, state: FSMContext, settings: Settings) -> None:
    await _start_upload(message, state, settings)


@router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "🎙 <b>Режим диалога:</b>\n"
        "1. Отправьте <b>voice.json</b>.\n"
        "2. Отправьте <b>dialogue.txt</b>.\n"
        "3. Дождитесь отправки сцен scene_N.mp3.\n\n"
        "📝 <b>Режим генерации текста:</b>\n"
        "1. Выберите голос из списка или популярных кнопок.\n"
        "2. Отправьте файл text.txt или просто напишите текст сообщением.\n"
        "3. Дождитесь отправки готового аудиофайла.\n\n"
        "Команды:\n"
        "/new — начать новую задачу\n"
        "/status — статус последней задачи\n"
        "/cancel — отмена текущей задачи/загрузки\n"
        "/cancel --force — полное удаление задачи (для зависших)",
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
    # /cancel --force - полностью удалить задачу
    text_parts = message.text.split() if message.text else []
    force_delete = "--force" in text_parts or "-f" in text_parts

    current_state = await state.get_state()

    if current_state is not None:
        data = await state.get_data()
        workspace_raw = data.get("upload_workspace")
        remove_directory(Path(workspace_raw) if workspace_raw else None)
        await state.clear()
        from bot.handlers.uploads import _get_idle_keyboard
        await message.answer("❌ Текущая загрузка файлов отменена.", reply_markup=_get_idle_keyboard())
        return

    if force_delete:
        success, text = await force_delete_job(redis, settings, message.from_user.id)
        emoji = "✅" if success else "⚠️"
        await message.answer(f"{emoji} {text}")
        return

    _, text = await request_cancel(redis, settings, message.from_user.id)
    await message.answer(text)
