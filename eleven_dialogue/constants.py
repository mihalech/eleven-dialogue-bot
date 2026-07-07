from pathlib import Path


API_URL = "https://api.elevenlabs.io/v1/text-to-dialogue"
USER_URL = "https://api.elevenlabs.io/v1/user"
VOICES_URL = "https://api.elevenlabs.io/v2/voices"

DEFAULT_DIALOGUE_FILE = Path("input/dialogue.txt")
DEFAULT_VOICES_FILE = Path("config/voice.json")
DEFAULT_API_KEYS_FILE = Path("config/api_eleven.txt")
DEFAULT_PROXIES_FILE = Path("config/proxies.txt")
DEFAULT_OUT_DIR = Path("audio")

DEFAULT_MODEL_ID = "eleven_v3"
DEFAULT_OUTPUT_FORMAT = "mp3_44100_128"
DEFAULT_LANGUAGE_CODE = "en"
DEFAULT_TIMEOUT = 90
DEFAULT_RETRIES = 5
DEFAULT_SLEEP_BETWEEN_REQUESTS = 0.3

# ElevenLabs рекомендует держать суммарный объём inputs[].text не выше 2000 символов.
# Оставляем запас под валидацию API.
DEFAULT_MAX_CHARS_PER_REQUEST = 1800
MAX_UNIQUE_VOICES_PER_REQUEST = 10

RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}

# Параметры скачки аудио
DEFAULT_MAX_DOWNLOAD_RETRIES = 3  # Максимум 3 попытки скачивания одного участка
DOWNLOAD_TIMEOUT_THRESHOLD = 20  # Секунд - порог для повторной попытки скачивания
