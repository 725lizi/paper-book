"""统一语音服务：把"听、想、说"三步串成一次完整的语音问答。

大白话：前面 audio、asr、tts 是三个零件，这一模块把它们组装成一条流水线——
孩子发来一段录音，先解码检查、用 ASR 听成文字，再调用问答逻辑想好答案，
最后用 TTS 把答案念出来，同时把每一步花了多少时间记下来，用来核对企业
要求的"话音结束到 TTS 首音 2 秒以内"。

为了不把语音模块和具体 Agent 绑死，问答逻辑通过一个回调函数 answer_fn 传入：
正式使用时由 InteractionAgent 把自己的 ask 传进来，测试时可以传一个假的。
"""
from __future__ import annotations

import base64
import time
from typing import Any, Callable, Optional

import numpy as np

from . import asr as asr_tools
from . import audio as audio_tools
from . import tts as tts_tools

#: 问答回调的类型：输入问题文字，返回包含 answer 字段的结果
AnswerFn = Callable[[str], dict[str, Any]]


class VoiceService:
    """一次初始化、反复使用的语音服务（模型会自动缓存复用）。"""

    def __init__(
        self,
        model_path: Optional[str] = None,
        voice: str = tts_tools.DEFAULT_VOICE,
        rate: str = tts_tools.DEFAULT_RATE,
    ) -> None:
        self.model_path = model_path
        self.voice = voice
        self.rate = rate

    def handle_voice(
        self,
        audio_base64: str,
        answer_fn: AnswerFn,
    ) -> dict[str, Any]:
        """完整处理一段语音提问，返回识别文字、答案、回答音频和各段计时。"""
        # 起点：录音已经发完（孩子话音结束、后端拿到完整录音）
        pipeline_start = time.perf_counter()

        # 1) 解码并检查录音格式
        pcm, sample_rate = audio_tools.decode_base64_wav(audio_base64)
        recording = audio_tools.wav_summary(pcm, sample_rate)
        samples = audio_tools.to_float(pcm)
        if not audio_tools.has_speech(samples):
            raise audio_tools.AudioFormatError("没有听到说话声，请再试一次。")
        # 去掉首尾静音，让 ASR 只处理有人说话的部分，少算空白
        speech_pcm = np.clip(
            audio_tools.trim_silence(samples) * 32767.0, -32768, 32767
        ).astype(np.int16)

        # 2) ASR：语音转文字（模型常驻缓存，首次加载在服务预热时完成）
        asr_start = time.perf_counter()
        asr_result = asr_tools.recognize_pcm(speech_pcm, sample_rate, self.model_path)
        asr_ms = round((time.perf_counter() - asr_start) * 1000, 2)
        question = asr_result.get("text", "")
        if not question:
            raise audio_tools.AudioFormatError("没有识别出有效文字，请再说清楚一点。")

        # 3) 问答：调用外部传入的问答逻辑
        answer_start = time.perf_counter()
        qa = answer_fn(question)
        answer_ms = round((time.perf_counter() - answer_start) * 1000, 2)
        answer_text = str(qa.get("answer", ""))

        # 4) TTS：把答案合成成声音，区分"首音"和"整段合成完"
        tts_result = tts_tools.synthesize(answer_text, voice=self.voice, rate=self.rate)
        tts_first_ms = float(tts_result["first_audio_ms"])
        tts_full_ms = float(tts_result["synthesize_ms"])
        mp3_bytes = tts_result["audio_mp3"]
        tts_meta = {key: value for key, value in tts_result.items() if key != "audio_mp3"}

        total_ms = round((time.perf_counter() - pipeline_start) * 1000, 2)
        # 企业口径"话音结束→TTS 首音"：ASR + 问答 + TTS 首音
        speech_end_to_first_audio_ms = round(asr_ms + answer_ms + tts_first_ms, 2)

        return {
            "input_modality": "voice",
            "original_question": question,
            "asr": asr_result,
            "answer": answer_text,
            "qa_detail": qa,
            "answer_audio_base64": base64.b64encode(mp3_bytes).decode("ascii"),
            "answer_audio_format": "mp3",
            "tts": tts_meta,
            "recording": recording,
            "timing_ms": {
                "asr": asr_ms,
                "answer": answer_ms,
                "tts_first_audio": tts_first_ms,
                "tts_full": tts_full_ms,
                "speech_end_to_first_audio": speech_end_to_first_audio_ms,
                "total": total_ms,
            },
            "meets_2s_target": speech_end_to_first_audio_ms <= 2000,
        }
