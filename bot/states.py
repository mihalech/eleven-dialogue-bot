from aiogram.fsm.state import State, StatesGroup


class UploadStates(StatesGroup):
    waiting_for_mode = State()
    # Dialogue flow:
    waiting_for_voice_json = State()
    waiting_for_dialogue_txt = State()
    # Plain text flow:
    waiting_for_text_voice = State()
    waiting_for_text_txt = State()
