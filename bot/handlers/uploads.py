from __future__ import annotations

from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove
from redis.asyncio import Redis

from aiogram.filters import StateFilter
from bot.config import Settings
from bot.services.files import ensure_file_extension, remove_directory
from bot.services.jobs import enqueue_job
from bot.services.validation import validate_dialogue_and_voices, validate_voice_json
from bot.states import UploadStates

router = Router()


# --- Глобальный обработчик кнопок режима (работает в любом состоянии) ---
async def _start_new_upload_process(message: Message, state: FSMContext, settings: Settings) -> None:
    """Начинает новый процесс загрузки (без очистки прежнего workspace)."""
    import uuid
    upload_id = uuid.uuid4().hex[:12]
    workspace = settings.uploads_dir / str(message.from_user.id) / upload_id
    (workspace / "input").mkdir(parents=True, exist_ok=False)

    await state.clear()
    await state.set_state(UploadStates.waiting_for_mode)
    await state.update_data(upload_workspace=str(workspace))

    # Клавиатура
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


@router.message(F.text == "🚀 Новая задача")
async def new_task_from_button(message: Message, state: FSMContext, settings: Settings) -> None:
    await _start_new_upload_process(message, state, settings)


# Обработчик возврата к выбору режима из других состояний (НЕ из waiting_for_mode - там отдельный хендлер)
@router.message(
    F.text.regexp(r"^(🎙 Диалог|📝 Текст)$"),
    StateFilter(
        UploadStates.waiting_for_voice_json,
        UploadStates.waiting_for_dialogue_txt,
        UploadStates.waiting_for_text_voice,
        UploadStates.waiting_for_text_txt,
    ),
)
async def global_mode_button(message: Message, state: FSMContext, settings: Settings) -> None:
    """Обрабатывает кнопки выбора режима для возврата из других состояний."""
    data = await state.get_data()
    workspace_raw = data.get("upload_workspace")
    if workspace_raw:
        remove_directory(Path(workspace_raw))

    import uuid
    upload_id = uuid.uuid4().hex[:12]
    workspace = settings.uploads_dir / str(message.from_user.id) / upload_id
    (workspace / "input").mkdir(parents=True, exist_ok=False)

    await state.set_state(UploadStates.waiting_for_mode)
    await state.update_data(upload_workspace=str(workspace))

    await message.answer(
        "🔄 Возврат к выбору режима. Прежнее задание сброшено. Что выбрать?",
        reply_markup=_get_mode_keyboard(),
    )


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
            reply_markup=_get_idle_keyboard(),
        )

    except Exception as exc:
        await message.answer(f"❌ Не удалось принять dialogue.txt:\n{exc}")


@router.message(UploadStates.waiting_for_voice_json, F.text.in_({"🎙 Диалог", "📝 Текст"}))
async def back_to_mode_from_voice_json(message: Message, state: FSMContext, settings: Settings) -> None:
    """Возврат к выбору режима из состояния ожидания voice.json."""
    await state.set_state(UploadStates.waiting_for_mode)
    await message.answer(
        "🔄 Возврат к выбору режима. Что выбрать?",
        reply_markup=_get_mode_keyboard(),
    )


@router.message(UploadStates.waiting_for_voice_json)
async def voice_json_expected(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте документ voice.json.")


@router.message(UploadStates.waiting_for_dialogue_txt, F.text.in_({"🎙 Диалог", "📝 Текст"}))
async def back_to_mode_from_dialogue_txt(message: Message, state: FSMContext, settings: Settings) -> None:
    """Возврат к выбору режима из состояния ожидания dialogue.txt."""
    # Очищаем workspace
    data = await state.get_data()
    workspace_raw = data.get("upload_workspace")
    if workspace_raw:
        from bot.services.files import remove_directory
        remove_directory(Path(workspace_raw))
    await state.set_state(UploadStates.waiting_for_mode)
    await message.answer(
        "🔄 Возврат к выбору режима. Прежнее задание сброшено. Что выбрать?",
        reply_markup=_get_mode_keyboard(),
    )


@router.message(UploadStates.waiting_for_dialogue_txt)
async def dialogue_txt_expected(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте документ dialogue.txt.")


# --- Обработчики для генерации простого текста ---

from bot.services.validation import get_premade_voices
from bot.services.jobs import enqueue_text_job


def _get_mode_keyboard() -> ReplyKeyboardMarkup:
    """Клавиатура с кнопками режимов."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎙 Диалог"), KeyboardButton(text="📝 Текст")]
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def _get_idle_keyboard() -> ReplyKeyboardMarkup:
    """Клавиатура в режиме ожидания (когда нет активного процесса)."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🚀 Новая задача")]
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
    )


