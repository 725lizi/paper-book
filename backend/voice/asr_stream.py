"""流式语音识别：说话过程中就把音频喂给 Vosk，说完只补最后一小段。

为什么需要它：
    整段识别（``asr.recognize_pcm``）是在录音结束之后才开始跑，Vosk 小模型
    大约 0.7 倍实时——孩子说了 3 秒，光识别就要 2 秒多，2 秒门槛从起跑线上
    就不可能达标。改成边说边识别后，识别几乎全部发生在“说”的过程中，
    话音结束到出文字只剩最后一小段的耗时（实测 50~300ms）。

设计：
    - 一个 ``run_id`` 对应一个 ``KaldiRecognizer`` 会话，页面说话时分片上传；
    - ``feed()`` 只喂音频，不阻塞；``final=True`` 时收尾拿全文；
    - 会话有 120 秒 TTL，页面崩了也不会永久占内存；
    - 会话数有上限（``MAX_SESSIONS``），超了淘汰最久没动的那个；
    - 每个会话一把锁，不同 ``run_id`` 之间互不阻塞（否则一个人说话会把
      健康检查、触控请求一起卡住）；
    - 模型复用 ``asr.get_model()`` 的缓存，不重复加载。

口径提醒：这里的 ``text`` 是流式累积结果（词间空格已去掉），和整段识别
结果可能有极个别差异；前端会把它当“最终文本”继续走问答，不需要二次识别。
"""
from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any, Optional

from . import asr as asr_tools

#: 会话空闲多久后清理（秒）
SESSION_TTL_SECONDS = 120.0

#: 同时允许存在的流式会话数上限；超了淘汰最久没被喂的那个
MAX_SESSIONS = 32

#: 单次允许上传的 PCM 上限（16kHz 16bit ≈ 8 秒），防止误传整段超长音频
MAX_CHUNK_BYTES = 16000 * 2 * 8

#: 每个会话最多留多少音频用于“二次整段识别”（16k*2B*30s = 960KB，八个会话也就 8MB）
MAX_SESSION_AUDIO_BYTES = 16000 * 2 * 30

#: 收尾后还能被二次识别的时长（秒）与条数
REDECODE_TTL_SECONDS = 90.0
MAX_REDECODE_CACHE = 8

#: 收尾时最多等后台解码排空多久（秒）。正常情况几十到几百毫秒；超时说明机器太慢
FINAL_WAIT_SECONDS = 20.0


class StreamingASRUnavailable(RuntimeError):
    """Vosk 不可用（没装或模型缺失）。"""


class _Session:
    __slots__ = (
        "recognizer",
        "created_at",
        "touched_at",
        "text",
        "partial",
        "chunks",
        "bytes_fed",
        "confs",
        "pcm",
        "sample_rate",
        "queue",
        "worker",
        "done",
        "error",
        "lock",
    )

    def __init__(self, recognizer: Any) -> None:
        self.recognizer = recognizer
        self.created_at = time.monotonic()
        self.touched_at = self.created_at
        self.text = ""
        self.partial = ""
        self.chunks = 0
        self.bytes_fed = 0
        #: 每个词的置信度（0~1），用来判断“这次识别到底靠不靠谱”
        self.confs: list[float] = []
        #: 留一份原始音频：流式结果为空/置信度太低时，后端可以拿它做一次
        #: 整段重识别（Vosk 整段解码通常更准），不用再让浏览器重传
        self.pcm = bytearray()
        self.sample_rate = 16000
        #: 上传队列 + 后台解码线程：上传立刻返回，解码不堵网络。
        #: 这是“说完话还要干等好几秒”的根因修复——解码再慢也只影响最后收尾。
        self.queue: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self.worker: Optional[threading.Thread] = None
        self.done = threading.Event()
        self.error: Optional[str] = None
        #: 只保护会话内状态（text/chunks/queue 之外的东西）
        self.lock = threading.Lock()


_LOCK = threading.Lock()
_SESSIONS: dict[str, _Session] = {}

#: 收尾后的音频缓存：run_id -> (pcm, sample_rate, 时间戳)，供二次整段识别
_RECENT: dict[str, tuple[bytes, int, float]] = {}

#: 运行计数，用来量化“稳定性”（空结果率、低置信度率、二次识别次数）
_METRICS: dict[str, int] = {
    "finalize": 0,
    "empty": 0,
    "low_confidence": 0,
    "redecode": 0,
    "redecode_improved": 0,
}


def _new_recognizer(sample_rate: int, model_path: Optional[str]) -> Any:
    try:
        from vosk import KaldiRecognizer
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise StreamingASRUnavailable("未安装 vosk，请先 pip install vosk。") from exc
    model = asr_tools.get_model(model_path)
    recognizer = KaldiRecognizer(model, sample_rate)
    try:
        # 打开逐词信息：既能拿到置信度（判断这次识别靠不靠谱），也方便排错
        recognizer.SetWords(True)
    except Exception:  # pragma: no cover - 老版本 vosk 可能没有这个方法
        pass
    return recognizer


