"""本地语音链路：TTS（edge-tts，文字转语音）+ ASR（Vosk，语音转文字）。

大白话：这个包让系统能"听懂孩子说话、也能开口回答"。两个能力都不调用
大语言模型、不按 token 收费——TTS 用免费在线的 edge-tts，ASR 用离线的
Vosk，模型下载到本地后识别不联网。

常用入口：
- VoiceService.handle_voice：一次完整语音问答（推荐，含计时）
- tts.synthesize / synthesize_to_file：只做文字转语音
- asr.recognize_*：只做语音转文字（整段）
- asr_stream.feed：边说边识别的流式会话（首音前只补最后一小段）
- audio.*：WAV 解码、格式校验、静音判断
"""
from . import asr, asr_stream, audio, tts
from .service import VoiceService

__all__ = [
    "VoiceService",
    "asr",
    "asr_stream",
    "audio",
    "tts",
]
