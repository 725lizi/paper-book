"""mock 服务冒烟测试：健康检查、TTS WAV、ASR、触控命中、埋点上报、静态页。"""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
import urllib.request
import wave

from cmy.mock.server import serve_in_thread
from cmy.latency.schema import make_span


def _post(url: str, payload: dict, timeout: float = 15.0, headers: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.headers, resp.read()


def _get(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.status, resp.headers, resp.read()


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.thread, cls.base = serve_in_thread("127.0.0.1", 0, quiet=True)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_health(self):
        status, _, raw = _get(self.base + "/health")
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertIn("version", data)
        self.assertGreater(data["uptime_ms"], 0)

    def test_static_probe_page(self):
        status, _, raw = _get(self.base + "/")
        html = raw.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("设备探针", html)
        self.assertIn("probe.js", html)

        status, _, raw = _get(self.base + "/probe.js")
        self.assertEqual(status, 200)
        self.assertIn("probeReady", raw.decode("utf-8"))

    def test_tts_returns_playable_wav(self):
        status, headers, raw = _post(self.base + "/api/tts", {"text": "小兔子把萝卜分给朋友", "voice_id": "xiaomei"})
        self.assertEqual(status, 200)
        self.assertEqual(raw[:4], b"RIFF")
        self.assertIn("audio/wav", headers.get("Content-Type", ""))
        self.assertIsNotNone(headers.get("X-TTS-First-Byte-Ms"))
        with wave.open(io.BytesIO(raw), "rb") as w:
            self.assertGreater(w.getnframes(), 1000)
            self.assertEqual(w.getnchannels(), 1)

    def test_tts_rejects_empty_text(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _post(self.base + "/api/tts", {"text": "  "})
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.read()
        ctx.exception.close()

    def test_asr_has_words(self):
        status, _, raw = _post(self.base + "/api/asr", {"format": "wav", "sample_rate": 16000, "language": "zh"})
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.assertTrue(data["text"])
        self.assertGreaterEqual(len(data["words"]), 2)
        self.assertTrue(0 <= data["confidence"] <= 1)

    def test_touch_hit_rabbit(self):
        payload = {
            "book_id": "book01",
            "page_index": 2,
            "x": 300,
            "y": 500,
            "viewport": {"w": 1240, "h": 930, "dpr": 2},
            "image_size": {"w": 1240, "h": 930},
        }
        status, _, raw = _post(self.base + "/api/touch-detect", payload)
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertIsNotNone(data["hit"])
        self.assertEqual(data["hit"]["id"], "rabbit")
        self.assertAlmostEqual(data["mapping"]["scale"][0], 1.0, places=3)

    def test_touch_miss(self):
        payload = {
            "x": 1200,
            "y": 900,
            "viewport": {"w": 1240, "h": 930},
            "image_size": {"w": 1240, "h": 930},
        }
        _, _, raw = _post(self.base + "/api/touch-detect", payload)
        self.assertIsNone(json.loads(raw)["hit"])

    def test_spans_ingest(self):
        span = make_span("render", "run-test", tier="browser", dur_ms=42.0)
        status, _, raw = _post(self.base + "/api/spans", {"spans": [span]})
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(data["accepted"], 1)

    def test_unknown_route_is_json_404(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _post(self.base + "/api/nope", {})
        self.assertEqual(ctx.exception.code, 404)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        ctx.exception.close()
        self.assertFalse(body["ok"])

    def test_mock_llm_injection(self):
        _, _, raw = _post(self.base + "/api/mock-llm?mode=ok", {})
        self.assertIn("text", json.loads(raw))
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _post(self.base + "/api/mock-llm?mode=http429", {})
        self.assertEqual(ctx.exception.code, 429)
        ctx.exception.read()
        ctx.exception.close()

    def test_config_endpoint(self):
        _, _, raw = _get(self.base + "/api/config")
        data = json.loads(raw)
        self.assertIn("stages", data)
        self.assertIn("speech_end", data["stages"])
        self.assertIn("official", data["budget"])
        self.assertEqual(data["budget"]["official"]["e2e_voice"], 2000)

    def test_chat_returns_envelope_and_echoes_run_id(self):
        status, headers, raw = _post(
            self.base + "/api/chat",
            {"prompt": "这一页讲了什么"},
            headers={"X-Run-Id": "run-chat-test"},
        )
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertTrue(data["text"])
        self.assertFalse(data["degraded"])
        self.assertEqual(headers.get("X-Run-Id"), "run-chat-test")
        self.assertEqual(data["trace_id"], "run-chat-test")
        self.assertIn("provider", data)

    def test_chat_forced_failure_still_returns_speakable_text(self):
        status, headers, raw = _post(self.base + "/api/chat?mode=http500", {"prompt": "测试降级"})
        data = json.loads(raw)
        # 关键行为：上游挂了也返回 200 + 可播文本，前端不会白屏
        self.assertEqual(status, 200)
        self.assertTrue(data["degraded"])
        self.assertTrue(data["text"])
        self.assertEqual(headers.get("X-Degraded"), "1")
        self.assertIn("网络", data["message"])

    def test_status_reports_breakers(self):
        _, _, raw = _get(self.base + "/api/status")
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertIn("breakers", data)
        self.assertIn("providers", data)


if __name__ == "__main__":
    unittest.main()
