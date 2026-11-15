"""edge-tts 在线 TTS：合成 MP3，并分别记录“首音”和“整段合成完”。

edge-tts 需要联网（微软在线语音），不调用大模型、不按 token 计费。
未安装/断网时抛 TTSUnavailable，由页面回退 mock 或提示。
"""

from __future__ import annotations

import asyncio
import importlib.util
import threading
import time
from typing import Any

DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_RATE = "-5%"


class TTSUnavailable(RuntimeError):
    """edge-tts 未安装或合成失败。"""


def availability() -> dict:
    if importlib.util.find_spec("edge_tts") is None:
        return {"available": False, "reason": "未安装 edge-tts（运行 deploy/scripts/setup_real_voice.ps1）"}
    return {"available": True, "reason": ""}


def _run_coro(coro: Any) -> Any:
    """在同步服务里跑 edge-tts 协程；兼容当前线程已有事件循环的情况。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


async def _collect(text: str, voice: str, rate: str) -> dict:
    try:
        import edge_tts  # type: ignore
    except ImportError as exc:
        raise TTSUnavailable("未安装 edge-tts，请先运行 deploy/scripts/setup_real_voice.ps1") from exc

    started = time.perf_counter()
    first_audio_ms: float | None = None
    chunks: list[bytes] = []
    try:
        communicate = edge_tts.Communicate(text, voice=voice, rate=rate)
        async for chunk in communicate.stream():
            if chunk.get("type") != "audio":
                continue
            data = chunk.get("data") or b""
            if not data:
                continue
            if first_audio_ms is None:
                first_audio_ms = (time.perf_counter() - started) * 1000.0
            chunks.append(data)
    except TTSUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TTSUnavailable(f"edge-tts 合成失败：{type(exc).__name__}: {exc}") from exc

    audio = b"".join(chunks)
    if not audio:
        raise TTSUnavailable("edge-tts 没有返回音频（检查网络或稍后重试）。")
    return {
        "audio_mp3": audio,
        "first_audio_ms": round(first_audio_ms or 0.0, 2),
        "synthesize_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "bytes": len(audio),
        "voice": voice,
    }


def synthesize(text: str, voice: str = DEFAULT_VOICE, rate: str = DEFAULT_RATE, timeout_s: float = 20.0) -> dict:
    text = (text or "").strip()
    if not text:
        raise TTSUnavailable("待合成的文本为空。")
    try:
        return _run_coro(asyncio.wait_for(_collect(text, voice, rate), timeout=timeout_s))
    except asyncio.TimeoutError as exc:
        raise TTSUnavailable(f"edge-tts 超时（>{timeout_s:.0f}s）：检查网络后重试。") from exc
