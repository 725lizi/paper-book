"""真实语音服务（自包含）：Vosk ASR + 现有 Router 回答 + 可选 edge-tts TTS。

与 main 的 backend/voice 接口对齐，但不依赖 backend 包，保证 电子-崔铭阳/
在 feature/cui 上可以独立运行；关闭或缺少依赖时服务端返回 503，页面回退 mock。

两种用法：
- handle_voice：上传完整 WAV，一次完成 ASR → 回答 → TTS（兼容旧流程）
- handle_question：只做「回答 → TTS」，ASR 由页面边说话边流式完成（低延迟路径）
"""

from __future__ import annotations

import base64
import time
from typing import Any, Callable

from . import asr as asr_tools
from . import tts as tts_tools
from . import wav as wav_tools

AnswerFn = Callable[[str], dict[str, Any]]

#: 这些 provider 说明回答没有走真实模型，整条链路只能标 mixed
_MOCK_PROVIDERS = {"", "unknown", "local_mock", "mock", "cache", "static"}


def availability(config: dict | None = None) -> dict:
    """真实语音是否就绪：ASR 与 TTS 都可用才算 available（browser TTS 只查 ASR）。"""
    cfg = config or {}
    asr_cfg = cfg.get("asr") or {}
    asr_state = asr_tools.availability(asr_cfg.get("model_path"))
    engine = str((cfg.get("tts") or {}).get("engine") or "edge-tts").lower()
    tts_state = {"available": True, "reason": ""} if engine == "browser" else tts_tools.availability()
    reasons = [reason for reason in (asr_state.get("reason"), tts_state.get("reason")) if reason]
    return {
        "available": bool(asr_state.get("available") and tts_state.get("available")),
        "reasons": reasons,
        "asr": asr_state,
        "tts": tts_state,
        "tts_engine": engine,
    }


class RealVoiceService:
    """一次真实语音问答：解码 → 静音检查 → ASR → 回答 → TTS，并给分环节耗时。"""

    def __init__(
        self,
        config: dict | None = None,
        *,
        recognizer: Callable[..., dict] | None = None,
        synthesizer: Callable[..., dict] | None = None,
    ) -> None:
        self.config = config or {}
        self.recognizer = recognizer or asr_tools.recognize_pcm
        self.synthesizer = synthesizer or tts_tools.synthesize
        self.tts_engine = str((self.config.get("tts") or {}).get("engine") or "edge-tts").lower()

    def _answer(self, question: str, answer_fn: AnswerFn) -> dict:
        answer_start = time.perf_counter()
        qa = answer_fn(question) or {}
        answer_ms = round((time.perf_counter() - answer_start) * 1000.0, 2)
        answer = str(qa.get("text") or qa.get("answer") or "").strip()
        if not answer:
            raise RuntimeError("问答没有返回可播文本。")
        provider = str(qa.get("provider") or "unknown")
        degraded = bool(qa.get("degraded"))
        real_llm = provider not in _MOCK_PROVIDERS and not degraded
        return {
            "text": answer,
            "provider": provider,
            "degraded": degraded,
            "backend": "real" if real_llm else "mixed",
            "backend_reason": "" if real_llm else f"回答提供方为 {provider or '未知'}" + ("（已降级）" if degraded else ""),
            "llm_ms": answer_ms,
        }

    def handle_question(self, question: str, answer_fn: AnswerFn, *, run_id: str | None = None) -> dict:
        """ASR 已由流式接口完成，这里只回答 + TTS；browser 引擎返回文本，由页面播放。"""
        question = (question or "").strip()
        if not question:
            raise ValueError("问题文本为空")
        started = time.perf_counter()
        qa = self._answer(question, answer_fn)
        tts_engine = self.tts_engine
        audio = b""
        timing = {
            "asr": 0.0,
            "llm": qa["llm_ms"],
            "tts_first_audio": 0.0,
            "tts_full": 0.0,
            "e2e_server": qa["llm_ms"],
            "total": 0.0,
        }
        if tts_engine != "browser":
            tts_cfg = self.config.get("tts") or {}
            tts_result = self.synthesizer(
                qa["text"],
                voice=str(tts_cfg.get("voice") or tts_tools.DEFAULT_VOICE),
                rate=str(tts_cfg.get("rate") or tts_tools.DEFAULT_RATE),
            )
            audio = tts_result.get("audio_mp3") or b""
            timing["tts_first_audio"] = round(float(tts_result.get("first_audio_ms") or 0.0), 2)
            timing["tts_full"] = round(float(tts_result.get("synthesize_ms") or 0.0), 2)
            timing["e2e_server"] = round(timing["llm"] + timing["tts_first_audio"], 2)
        timing["total"] = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "ok": True,
            "run_id": run_id or "",
            "original_question": question,
            "text": qa["text"],
            "provider": qa["provider"],
            "degraded": qa["degraded"],
            "audio_base64": base64.b64encode(audio).decode("ascii") if audio else "",
            "audio_format": "mp3" if audio else "none",
            "tts_engine": tts_engine,
            "recording": {},
            "backend": qa["backend"],
            "backend_reason": qa["backend_reason"],
            "timing_ms": timing,
        }

    def handle_voice(self, audio_base64: str, answer_fn: AnswerFn, *, run_id: str | None = None) -> dict:
        started = time.perf_counter()
        pcm, recording = wav_tools.decode_base64_wav(audio_base64)
        if not wav_tools.has_speech(pcm):
            raise wav_tools.AudioFormatError("没有听到说话声：请靠近麦克风再说一次。")

        asr_cfg = self.config.get("asr") or {}
        sample_rate = int(asr_cfg.get("sample_rate") or wav_tools.SAMPLE_RATE)
        asr_start = time.perf_counter()
        asr_result = self.recognizer(pcm, sample_rate=sample_rate, model_path=asr_cfg.get("model_path"))
        asr_ms = round((time.perf_counter() - asr_start) * 1000.0, 2)
        question = str(asr_result.get("text") or "").strip()
        if not question:
            raise asr_tools.ASRUnavailable("没有识别出有效文字：请说清楚一点再试。")

        qa = self._answer(question, answer_fn)
        tts_cfg = self.config.get("tts") or {}
        audio = b""
        timing = {
            "asr": asr_ms,
            "llm": qa["llm_ms"],
            "tts_first_audio": 0.0,
            "tts_full": 0.0,
            "e2e_server": round(asr_ms + qa["llm_ms"], 2),
            "total": 0.0,
        }
        if self.tts_engine != "browser":
            tts_result = self.synthesizer(
                qa["text"],
                voice=str(tts_cfg.get("voice") or tts_tools.DEFAULT_VOICE),
                rate=str(tts_cfg.get("rate") or tts_tools.DEFAULT_RATE),
            )
            audio = tts_result.get("audio_mp3") or b""
            timing["tts_first_audio"] = round(float(tts_result.get("first_audio_ms") or 0.0), 2)
            timing["tts_full"] = round(float(tts_result.get("synthesize_ms") or 0.0), 2)
            timing["e2e_server"] = round(asr_ms + qa["llm_ms"] + timing["tts_first_audio"], 2)
        timing["total"] = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "ok": True,
            "run_id": run_id or "",
            "original_question": question,
            "text": qa["text"],
            "provider": qa["provider"],
            "degraded": qa["degraded"],
            "audio_base64": base64.b64encode(audio).decode("ascii") if audio else "",
            "audio_format": "mp3" if audio else "none",
            "tts_engine": self.tts_engine,
            "recording": recording,
            "backend": qa["backend"],
            "backend_reason": qa["backend_reason"],
            "timing_ms": timing,
        }
