"""真实语音模块测试：不需要安装 vosk/edge-tts，用注入的假识别/假合成。"""

from __future__ import annotations

import base64
import io
import unittest
import wave

from cmy.voice import wav as wav_tools
from cmy.voice.service import RealVoiceService


def make_wav(seconds: float = 0.5, rate: int = 16000, channels: int = 1, width: int = 2) -> bytes:
    frames = int(rate * seconds)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        pcm = bytearray()
        for i in range(frames):
            value = 12000 if i % 2 == 0 else -12000
            pcm.extend(int(value).to_bytes(2, "little", signed=True) if width == 2 else b"\x00")
        handle.writeframes(bytes(pcm))
    return buf.getvalue()


class WavTest(unittest.TestCase):
    def test_decode_ok(self):
        pcm, meta = wav_tools.decode_wav_bytes(make_wav())
        self.assertEqual(meta["sample_rate"], 16000)
        self.assertEqual(meta["channels"], 1)
        self.assertTrue(wav_tools.has_speech(pcm))

    def test_reject_wrong_rate(self):
        with self.assertRaises(wav_tools.AudioFormatError):
            wav_tools.decode_wav_bytes(make_wav(rate=8000))

    def test_reject_stereo(self):
        with self.assertRaises(wav_tools.AudioFormatError):
            wav_tools.decode_wav_bytes(make_wav(channels=2))

    def test_reject_empty_base64(self):
        with self.assertRaises(wav_tools.AudioFormatError):
            wav_tools.decode_base64_wav("")

    def test_silence_has_no_speech(self):
        silent = b"\x00\x00" * 1600
        self.assertFalse(wav_tools.has_speech(silent))


class ServiceTest(unittest.TestCase):
    def _service(self, *, provider="deepseek", degraded=False):
        calls = {}

        def fake_asr(pcm, *, sample_rate, model_path):
            calls["asr"] = (len(pcm), sample_rate, model_path)
            return {"text": "小兔子在哪里"}

        def fake_tts(text, *, voice, rate):
            calls["tts"] = (text, voice, rate)
            return {"audio_mp3": b"ID3fake", "first_audio_ms": 120.0, "synthesize_ms": 300.0}

        def answer_fn(question):
            calls["question"] = question
            return {"text": "小兔子在第二页。", "provider": provider, "degraded": degraded}

        service = RealVoiceService(
            {"asr": {"sample_rate": 16000, "model_path": "models/x"}, "tts": {"voice": "v", "rate": "-5%"}},
            recognizer=fake_asr,
            synthesizer=fake_tts,
        )
        audio = base64.b64encode(make_wav()).decode("ascii")
        return service.handle_voice(audio, answer_fn, run_id="run-test"), calls

    def test_real_backend_and_timing(self):
        out, calls = self._service()
        self.assertEqual(out["backend"], "real")
        self.assertEqual(out["original_question"], "小兔子在哪里")
        self.assertEqual(out["text"], "小兔子在第二页。")
        self.assertEqual(calls["question"], "小兔子在哪里")
        self.assertEqual(base64.b64decode(out["audio_base64"]), b"ID3fake")
        timing = out["timing_ms"]
        self.assertEqual(timing["asr"], 0.0)  # 假识别几乎瞬时；只断言字段与加法
        self.assertGreaterEqual(timing["total"], 0.0)
        self.assertAlmostEqual(timing["e2e_server"], timing["asr"] + timing["llm"] + timing["tts_first_audio"], places=2)

    def test_mock_provider_marks_mixed(self):
        out, _ = self._service(provider="local_mock")
        self.assertEqual(out["backend"], "mixed")
        self.assertIn("local_mock", out["backend_reason"])

    def test_degraded_marks_mixed(self):
        out, _ = self._service(provider="deepseek", degraded=True)
        self.assertEqual(out["backend"], "mixed")

    def test_silent_audio_rejected(self):
        service = RealVoiceService({})
        silent = base64.b64encode(make_wav()).decode("ascii")
        # 用全零 PCM 覆盖，确保静音分支生效
        buf = io.BytesIO()
        with wave.open(buf, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x00\x00" * 1600)
        silent = base64.b64encode(buf.getvalue()).decode("ascii")
        with self.assertRaises(wav_tools.AudioFormatError):
            service.handle_voice(silent, lambda q: {"text": "x"})


if __name__ == "__main__":
    unittest.main()