def _cleanup_locked(now: float) -> None:
    expired = [
        run_id
        for run_id, session in _SESSIONS.items()
        if now - session.touched_at > SESSION_TTL_SECONDS
    ]
    for run_id in expired:
        session = _SESSIONS.pop(run_id, None)
        if session is not None:
            session.queue.put(None)  # 让后台线程收尾退出


def _make_room_locked() -> None:
    """会话数到上限时，淘汰最久没被喂的那个，避免内存无限增长。"""
    while len(_SESSIONS) >= MAX_SESSIONS:
        oldest = min(_SESSIONS.items(), key=lambda item: item[1].touched_at)
        session = _SESSIONS.pop(oldest[0], None)
        if session is not None:
            session.queue.put(None)


def _normalize_text(text: str) -> str:
    # Vosk 中文结果词间带空格，去掉；英文保留单词间空格
    if any("\u4e00" <= char <= "\u9fff" for char in text):
        return text.replace(" ", "")
    return " ".join(text.split())


def _absorb(session: _Session, raw: str) -> None:
    """把一段识别结果并进会话：文字累加，顺带收集每个词的置信度。"""
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return
    session.text += payload.get("text", "")
    for item in payload.get("result") or []:
        try:
            session.confs.append(float(item.get("conf") or 0.0))
        except (TypeError, ValueError):
            continue


def _start_worker(run_id: str, session: _Session) -> None:
    """每个会话一个后台解码线程：上传只管入队，解码不堵 HTTP。"""
    worker = threading.Thread(
        target=_worker_loop,
        args=(run_id, session),
        name=f"asr-{run_id[:16]}",
        daemon=True,
    )
    session.worker = worker
    worker.start()


