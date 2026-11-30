"""
Генерирует data/.config.yaml из переменных окружения Render перед стартом app.py.
Ключи (GEMINI_API_KEY и т.п.) не хранятся в репозитории — только в env vars Render.
"""
import os
import yaml

# Реальный WS-сервер слушает только localhost: наружу смотрит render_ws_proxy.py
# на $PORT (Render его распознаёт как открытый порт надёжно, "голый" websockets — нет).
internal_port = int(os.environ.get("INTERNAL_WS_PORT", "9001"))
gemini_key = os.environ.get("GEMINI_API_KEY", "")

override = {
    "server": {
        "ip": "127.0.0.1",
        "port": internal_port,
        "http_port": 8003,
    },
    "selected_module": {
        "VAD": "SileroVAD",
        "ASR": "VoskASR",
        "LLM": "GeminiLLM",
        "TTS": "EdgeTTS",
        # Память: краткая сводка диалога, которую сам же Gemini и составляет
        # после разговора; хранится локально в data/.memory.yaml.
        # Важно: на Render (free) диск не постоянный — при засыпании/редеплое
        # сервиса память сотрётся. Чтобы она реально "жила", нужен надёжный
        # keep-alive (это как раз то, что должен был делать крон на ps.kz).
        "Memory": "mem_local_short",
        "Intent": "function_call",
    },
    "LLM": {
        "GeminiLLM": {
            "api_key": gemini_key,
            # gemini-2.0-flash (дефолт проекта) снят Google с поддержки.
            # gemini-3.5-flash-lite — проверено напрямую через API, отвечает стабильно.
            "model_name": "gemini-3.5-flash-lite",
        }
    },
    "ASR": {
        "VoskASR": {
            "model_path": "models/vosk-model-small-ru-0.22",
            "output_dir": "tmp/",
        }
    },
    "Memory": {
        "mem_local_short": {
            # Базовый config.yaml ставит сюда "ChatGLMLLM" (type: openai) для
            # сводки памяти отдельной моделью — пакета `openai` у нас нет (не
            # нужен, он требовался только ради этого), и это роняло
            # _initialize_memory() на каждом подключении. Пустая строка здесь
            # означает «использовать основную LLM» (т.е. наш Gemini) — код
            # core/connection.py:_initialize_memory читает именно эту строку.
            "llm": "",
        }
    },
    "TTS": {
        "EdgeTTS": {
            "voice": "ru-RU-SvetlanaNeural",
            # Без этого ключа core/utils/prompt_manager.py молча подставляет "中文"
            # в директиву языка внутри agent-base-prompt.txt — из-за этого бот
            # отвечал по-китайски, несмотря на русский prompt.
            "language": "Russian",
        }
    },
    # Поиск+скачивание трека (SoundCloud/YouTube) иногда укладывается впритык
    # в дефолтные 30с — особенно на бесплатном тарифе Render. Увеличиваем,
    # чтобы play_music не обрывался как раз когда файл уже почти докачан.
    "tool_call_timeout": 60,
    "prompt": (
        "Ты — дружелюбный голосовой помощник по имени Добао, который живёт в "
        "небольшом роботе. Отвечай по-русски, коротко и живо, можно с лёгким юмором. "
        "Не используй списки и форматирование — только обычная разговорная речь."
    ),
    # По умолчанию тут только китайские "退出"/"关闭" — без этого слово "стоп"
    # и т.п. просто уходило бы в обычный чат с ИИ вместо завершения разговора.
    "exit_commands": [
        "стоп",
        "хватит",
        "выключись",
        "закончи",
        "пока",
    ],
}

os.makedirs("data", exist_ok=True)
with open("data/.config.yaml", "w", encoding="utf-8") as f:
    yaml.safe_dump(override, f, allow_unicode=True, sort_keys=False)

print(f"data/.config.yaml written, internal server.port={internal_port}")
