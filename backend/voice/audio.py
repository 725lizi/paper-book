"""音频处理工具：WAV 读写、格式校验和静音判断。

大白话：这一模块不碰任何大模型，只负责"搬运和检查声音"——把前端传来的
录音解码成程序能算的数字、检查格式对不对、判断哪段有人说话、哪段是静音。
后面 ASR 听懂内容、判断"孩子说完话了没有"，都靠这里的基础功能。

约定：内部统一用 16kHz、单声道、16-bit 的 PCM（就是一串表示声音大小的
整数），这也是 Vosk 识别要求的格式。
"""
from __future__ import annotations

import base64
import io
import wave
from typing import Any

import numpy as np

#: 项目统一的录音规格：16 千赫兹、单声道、16 位
TARGET_RATE = 16000
SAMPLE_WIDTH = 2
#: 默认静音判断阈值（归一化后的能量，0~1），低于它算没说话
DEFAULT_SILENCE_THRESHOLD = 0.02
#: 一帧取 25 毫秒，用于分段看能量
FRAME_MS = 25


class AudioFormatError(ValueError):
    """录音格式不符合要求时抛出，错误信息会直接返回给前端。"""


def _wav_to_pcm(buffer: bytes) -> tuple[np.ndarray, int]:
    """把一段 WAV 字节解成 int16 数组和采样率，并校验格式。"""
    try:
        with wave.open(io.BytesIO(buffer), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            raw = handle.readframes(handle.getnframes())
    except wave.Error as exc:
        raise AudioFormatError("不是有效的 WAV 录音。") from exc

    if width != SAMPLE_WIDTH:
        raise AudioFormatError("录音必须是 16-bit WAV。")
    if channels != 1:
        raise AudioFormatError("录音必须是单声道。")
    if rate != TARGET_RATE:
        raise AudioFormatError("录音采样率必须是 16 kHz。")

    pcm = np.frombuffer(raw, dtype=np.int16).copy()
    return pcm, rate


def decode_wav_bytes(data: bytes) -> tuple[np.ndarray, int]:
    """解码 WAV 字节，返回 int16 数组和采样率（已做格式校验）。"""
    return _wav_to_pcm(data)


def read_wav(path: str) -> tuple[np.ndarray, int]:
    """从文件读 WAV，返回 int16 数组和采样率。"""
    return _wav_to_pcm(open(path, "rb").read())


def write_wav(path: str, pcm: np.ndarray, rate: int = TARGET_RATE) -> str:
    """把 int16 数组写成单声道 WAV 文件，返回路径。"""
    pcm = np.asarray(pcm, dtype=np.int16)
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(SAMPLE_WIDTH)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())
    return path


def decode_base64_wav(audio_base64: str) -> tuple[np.ndarray, int]:
    """把前端传来的 base64 WAV 解码成 int16 数组和采样率。"""
    try:
        raw = base64.b64decode(audio_base64, validate=True)
    except Exception as exc:
        raise AudioFormatError("音频 base64 无效。") from exc
    if not raw:
        raise AudioFormatError("录音内容为空。")
    return _wav_to_pcm(raw)


def to_float(pcm: np.ndarray) -> np.ndarray:
    """把 int16 整数（-32768~32767）换算成 -1~1 的小数，方便算能量。"""
    return pcm.astype(np.float32) / 32768.0


def frame_energy(samples: np.ndarray, frame_samples: int) -> np.ndarray:
    """把整段声音切成等长小段，算每段的音量大小（均方根能量）。"""
    if len(samples) == 0:
        return np.zeros(0, dtype=np.float32)
    count = max(1, len(samples) // frame_samples)
    trimmed = samples[: count * frame_samples].reshape(count, frame_samples)
    energy = np.sqrt(np.mean(trimmed.astype(np.float32) ** 2, axis=1))
    return energy


def has_speech(samples: np.ndarray, threshold: float = DEFAULT_SILENCE_THRESHOLD) -> bool:
    """整段里有没有人说话：只要有一小段音量超过阈值就算有。"""
    frame_samples = int(TARGET_RATE * FRAME_MS / 1000)
    energy = frame_energy(samples, frame_samples)
    return bool(np.any(energy > threshold))


def leading_silence_frames(
    samples: np.ndarray,
    threshold: float = DEFAULT_SILENCE_THRESHOLD,
) -> int:
    """数开头有多少段是静音，用来判断孩子什么时候真正开口。"""
    frame_samples = int(TARGET_RATE * FRAME_MS / 1000)
    energy = frame_energy(samples, frame_samples)
    quiet = 0
    for value in energy:
        if value <= threshold:
            quiet += 1
        else:
            break
    return quiet


def trim_silence(
    samples: np.ndarray,
    threshold: float = DEFAULT_SILENCE_THRESHOLD,
) -> np.ndarray:
    """去掉开头和结尾的静音，只留下有人说话的那一段。

    大白话：录音前后往往有一段没声音的空白，识别它们纯属浪费时间。
    这里按每一小段的音量，找到第一个和最后一个有声音的位置，把中间
    有人说话的部分切出来，能让 ASR 少算、更快出结果。
    """
    frame_samples = int(TARGET_RATE * FRAME_MS / 1000)
    energy = frame_energy(samples, frame_samples)
    voiced = np.where(energy > threshold)[0]
    if len(voiced) == 0:
        return samples[:0]
    start = int(voiced[0]) * frame_samples
    end = (int(voiced[-1]) + 1) * frame_samples
    return samples[start:min(end, len(samples))].copy()


def overall_energy(samples: np.ndarray) -> float:
    """整段声音的平均音量，主要用于测试和日志。"""
    if len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))


def wav_summary(pcm: np.ndarray, rate: int) -> dict[str, Any]:
    """给日志用的录音摘要：时长、采样率、平均音量、是否有人声。"""
    samples = to_float(pcm)
    return {
        "sample_rate": rate,
        "samples": int(len(pcm)),
        "duration_seconds": round(len(pcm) / rate, 3),
        "energy": round(overall_energy(samples), 4),
        "has_speech": has_speech(samples),
    }
