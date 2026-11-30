import os
import re
import time
import random
import difflib
import hashlib
import asyncio
import traceback
from pathlib import Path
from core.providers.tts.dto.dto import TTSMessageDTO, SentenceType, ContentType
from plugins_func.register import register_function, ToolType, ActionResponse, Action
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__

DOWNLOAD_SUBDIR = "downloads"
# Render free — диск маленький и общий с остальным контейнером; качаем музыку
# из интернета сколько угодно раз за время жизни контейнера, поэтому старые
# скачанные треки не должны копиться бесконечно. Храним только последние N.
MAX_CACHED_DOWNLOADS = 2

MUSIC_CACHE = {}

play_music_function_desc = {
    "type": "function",
    "function": {
        "name": "play_music",
        "description": "当用户要求播放音乐、歌曲时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "song_name": {
                    "type": "string",
                    "description": "歌曲名称，如果用户没有指定具体歌名则为'random', 明确指定的时返回音乐的名字 示例: ```用户:播放两只老虎\n参数：两只老虎``` ```用户:播放音乐 \n参数：random ```",
                }
            },
            "required": ["song_name"],
        },
    },
}


@register_function("play_music", play_music_function_desc, ToolType.SYSTEM_CTL)
async def play_music(conn: "ConnectionHandler", song_name: str):
    try:
        music_intent = (
            f"播放音乐 {song_name}" if song_name != "random" else "随机播放音乐"
        )
        await handle_music_command(conn, music_intent)
        return ActionResponse(
            action=Action.RECORD, result="指令已接收", response="正在为您播放音乐"
        )
    except Exception as e:
        conn.logger.bind(tag=TAG).error(f"处理音乐意图错误: {e}")
        return ActionResponse(
            action=Action.RESPONSE, result=str(e), response="播放音乐时出错了"
        )


def _extract_song_name(text):
    """从用户输入中提取歌名"""
    for keyword in ["播放音乐"]:
        if keyword in text:
            parts = text.split(keyword)
            if len(parts) > 1:
                return parts[1].strip()
    return None


def _find_best_match(potential_song, music_files):
    """查找最匹配的歌曲"""
    best_match = None
    highest_ratio = 0

    for music_file in music_files:
        song_name = os.path.splitext(music_file)[0]
        ratio = difflib.SequenceMatcher(None, potential_song, song_name).ratio()
        if ratio > highest_ratio and ratio > 0.4:
            highest_ratio = ratio
            best_match = music_file
    return best_match


def get_music_files(music_dir, music_ext):
    music_dir = Path(music_dir)
    music_files = []
    music_file_names = []
    for file in music_dir.rglob("*"):
        # 判断是否是文件
        if file.is_file():
            # 获取文件扩展名
            ext = file.suffix.lower()
            # 判断扩展名是否在列表中
            if ext in music_ext:
                # 添加相对路径
                music_files.append(str(file.relative_to(music_dir)))
                music_file_names.append(
                    os.path.splitext(str(file.relative_to(music_dir)))[0]
                )
    return music_files, music_file_names


def initialize_music_handler(conn: "ConnectionHandler"):
    global MUSIC_CACHE
    if MUSIC_CACHE == {}:
        plugins_config = conn.config.get("plugins", {})
        if "play_music" in plugins_config:
            MUSIC_CACHE["music_config"] = plugins_config["play_music"]
            MUSIC_CACHE["music_dir"] = os.path.abspath(
                MUSIC_CACHE["music_config"].get("music_dir", "./music")  # 默认路径修改
            )
            MUSIC_CACHE["music_ext"] = MUSIC_CACHE["music_config"].get(
                "music_ext", (".mp3", ".wav", ".p3")
            )
            MUSIC_CACHE["refresh_time"] = MUSIC_CACHE["music_config"].get(
                "refresh_time", 60
            )
        else:
            MUSIC_CACHE["music_dir"] = os.path.abspath("./music")
            MUSIC_CACHE["music_ext"] = (".mp3", ".wav", ".p3")
            MUSIC_CACHE["refresh_time"] = 60
        # 获取音乐文件列表
        MUSIC_CACHE["music_files"], MUSIC_CACHE["music_file_names"] = get_music_files(
            MUSIC_CACHE["music_dir"], MUSIC_CACHE["music_ext"]
        )
        MUSIC_CACHE["scan_time"] = time.time()
    return MUSIC_CACHE


