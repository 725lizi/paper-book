"""语音链路离线验证：不联网、不依赖真实模型，用 mock 验证全链路逻辑。

大白话：这个测试不真的去微软合成声音、也不真的加载 40MB 的识别模型，
而是用"假零件"顶替它们，专门检查我们自己写的编排逻辑对不对——音频格式
校验、静音判断、识别结果拼接、问答和 TTS 怎么串、延迟字段怎么算。
这样别人刚 clone 仓库、还没下载模型时也能直接跑，结果稳定可复现。

运行：pytest tests/test_voice_offline.py 或直接 python tests/test_voice_offline.py
"""
import base64
import io
import json
import os
import sys
import tempfile
import types
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def run_checks() -> list[str]:
    import numpy as np

    failures: list[str] = []

    def check(label: str, cond: bool) -> None:
        print(("PASS" if cond else "FAIL") + " - " + label)
        if not cond:
            failures.append(label)

    # ---------- 构造测试用 WAV ----------
    def make_wav(pcm: np.ndarray, rate: int = 16000) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(np.asarray(pcm, dtype=np.int16).tobytes())
        return buf.getvalue()

    # 一段有明显能量的"人声"（交替高低振幅，保证超过静音阈值）
    loud_pcm = (np.tile(np.array([20000, -20000], dtype=np.int16), 4000))
    wav_bytes = make_wav(loud_pcm)
    wav_b64 = base64.b64encode(wav_bytes).decode("ascii")

    # ========== 1. audio 音频工具（真实计算）==========
    from backend.voice import audio  # noqa: E402

    pcm, rate = audio.decode_wav_bytes(wav_bytes)
    check("WAV 解码采样率 16k", rate == 16000)
    check("WAV 解码样本数一致", len(pcm) == len(loud_pcm))

    # 格式校验：错误采样率 / 位深 / 声道
    bad_rate = make_wav(loud_pcm, 8000)
    try:
        audio.decode_wav_bytes(bad_rate)
        check("非16k采样率报错", False)
    except audio.AudioFormatError:
        check("非16k采样率报错", True)

    # 非法 base64 / 非 WAV
    try:
        audio.decode_base64_wav("@@@notbase64")
        check("非法base64报错", False)
    except audio.AudioFormatError:
        check("非法base64报错", True)
    try:
        audio.decode_wav_bytes(b"not a wav")
        check("非WAV内容报错", False)
    except audio.AudioFormatError:
        check("非WAV内容报错", True)

    # 静音判断
    floats = audio.to_float(loud_pcm)
    check("int16转float范围", abs(float(np.max(np.abs(floats))) - 20000 / 32768) < 0.01)
    check("高能量片段判定有人声", audio.has_speech(floats))
    silent_pcm = np.zeros(8000, dtype=np.int16)
    check("全零片段判定无人声", not audio.has_speech(audio.to_float(silent_pcm)))

    # 静音裁剪：静音 + 人声 + 静音，裁完只剩人声
    pad = np.zeros(8000, dtype=np.int16)
    combo = np.concatenate([pad, loud_pcm, pad])
    trimmed = audio.trim_silence(audio.to_float(combo))
    check("trim去掉首尾静音", len(trimmed) < len(combo) and len(trimmed) >= len(loud_pcm))
    check("全静音trim返回空", len(audio.trim_silence(audio.to_float(silent_pcm))) == 0)
    check("leading静音帧数统计", audio.leading_silence_frames(audio.to_float(combo)) > 0)

    # WAV 读写往返
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = os.path.join(tmp, "round.wav")
        audio.write_wav(wav_path, loud_pcm)
        r_pcm, r_rate = audio.read_wav(wav_path)
        check("WAV文件读写往返", r_rate == 16000 and np.array_equal(r_pcm, loud_pcm))

    # 摘要结构
    summary = audio.wav_summary(loud_pcm, 16000)
    check("wav_summary字段齐全",
          {"sample_rate", "duration_seconds", "has_speech", "energy"} <= set(summary))

    # ========== 2. 准备假引擎（mock edge-tts / vosk）==========
    # 临时假模型目录，并通过环境变量让路径解析指向它
    _tmp_model_dir = tempfile.mkdtemp(prefix="fake_vosk_")
    os.environ["VOSK_MODEL_PATH"] = _tmp_model_dir

    class FakeCommunicate:
        """假 edge-tts：流式返回两个音频块和一个边界事件。"""
        def __init__(self, text, voice=None, rate=None):
            self.text = text

        async def stream(self):
            yield {"type": "audio", "data": b"MP3HEAD"}
            yield {"type": "WordBoundary", "offset": 0, "duration": 1}
            yield {"type": "audio", "data": b"MP3TAIL"}

    fake_edge = types.SimpleNamespace(Communicate=FakeCommunicate)

    class FakeModel:
        def __init__(self, path):
            self.path = path

    class FakeRecognizer:
        def __init__(self, model, sample_rate):
            self.calls = 0

        def SetWords(self, flag):
            self.flag = flag

        def AcceptWaveform(self, data):
            self.calls += 1
            return self.calls % 2 == 0  # 交替产生中间结果

        def Result(self):
            return json.dumps({"text": "小 松鼠"})

        def FinalResult(self):
            return json.dumps({"text": "存 食物"})

    fake_vosk = types.SimpleNamespace(
        Model=FakeModel,
        KaldiRecognizer=FakeRecognizer,
        SetLogLevel=lambda level: None,
    )

    # 注入假模块，屏蔽真实依赖
    sys.modules["edge_tts"] = fake_edge
    sys.modules["vosk"] = fake_vosk

    # ========== 3. TTS（mock edge-tts）==========
    from backend.voice import tts  # noqa: E402

    tts_result = tts.synthesize("测试文字")
    check("TTS拼接音频块", tts_result["audio_mp3"] == b"MP3HEADMP3TAIL")
    check("TTS记录首音时间", tts_result["first_audio_ms"] >= 0)
    check("TTS字节数正确", tts_result["bytes"] == len(b"MP3HEADMP3TAIL"))
    try:
        tts.synthesize("   ")
        check("TTS空文字报错", False)
    except ValueError:
        check("TTS空文字报错", True)

    # ========== 4. ASR（mock vosk）==========
    from backend.voice import asr  # noqa: E402

    check("ASR模型路径解析到环境变量",
          asr.resolve_model_path().resolve() == Path(_tmp_model_dir).resolve())
    asr_text = asr.recognize_pcm(loud_pcm)
    # 多段结果拼接并去掉中文空格
    check("ASR文字拼接去空格", asr_text["text"] == "小松鼠存食物")
    check("ASR引擎标识", asr_text["engine"] == "vosk-small-cn")
    check("ASR模型缓存复用", asr.get_model() is asr.get_model())

    # 纯 ASCII 路径不复制
    check("ASCII路径不转存",
          asr._ascii_safe(Path(_tmp_model_dir)) == Path(_tmp_model_dir).resolve())

    # ========== 5. VoiceService 全链路（mock 引擎）==========
    from backend.voice import VoiceService  # noqa: E402

    service = VoiceService()

    def fake_answer(query: str) -> dict:
        return {"answer": "这是假答案", "echo": query}

    out = service.handle_voice(wav_b64, fake_answer)
    check("Service识别问题", out["original_question"] == "小松鼠存食物")
    check("Service答案来自回调", out["answer"] == "这是假答案")
    check("Service回答音频base64",
          base64.b64decode(out["answer_audio_base64"]) == b"MP3HEADMP3TAIL")
    check("Service计时字段齐全",
          {"asr", "answer", "tts_first_audio", "speech_end_to_first_audio", "total"}
          <= set(out["timing_ms"]))
    check("Service首音=三段之和",
          abs(out["timing_ms"]["speech_end_to_first_audio"]
              - (out["timing_ms"]["asr"] + out["timing_ms"]["answer"]
                 + out["timing_ms"]["tts_first_audio"])) < 0.01)
    check("Service返回布尔门槛", isinstance(out["meets_2s_target"], bool))

    # 静音录音应报错
    silent_b64 = base64.b64encode(make_wav(silent_pcm)).decode("ascii")
    try:
        service.handle_voice(silent_b64, fake_answer)
        check("Service静音录音报错", False)
    except audio.AudioFormatError:
        check("Service静音录音报错", True)

    return failures


def test_voice_offline():
    failures = run_checks()
    assert not failures, "未通过的检查：" + "；".join(failures)


if __name__ == "__main__":
    _failures = run_checks()
    print(("全部通过" if not _failures else f"{len(_failures)} 项失败：{_failures}"))
    raise SystemExit(1 if _failures else 0)
