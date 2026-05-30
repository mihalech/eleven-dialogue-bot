from aiogram.fsm.state import State, StatesGroup


class UploadStates(StatesGroup):
    waiting_for_voice_json = State()
    waiting_for_dialogue_txt = State()