async def handle_music_command(conn: "ConnectionHandler", text):
    initialize_music_handler(conn)
    global MUSIC_CACHE

    """处理音乐播放指令"""
    clean_text = re.sub(r"[^\w\s]", "", text).strip()
    conn.logger.bind(tag=TAG).debug(f"检查是否是音乐命令: {clean_text}")

    # 尝试匹配具体歌名
    if os.path.exists(MUSIC_CACHE["music_dir"]):
        if time.time() - MUSIC_CACHE["scan_time"] > MUSIC_CACHE["refresh_time"]:
            # 刷新音乐文件列表
            MUSIC_CACHE["music_files"], MUSIC_CACHE["music_file_names"] = (
                get_music_files(MUSIC_CACHE["music_dir"], MUSIC_CACHE["music_ext"])
            )
            MUSIC_CACHE["scan_time"] = time.time()

        potential_song = _extract_song_name(clean_text)
        if potential_song:
            best_match = _find_best_match(potential_song, MUSIC_CACHE["music_files"])
            if best_match:
                conn.logger.bind(tag=TAG).info(f"找到最匹配的歌曲: {best_match}")
                await play_local_music(conn, specific_file=best_match)
                return True

            # Локально нет такой песни — пробуем скачать из интернета (YouTube) через yt-dlp.
            # Скачивание может занять несколько секунд — сразу говорим об этом, а не молчим.
            conn.tts.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.MIDDLE,
                    content_type=ContentType.TEXT,
                    content_detail=_get_searching_prompt(potential_song),
                )
            )
            downloaded = await fetch_music_from_internet(conn, potential_song)
            if downloaded:
                await play_local_music(conn, specific_file=downloaded)
                return True
            # Скачать не получилось — честно сказать об этом, а не включать что попало.
            conn.tts.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.LAST,
                    content_type=ContentType.TEXT,
                    content_detail=f"Не получилось найти «{potential_song}», извини.",
                )
            )
            return True
    # 检查是否是通用播放音乐命令
    await play_local_music(conn)
    return True


def _get_searching_prompt(song_name: str) -> str:
    clean_name = os.path.splitext(song_name)[0]
    prompts = [
        f"Секунду, ищу «{clean_name}»...",
        f"Сейчас найду «{clean_name}», подожди чуть-чуть...",
        f"Ищу трек «{clean_name}», это займёт пару секунд...",
    ]
    return random.choice(prompts)


def _cleanup_old_downloads(conn: "ConnectionHandler", keep: int) -> None:
    """Удаляет самые старые скачанные треки в downloads/, оставляя не больше
    `keep` файлов — играющийся сейчас трек не трогаем (он только что
    скачан и окажется среди самых новых по mtime)."""
    global MUSIC_CACHE
    downloads_dir = os.path.join(MUSIC_CACHE["music_dir"], DOWNLOAD_SUBDIR)
    try:
        files = [
            os.path.join(downloads_dir, f)
            for f in os.listdir(downloads_dir)
            if f.lower().endswith(".mp3")
        ]
        files.sort(key=os.path.getmtime, reverse=True)
        for old_path in files[keep:]:
            os.remove(old_path)
            rel = os.path.relpath(old_path, MUSIC_CACHE["music_dir"])
            if rel in MUSIC_CACHE["music_files"]:
                idx = MUSIC_CACHE["music_files"].index(rel)
                MUSIC_CACHE["music_files"].pop(idx)
                MUSIC_CACHE["music_file_names"].pop(idx)
            conn.logger.bind(tag=TAG).info(f"Удалён старый скачанный трек: {rel}")
    except Exception as e:
        conn.logger.bind(tag=TAG).warning(f"Не удалось почистить downloads/: {e}")


