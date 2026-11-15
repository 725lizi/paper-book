"""可选真实语音链路：Vosk 中文 ASR + edge-tts TTS（自包含，不依赖 backend）。

入口：
- RealVoiceService.handle_voice：一次真实语音问答（含分环节耗时）
- availability：检查 vosk / 模型 / edge-tts 是否就绪
"""

from . import asr, tts, wav
from .service import RealVoiceService, availability

__all__ = ["RealVoiceService", "availability", "asr", "tts", "wav"]
