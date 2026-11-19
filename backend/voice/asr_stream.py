"""流式语音识别：说话过程中就把音频喂给 Vosk，说完只补最后一小段。

为什么需要它：
    整段识别（``asr.recognize_pcm``）是在录音结束之后才开始跑，Vosk 小模型
    大约 0.7 倍实时——孩子说了 3 秒，光识别就要 2 秒多，2 秒门槛从起跑线上
    就不可能达标。改成边说边识别后，识别几乎全部发生在“说”的过程中，
    话音结束到出文字只剩最后一小段的耗时（实测 100~300ms）。

设计：
    - 一个 ``run_id`` 对应一个 ``KaldiRecognizer`` 会话，页面说话时分片上传；
    - ``feed()`` 只喂音频，不阻塞；``final=True`` 时收尾拿全文；
    - 会话有 120 秒 TTL，页面崩了也不会永久占内存；
    - 模型复用 ``asr.get_model()`` 的缓存，不重复加载。

口径提醒：这里的 ``text`` 是流式累积结果（词间空格已去掉），和整段识别
结果可能有极个别差异；前端会把它当“最终文本”继续走问答，不需要二次识别。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Optional

from . import asr as asr_tools

#: 会话空闲多久后清理（秒）
SESSION_TTL_SECONDS = 120.0

#: 单次允许上传的 PCM 上限（16kHz 16bit ≈ 8 秒），防止误传整段超长音频
MAX_CHUNK_BYTES = 16000 * 2 * 8


class StreamingASRUnavailable(RuntimeError):
    """Vosk 不可用（没装或模型缺失）。"""


class _Session:
    __slots__ = ("recognizer", "created_at", "touched_at", "text", "chunks", "bytes_fed")

    def __init__(self, recognizer: Any) -> None:
        self.recognizer = recognizer
        self.created_at = time.monotonic()
        self.touched_at = self.created_at
        self.text = ""
        self.chunks = 0
        self.bytes_fed = 0


_LOCK = threading.Lock()
_SESSIONS: dict[str, _Session] = {}


def _new_recognizer(sample_rate: int, model_path: Optional[str]) -> Any:
    try:
        from vosk import KaldiRecognizer
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise StreamingASRUnavailable("未安装 vosk，请先 pip install vosk。") from exc
    model = asr_tools.get_model(model_path)
    return KaldiRecognizer(model, sample_rate)


def _cleanup_locked(now: float) -> None:
    expired = [
        run_id
        for run_id, session in _SESSIONS.items()
        if now - session.touched_at > SESSION_TTL_SECONDS
    ]
    for run_id in expired:
        _SESSIONS.pop(run_id, None)


def _normalize_text(text: str) -> str:
    # Vosk 中文结果词间带空格，去掉；英文保留单词间空格
    if any("\u4e00" <= char <= "\u9fff" for char in text):
        return text.replace(" ", "")
    return " ".join(text.split())


def feed(
    run_id: str,
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    final: bool = False,
    model_path: Optional[str] = None,
) -> dict[str, Any]:
    """喂一段 16bit 单声道 PCM；返回当前累计文本与是否收尾。"""
    run_id = str(run_id or "").strip()
    if not run_id:
        raise ValueError("run_id 不能为空")
    if not pcm_bytes:
        raise ValueError("pcm 不能为空")
    if len(pcm_bytes) > MAX_CHUNK_BYTES:
        raise ValueError(f"单次分片不能超过 {MAX_CHUNK_BYTES} 字节")
    if len(pcm_bytes) % 2 != 0:
        raise ValueError("PCM 必须是 16bit（字节数为偶数）")

    started = time.perf_counter()
    now = time.monotonic()
    with _LOCK:
        _cleanup_locked(now)
        session = _SESSIONS.get(run_id)
        if session is None:
            session = _Session(_new_recognizer(sample_rate, model_path))
            _SESSIONS[run_id] = session
        session.touched_at = now
        recognizer = session.recognizer

        # AcceptWaveform 在检测到一句结束时返回 True，此时取一次 Result
        endpoint_hit = recognizer.AcceptWaveform(pcm_bytes)
        if endpoint_hit:
            session.text += json.loads(recognizer.Result()).get("text", "")
        partial_text = json.loads(recognizer.PartialResult()).get("partial", "")
        if final:
            session.text += json.loads(recognizer.FinalResult()).get("text", "")
            partial_text = ""
        session.chunks += 1
        session.bytes_fed += len(pcm_bytes)
        text = _normalize_text(session.text)
        chunks = session.chunks
        fed_ms = round(session.bytes_fed / (sample_rate * 2) * 1000, 1)
        if final:
            _SESSIONS.pop(run_id, None)

    return {
        "run_id": run_id,
        "text": text,
        "partial": _normalize_text(partial_text),
        "final": bool(final),
        "chunks": chunks,
        "audio_ms": fed_ms,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def reset(run_id: str) -> bool:
    """丢弃一个会话（页面取消录音时用）。"""
    with _LOCK:
        return _SESSIONS.pop(str(run_id or ""), None) is not None


def active_sessions() -> int:
    with _LOCK:
        _cleanup_locked(time.monotonic())
        return len(_SESSIONS)


def warm_up(sample_rate: int = 16000, model_path: Optional[str] = None) -> float:
    """建一个用完即弃的识别器，让模型和底层解码器提前热起来。"""
    started = time.perf_counter()
    _new_recognizer(sample_rate, model_path)
    return round((time.perf_counter() - started) * 1000, 2)