async def fetch_music_from_internet(conn: "ConnectionHandler", song_name: str) -> str | None:
    """Качает трек по названию через yt-dlp (поиск на YouTube), кладёт в
    music_dir/downloads и возвращает относительный путь. Повторные запросы
    того же названия берутся из уже скачанного кэша (не качаем заново)."""
    global MUSIC_CACHE
    safe_name = re.sub(r"[^\w\-]+", "_", song_name, flags=re.UNICODE).strip("_") or "track"
    digest = hashlib.md5(song_name.encode("utf-8")).hexdigest()[:8]
    rel_path = os.path.join(DOWNLOAD_SUBDIR, f"{safe_name}_{digest}.mp3")
    abs_path = os.path.join(MUSIC_CACHE["music_dir"], rel_path)

    if os.path.exists(abs_path):
        conn.logger.bind(tag=TAG).info(f"Трек уже скачан ранее: {rel_path}")
        return rel_path

    os.makedirs(os.path.dirname(abs_path), exist_ok=True)

    def _download():
        import yt_dlp

        outtmpl = abs_path.removesuffix(".mp3")
        base_opts = {
            "format": "bestaudio/best",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "outtmpl": outtmpl + ".%(ext)s",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "128",
                }
            ],
        }
        # YouTube блокирует скачивание с датацентровых IP (Render и т.п.) ошибкой
        # "Sign in to confirm you're not a bot" — SoundCloud такой защиты не имеет
        # и отдаёт результаты надёжно, поэтому он в приоритете; YouTube оставлен
        # как запасной вариант на случай, если на SoundCloud трека не нашлось.
        last_error = None
        for search_prefix in ("scsearch1", "ytsearch1"):
            try:
                with yt_dlp.YoutubeDL({**base_opts, "default_search": search_prefix}) as ydl:
                    ydl.extract_info(song_name, download=True)
                return
            except Exception as e:
                last_error = e
                conn.logger.bind(tag=TAG).warning(
                    f"{search_prefix} не нашёл/не скачал {song_name!r}: {e}"
                )
                continue
        raise last_error

    try:
        conn.logger.bind(tag=TAG).info(f"Качаю из интернета: {song_name!r}")
        await asyncio.to_thread(_download)
        if not os.path.exists(abs_path):
            conn.logger.bind(tag=TAG).error(f"yt-dlp отработал, но файл не найден: {abs_path}")
            return None
        # Обновляем список файлов, чтобы скачанный трек сразу стал виден при следующем совпадении.
        MUSIC_CACHE["music_files"].append(rel_path)
        MUSIC_CACHE["music_file_names"].append(os.path.splitext(rel_path)[0])
        _cleanup_old_downloads(conn, keep=MAX_CACHED_DOWNLOADS)
        return rel_path
    except Exception as e:
        conn.logger.bind(tag=TAG).error(f"Не удалось скачать трек {song_name!r}: {e}")
        return None


def _get_random_play_prompt(song_name):
    """Короткая фраза перед включением трека — без пути к файлу и хэша,
    только чистое название (берём последний сегмент пути и убираем
    _<8 hex> суффикс, который добавляется при скачивании из интернета)."""
    clean_name = os.path.splitext(os.path.basename(song_name))[0]
    clean_name = re.sub(r"_[0-9a-f]{8}$", "", clean_name).replace("_", " ")
    prompts = [
        f"Включаю «{clean_name}»",
        f"Сейчас сыграю «{clean_name}»",
        f"Вот и «{clean_name}»",
        f"Погнали, «{clean_name}»",
    ]
    return random.choice(prompts)


async def play_local_music(conn: "ConnectionHandler", specific_file=None):
    global MUSIC_CACHE
    """播放本地音乐文件"""
    try:
        if not os.path.exists(MUSIC_CACHE["music_dir"]):
            conn.logger.bind(tag=TAG).error(
                f"音乐目录不存在: " + MUSIC_CACHE["music_dir"]
            )
            return

        # 确保路径正确性
        if specific_file:
            selected_music = specific_file
            music_path = os.path.join(MUSIC_CACHE["music_dir"], specific_file)
        else:
            if not MUSIC_CACHE["music_files"]:
                conn.logger.bind(tag=TAG).error("未找到MP3音乐文件")
                return
            selected_music = random.choice(MUSIC_CACHE["music_files"])
            music_path = os.path.join(MUSIC_CACHE["music_dir"], selected_music)

        if not os.path.exists(music_path):
            conn.logger.bind(tag=TAG).error(f"选定的音乐文件不存在: {music_path}")
            return
        text = _get_random_play_prompt(selected_music)
        conn.tts.store_tts_text(conn.sentence_id, text)
        # conn.dialogue.put(Message(role="assistant", content=text))

        if conn.intent_type == "intent_llm":
            conn.tts.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.FIRST,
                    content_type=ContentType.ACTION,
                )
            )
        conn.tts.tts_text_queue.put(
            TTSMessageDTO(
                sentence_id=conn.sentence_id,
                sentence_type=SentenceType.MIDDLE,
                content_type=ContentType.TEXT,
                content_detail=text,
            )
        )
        conn.tts.tts_text_queue.put(
            TTSMessageDTO(
                sentence_id=conn.sentence_id,
                sentence_type=SentenceType.MIDDLE,
                content_type=ContentType.FILE,
                content_file=music_path,
            )
        )
        if conn.intent_type == "intent_llm":
            conn.tts.tts_text_queue.put(
                TTSMessageDTO(
                    sentence_id=conn.sentence_id,
                    sentence_type=SentenceType.LAST,
                    content_type=ContentType.ACTION,
                )
            )

    except Exception as e:
        conn.logger.bind(tag=TAG).error(f"播放音乐失败: {str(e)}")
        conn.logger.bind(tag=TAG).error(f"详细错误: {traceback.format_exc()}")
