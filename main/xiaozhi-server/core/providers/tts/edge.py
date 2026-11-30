import os
import uuid
import asyncio
import edge_tts
from datetime import datetime
from config.logger import setup_logging
from core.providers.tts.base import TTSProviderBase

TAG = __name__
logger = setup_logging()


class TTSProvider(TTSProviderBase):
    TTS_PARAM_CONFIG = [
        ("ttsVolume", "volume", 0, 100, 50, int),
        ("ttsRate", "speech_rate", -100, 100, 0, int),
        ("ttsPitch", "pitch_rate", -100, 100, 0, int),
    ]

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        if config.get("private_voice"):
            self.voice = config.get("private_voice")
        else:
            self.voice = config.get("voice")
        self.audio_file_type = config.get("format", "mp3")

        volume = config.get("volume", "50")
        self.volume = int(volume) if volume else 50

        speech_rate = config.get("rate", "0")
        self.speech_rate = int(speech_rate) if speech_rate else 0

        pitch_rate = config.get("pitch", "0")
        self.pitch_rate = int(pitch_rate) if pitch_rate else 0

        # 应用百分比调整
        self._apply_percentage_params(config)

        self.edge_rate = f"{self.speech_rate:+}%"
        self.edge_volume = f"{self.volume:+}%"
        self.edge_pitch = f"{self.pitch_rate:+}Hz"

        # EdgeTTS (особенно с датацентровых IP, как у Render) иногда рвёт
        # соединение "The service closed the connection before sending any
        # audio" — это известная проблема именно конкретного голоса/шарда,
        # а не сервиса целиком. Поэтому при сбое сразу пробуем другой голос,
        # не дожидаясь долгого внешнего ретрая в base.py.
        configured_fallbacks = config.get("fallback_voices", [])
        default_fallbacks = ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"]
        self.fallback_voices = [
            v for v in (configured_fallbacks or default_fallbacks) if v != self.voice
        ]
        self.per_attempt_timeout = float(config.get("attempt_timeout", 8))

    def generate_filename(self, extension=".mp3"):
        return os.path.join(
            self.output_file,
            f"tts-{datetime.now().date()}@{uuid.uuid4().hex}{extension}",
        )

    async def _synthesize_once(self, voice, text, output_file):
        communicate = edge_tts.Communicate(
            text,
            voice=voice,
            rate=self.edge_rate,
            volume=self.edge_volume,
            pitch=self.edge_pitch,
        )
        if output_file:
            # 确保目录存在并创建空文件
            os.makedirs(os.path.dirname(output_file), exist_ok=True)
            with open(output_file, "wb"):
                pass

            got_audio = False
            # 流式写入音频数据
            with open(output_file, "ab") as f:  # 改为追加模式避免覆盖
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":  # 只处理音频数据块
                        f.write(chunk["data"])
                        got_audio = True
            if not got_audio:
                raise Exception("no audio chunks received")
            return None
        else:
            # 返回音频二进制数据
            audio_bytes = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes += chunk["data"]
            if not audio_bytes:
                raise Exception("no audio chunks received")
            return audio_bytes

    async def text_to_speak(self, text, output_file):
        last_error = None
        for attempt_voice in [self.voice, *self.fallback_voices]:
            try:
                return await asyncio.wait_for(
                    self._synthesize_once(attempt_voice, text, output_file),
                    timeout=self.per_attempt_timeout,
                )
            except Exception as e:
                last_error = e
                if attempt_voice != self.voice:
                    logger.bind(tag=TAG).warning(
                        f"EdgeTTS резервный голос {attempt_voice} тоже не сработал: {e}"
                    )
                if output_file and os.path.exists(output_file):
                    os.remove(output_file)
                continue
        # Все голоса (основной + резервные) не сработали.
        raise Exception(f"Edge TTS请求失败: {last_error}")
