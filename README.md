# ElevenLabs Dialogue Telegram Bot

Telegram-бот принимает `voice.json`, затем `dialogue.txt`, ставит задачу в Redis Stream и отправляет пользователю `scene_N.mp3` сразу после готовности каждой сцены.

## Архитектура

```text
Telegram user
    ↓
tg_bot (aiogram 3)
    ↓
Redis Streams
    ↓
dialogue_worker
    ↓
ElevenLabs API
    ↓
storage/workspaces/<job_id>/audio/scene_N.mp3
    ↓
Redis event
    ↓
tg_bot sends scene_N.mp3
```

В первой версии запускается один worker. Несколько пользователей могут одновременно отправлять задачи: Redis сохраняет очередь, а отдельные workspace-папки не дают файлам пересекаться.

## Подготовка

Создай локальные файлы:

```bash
cp .env.example .env
cp config/api_eleven.example.txt config/api_eleven.txt
cp config/proxies.example.txt config/proxies.txt
```

Заполни:

- `.env`
- `config/api_eleven.txt`
- `config/proxies.txt`, если прокси используются

В `.env` обязательно укажи:

```env
BOT_TOKEN=...
ALLOWED_USER_IDS=123456789,987654321
```

`ALLOWED_USER_IDS` — whitelist Telegram ID. При пустом значении бот не запустится.

## Запуск через Docker Compose

```bash
docker compose up -d --build
```

Логи:

```bash
docker compose logs -f tg_bot
docker compose logs -f dialogue_worker
```

Остановка:

```bash
docker compose down
```

## Команды бота

```text
/start   начать загрузку файлов
/new     начать новую загрузку
/status  показать статус последней задачи
/cancel  отменить загрузку или запросить отмену задачи
/help    показать справку
```

## Пользовательский сценарий

```text
/start
→ отправить voice.json
→ отправить dialogue.txt
→ получить scene_1.mp3
→ получить scene_2.mp3
→ ...
```

## Redis Streams

```text
dialogue:jobs    очередь задач
dialogue:events  события от worker-а для Telegram-бота
dialogue:queue   sorted set для позиции в очереди
```

## Локальный CLI генератора

Старый запуск сохранён:

```bash
python dialogue.py --dry-run
python dialogue.py
```

Для CLI подготовь локальные файлы, описанные в `config/*.example.*` и `input/dialogue.example.txt`.

## Безопасность

Не добавляй в Git:

```text
.env
config/api_eleven.txt
config/proxies.txt
storage/
```

Перед push проверь:

```bash
git status --short --ignored
git grep --cached -n "sk_"
```

В проект также добавлен `.dockerignore`: реальные ключи, прокси, `.env` и runtime-файлы не попадут внутрь Docker-образа при `docker compose build`.

В Git могут оставаться только фейковые значения из `.example`-файлов.

Для ответа `detected_unusual_activity` worker завершает текущую задачу ошибкой после удаления проблемной пары из локальных активных файлов. Для обычного невалидного `401` генератор удаляет пару и продолжает со следующим ключом.