@router.message(UploadStates.waiting_for_mode)
async def choose_mode(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    text = message.text
    if text == "🎙 Диалог":
        await state.set_state(UploadStates.waiting_for_voice_json)
        await message.answer(
            "🎙 <b>Режим диалога</b>\n\nОтправь файл <b>voice.json</b> с голосами персонажей.\n\nМожно вернуться к выбору режима в любой момент.",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove(),
        )
    elif text == "📝 Текст":
        free_voices = get_premade_voices()
        if not free_voices:
            await message.answer(
                "❌ В базе нет доступных голосов. Попробуйте позже.",
                reply_markup=_get_mode_keyboard(),
            )
            await state.clear()
            return

        # Форматируем список бесплатных голосов
        lines = ["<b>Доступные бесплатные голоса (premade):</b>"]
        for idx, v in enumerate(free_voices, start=1):
            lines.append(f"{idx}. <code>{v['name']}</code> ({v['gender']}, {v['age']}, {v['accent']})")
        lines.append("\nОтправьте имя голоса текстом (например, <code>Rachel</code> или <code>Adam</code>).\n\nМожно вернуться к выбору режима в любой момент.")

        await state.set_state(UploadStates.waiting_for_text_voice)
        await message.answer("\n".join(lines), parse_mode="HTML", reply_markup=ReplyKeyboardRemove())
    else:
        await message.answer("Пожалуйста, выберите режим с помощью кнопок:", reply_markup=_get_mode_keyboard())


@router.message(UploadStates.waiting_for_text_voice, F.text.in_({"🎙 Диалог", "📝 Текст"}))
async def back_to_mode_from_text_voice(message: Message, state: FSMContext, settings: Settings) -> None:
    """Возврат к выбору режима из состояния ожидания имени голоса."""
    data = await state.get_data()
    workspace_raw = data.get("upload_workspace")
    if workspace_raw:
        from bot.services.files import remove_directory
        remove_directory(Path(workspace_raw))
    await state.set_state(UploadStates.waiting_for_mode)
    await message.answer(
        "🔄 Возврат к выбору режима. Прежнее задание сброшено. Что выбрать?",
        reply_markup=_get_mode_keyboard(),
    )


@router.message(UploadStates.waiting_for_text_voice)
async def receive_text_voice(
    message: Message,
    state: FSMContext,
) -> None:
    voice_name = message.text
    if not voice_name:
        await message.answer("Пожалуйста, отправьте имя голоса.")
        return

    free_voices = get_premade_voices()
    matched = [v for v in free_voices if v["name"].lower() == voice_name.strip().lower()]
    if not matched:
        await message.answer("❌ Голос с таким именем не найден. Попробуйте ещё раз.")
        return

    selected_voice = matched[0]
    await state.update_data(
        text_voice_id=selected_voice["voice_id"],
        text_voice_name=selected_voice["name"]
    )
    await state.set_state(UploadStates.waiting_for_text_txt)
    await message.answer(
        f"✅ Выбран голос: <b>{selected_voice['name']}</b>.\n\n"
        "Теперь отправь текстовый файл <b>text.txt</b> или просто пришли текст сообщением.\n\nМожно вернуться к выбору режима в любой момент.",
        parse_mode="HTML",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(UploadStates.waiting_for_text_txt, F.text.in_({"🎙 Диалог", "📝 Текст"}))
async def back_to_mode_from_text_txt(message: Message, state: FSMContext, settings: Settings) -> None:
    """Возврат к выбору режима из состояния ожидания текста."""
    data = await state.get_data()
    workspace_raw = data.get("upload_workspace")
    if workspace_raw:
        remove_directory(Path(workspace_raw))
    await state.set_state(UploadStates.waiting_for_mode)
    await message.answer(
        "🔄 Возврат к выбору режима. Прежнее задание сброшено. Что выбрать?",
        reply_markup=_get_mode_keyboard(),
    )


@router.message(UploadStates.waiting_for_text_txt)
async def receive_text_content(
    message: Message,
    state: FSMContext,
    bot: Bot,
    redis: Redis,
    settings: Settings,
) -> None:
    data = await state.get_data()
    workspace = Path(data["upload_workspace"])
    target_path = workspace / "input" / "text.txt"

    text_content = ""

    if message.document:
        document = message.document
        try:
            ensure_file_extension(document.file_name, ".txt")
            _validate_size(document.file_size, settings.max_dialogue_txt_bytes, "text.txt")
            await bot.download(document, destination=target_path)
            text_content = target_path.read_text(encoding="utf-8").strip()
        except Exception as exc:
            await message.answer(f"❌ Не удалось загрузить файл: {exc}")
            return
    elif message.text:
        text_content = message.text.strip()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(text_content, encoding="utf-8")
    else:
        await message.answer("Ожидаю файл .txt или текстовое сообщение.")
        return

    if not text_content:
        await message.answer("❌ Текст пуст.")
        return

    voice_id = data["text_voice_id"]
    voice_name = data["text_voice_name"]
    total_chars = len(text_content)

    try:
        job = await enqueue_text_job(
            redis,
            settings,
            upload_workspace=workspace,
            telegram_user_id=message.from_user.id,
            telegram_chat_id=message.chat.id,
            voice_id=voice_id,
            total_chars=total_chars,
        )

        await state.clear()
        await message.answer(
            f"✅ Задача на генерацию текста добавлена!\n"
            f"Задача: <code>#{job.job_id}</code>\n"
            f"Голос: <b>{voice_name}</b>\n"
            f"Символов: {total_chars}\n"
            f"Позиция в очереди: {job.queue_position}",
            parse_mode="HTML",
            reply_markup=_get_idle_keyboard(),
        )
    except Exception as exc:
        await message.answer(f"❌ Не удалось поставить задачу в очередь: {exc}")