def _worker_loop(run_id: str, session: _Session) -> None:
    """按到达顺序逐片解码；收到 None 表示收尾，吐最终文本后置 done。"""
    try:
        while True:
            item = session.queue.get()
            if item is None:
                break
            endpoint_hit = session.recognizer.AcceptWaveform(item)
            partial_raw = session.recognizer.PartialResult()
            result_raw = session.recognizer.Result() if endpoint_hit else "{}"
            with session.lock:
                if endpoint_hit:
                    _absorb(session, result_raw)
                session.partial = _normalize_text(json.loads(partial_raw).get("partial", ""))
                session.chunks += 1
                session.bytes_fed += len(item)
                # 留一份音频（有上限），供“置信度低/没识别出字”时二次整段识别
                if len(session.pcm) < MAX_SESSION_AUDIO_BYTES:
                    session.pcm.extend(item)
        final_raw = session.recognizer.FinalResult()
        with session.lock:
            _absorb(session, final_raw)
            session.partial = ""
    except Exception as exc:  # noqa: BLE001 - 任何解码异常都要让收尾知道
        session.error = f"{type(exc).__name__}: {exc}"
    finally:
        session.done.set()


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

    # 第一步只用全局锁做“查/建会话”，耗时很短的记账，不参与解码
    with _LOCK:
        _cleanup_locked(now)
        session = _SESSIONS.get(run_id)
        if session is None:
            _make_room_locked()
            session = _Session(_new_recognizer(sample_rate, model_path))
            session.sample_rate = sample_rate
            _SESSIONS[run_id] = session
            _start_worker(run_id, session)
        session.touched_at = now

    # 第二步：把音频塞进队列就返回。上传接口不再等解码，
    # 页面因此不会因为“识别慢”而排长队（这是 4~5 秒兜底的根因）。
    session.queue.put(pcm_bytes)

    if final:
        session.queue.put(None)  # 收尾哨兵：让工作线程把 FinalResult 吐出来
        drained = session.done.wait(FINAL_WAIT_SECONDS)
        with _LOCK:
            if _SESSIONS.get(run_id) is session:
                _SESSIONS.pop(run_id, None)
        with session.lock:
            if drained:
                text = _normalize_text(session.text)
                confidence = (
                    round(sum(session.confs) / len(session.confs), 3) if session.confs else None
                )
                _remember_locked(
                    run_id, bytes(session.pcm), session.sample_rate, time.monotonic()
                )
                _METRICS["finalize"] += 1
                if not text.strip():
                    _METRICS["empty"] += 1
                elif confidence is not None and confidence < 0.6:
                    _METRICS["low_confidence"] += 1
            else:
                text = _normalize_text(session.text)
                confidence = None
                _METRICS["empty"] += 1
        return {
            "run_id": run_id,
            "text": text,
            "partial": "",
            "final": True,
            "ok": bool(text.strip()) and drained,
            "confidence": confidence,
            "chunks": session.chunks,
            "audio_ms": round(session.bytes_fed / (sample_rate * 2) * 1000, 1),
            "queued": session.queue.qsize(),
            "timed_out": not drained,
            "error": session.error,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    with session.lock:
        partial = session.partial
        text = _normalize_text(session.text)
        chunks = session.chunks
        audio_ms = round(session.bytes_fed / (sample_rate * 2) * 1000, 1)
    return {
        "run_id": run_id,
        "text": text,
        "partial": partial,
        "final": False,
        "ok": False,
        "confidence": None,
        "chunks": chunks,
        "audio_ms": audio_ms,
        "queued": session.queue.qsize(),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def reset(run_id: str) -> bool:
    """丢弃一个会话（页面取消录音时用）。"""
    with _LOCK:
        session = _SESSIONS.pop(str(run_id or ""), None)
    if session is None:
        return False
    session.queue.put(None)  # 通知工作线程退出
    return True


def _remember_locked(run_id: str, pcm: bytes, sample_rate: int, now: float) -> None:
    """把刚收尾的音频放进短期缓存，并顺手做 TTL / 容量清理。"""
    expired = [
        key for key, (_, _, stamp) in _RECENT.items() if now - stamp > REDECODE_TTL_SECONDS
    ]
    for key in expired:
        _RECENT.pop(key, None)
    while len(_RECENT) >= MAX_REDECODE_CACHE:
        oldest = min(_RECENT.items(), key=lambda item: item[1][2])[0]
        _RECENT.pop(oldest, None)
    if pcm:
        _RECENT[run_id] = (pcm, sample_rate, now)


def redecode(run_id: str) -> dict[str, Any]:
    """对刚收尾的一段话音再做一次“整段识别”。

    使用场景：流式结果是空串，或逐词置信度偏低（多半是断句/丢词）。
    整段解码对同一段音频往往更准，代价是 2 秒左右——宁可这次慢，也不要答错。
    """
    run_id = str(run_id or "").strip()
    now = time.monotonic()
    with _LOCK:
        item = _RECENT.get(run_id)
        if item is not None and now - item[2] > REDECODE_TTL_SECONDS:
            _RECENT.pop(run_id, None)
            item = None
        _METRICS["redecode"] += 1
    if item is None:
        raise ValueError("没有这段语音的缓存（可能已超时），请重新说一遍")
    pcm, sample_rate, _ = item

    import numpy as np

    started = time.perf_counter()
    samples = np.frombuffer(pcm, dtype=np.int16)
    result = asr_tools.recognize_pcm(samples, sample_rate)
    text = str(result.get("text") or "").strip()
    if text:
        _METRICS["redecode_improved"] += 1
    return {
        "run_id": run_id,
        "text": text,
        "engine": result.get("engine"),
        "audio_ms": round(len(pcm) / (sample_rate * 2) * 1000, 1),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def metrics() -> dict[str, Any]:
    """运行计数：用来量化“语音到底稳不稳”。"""
    with _LOCK:
        data = dict(_METRICS)
        data.update(
            {
                "active_sessions": len(_SESSIONS),
                "recent_cached": len(_RECENT),
                "max_sessions": MAX_SESSIONS,
            }
        )
    finalized = data.get("finalize") or 0
    data["empty_rate"] = round(data.get("empty", 0) / finalized, 4) if finalized else None
    data["low_confidence_rate"] = (
        round(data.get("low_confidence", 0) / finalized, 4) if finalized else None
    )
    return data


def active_sessions() -> int:
    with _LOCK:
        _cleanup_locked(time.monotonic())
        return len(_SESSIONS)


def reset_all() -> int:
    """清空全部流式会话与二次识别缓存（冷启动基准测试用）。"""
    with _LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
        recent = len(_RECENT)
        _RECENT.clear()
    for session in sessions:
        session.queue.put(None)
    return len(sessions) + recent


def snapshot() -> dict[str, Any]:
    """给自检脚本/健康检查用的会话概况。"""
    with _LOCK:
        _cleanup_locked(time.monotonic())
        return {
            "active_sessions": len(_SESSIONS),
            "max_sessions": MAX_SESSIONS,
            "session_ttl_seconds": SESSION_TTL_SECONDS,
            "max_chunk_bytes": MAX_CHUNK_BYTES,
            "recent_cached": len(_RECENT),
        }


def warm_up(sample_rate: int = 16000, model_path: Optional[str] = None) -> float:
    """建一个用完即弃的识别器，让模型和底层解码器提前热起来。"""
    started = time.perf_counter()
    _new_recognizer(sample_rate, model_path)
    return round((time.perf_counter() - started) * 1000, 2)