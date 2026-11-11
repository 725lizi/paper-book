"""mock TTS：用标准库合成一段真实的 WAV。

作用不是"好听"，而是让浏览器能真的播放音频——这样播放链路、AAC/扬声器延迟、
音频上下文状态这些坑在没接真 TTS 之前就能先暴露出来。
"""

from __future__ import annotations

import io
import math
import wave
from array import array


def synth_wav(text: str, *, sample_rate: int = 24000, max_seconds: float = 4.0) -> bytes:
    text = (text or "你好").strip() or "你好"
    seconds = min(max_seconds, max(0.8, 0.09 * len(text)))
    n = int(sample_rate * seconds)
    seed = sum(ord(c) for c in text)
    base = 200.0 + (seed % 140)

    fade = max(1, int(sample_rate * 0.02))
    samples = array("h")
    for i in range(n):
        t = i / sample_rate
        # 颤音 + 三个谐波，听起来像"哼唱"而不是纯蜂鸣
        f = base * (1.0 + 0.015 * math.sin(2.0 * math.pi * 3.2 * t))
        v = (
            0.34 * math.sin(2.0 * math.pi * f * t)
            + 0.12 * math.sin(2.0 * math.pi * 2.0 * f * t)
            + 0.05 * math.sin(2.0 * math.pi * 3.0 * f * t)
        )
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = max(0.0, (n - i) / fade)
        # 0.28s 一个"音节"包络，模拟说话的一顿一顿
        env *= 0.55 + 0.45 * abs(math.sin(math.pi * min(1.0, (t % 0.28) / 0.28)))
        samples.append(int(max(-1.0, min(1.0, v * env)) * 0.6 * 32767))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def synth_wav_meta(text: str, sample_rate: int = 24000) -> dict:
    data = synth_wav(text, sample_rate=sample_rate)
    return {
        "bytes": len(data),
        "sample_rate": sample_rate,
        "channels": 1,
        "sample_width": 2,
        "duration_ms": round((len(data) - 44) / (sample_rate * 2) * 1000.0, 1),
    }
