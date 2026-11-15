"""WAV 解码与校验：只接受浏览器录音产生的 16kHz / 16bit / 单声道 WAV。

不引入 numpy：Vosk 接收 PCM 字节，静音判断用标准库 array 即可。
"""

from __future__ import annotations

import base64
import io
import math
import wave
from array import array

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
MAX_AUDIO_BYTES = 12 * 1024 * 1024  # 浏览器一段话约几十 KB，12MB 足够兜底


class AudioFormatError(ValueError):
    """录音格式不符合约定，直接给用户可读的中文原因。"""


def decode_base64_wav(audio_base64: str) -> tuple[bytes, dict]:
    """base64 -> PCM 字节 + 摘要；只接受约定格式，避免把任意二进制喂给 Vosk。"""
    if not isinstance(audio_base64, str) or not audio_base64.strip():
        raise AudioFormatError("录音为空：请按住按钮说一句话再松开。")
    if len(audio_base64) > MAX_AUDIO_BYTES:
        raise AudioFormatError("录音太大（超过 12MB）：请缩短说话时间或检查录音格式。")
    try:
        raw = base64.b64decode(audio_base64, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise AudioFormatError("录音 base64 无效：请重新录制。") from exc
    pcm, meta = decode_wav_bytes(raw)
    return pcm, meta


def decode_wav_bytes(raw: bytes) -> tuple[bytes, dict]:
    """解析 WAV 头并校验采样率/位深/声道；返回原始 PCM 字节。"""
    try:
        with wave.open(io.BytesIO(raw), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
            pcm = handle.readframes(frames)
    except (wave.Error, EOFError) as exc:
        raise AudioFormatError("不是有效的 WAV 录音：请用页面上的按钮重新录制。") from exc

    if channels != CHANNELS:
        raise AudioFormatError(f"录音必须是单声道（当前 {channels} 声道）。")
    if width != SAMPLE_WIDTH:
        raise AudioFormatError(f"录音必须是 16bit（当前 {width * 8}bit）。")
    if rate != SAMPLE_RATE:
        raise AudioFormatError(f"录音采样率必须是 {SAMPLE_RATE}Hz（当前 {rate}Hz）。")
    if not pcm:
        raise AudioFormatError("录音没有音频数据，请重新录制。")
    return pcm, {
        "sample_rate": rate,
        "channels": channels,
        "sample_width": width,
        "duration_ms": round(len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH) * 1000, 1),
        "bytes": len(pcm),
    }


def has_speech(pcm: bytes, threshold: float = 0.01) -> bool:
    """用归一化 RMS 判断是否有人声；纯静音直接拒绝，避免 ASR 返回空文本。"""
    if not pcm:
        return False
    samples = array("h")
    samples.frombytes(pcm)
    if not samples:
        return False
    total = 0
    for value in samples:
        total += float(value) * float(value)
    rms = math.sqrt(total / len(samples)) / 32768.0
    return rms >= threshold
