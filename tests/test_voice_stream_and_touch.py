"""语音流式识别与触控命中的离线测试（不联网、不加载模型）。

运行：
    python -m pytest tests/test_voice_stream_and_touch.py -q

本文件只覆盖「设备侧语音链路」：流式会话、二次识别、稳定性计数、缓存重置、
纠错适配层，以及原有的触控命中判定与标注图路由（回归用）。
触控精度修正/视频帧识别在后续 PR 里单独加测试。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.voice import asr_stream  # noqa: E402
from backend.routers.m4_demo import _hit_info  # noqa: E402


class FakeRecognizer:
    """假识别器：只按输入长度吐固定文本，用来验证会话管理而不加载模型。"""

    def __init__(self, *args, **kwargs) -> None:
        self.fed = 0
        self.finalized = False

    def AcceptWaveform(self, data: bytes) -> bool:
        self.fed += len(data)
        return False

    def PartialResult(self) -> str:
        return '{"partial": "你在"}'

    def Result(self) -> str:
        return '{"text": "在说"}'

    def FinalResult(self) -> str:
        self.finalized = True
        return '{"text": " 你在 说什么 "}'


@pytest.fixture(autouse=True)
def fake_recognizer(monkeypatch):
    monkeypatch.setattr(asr_stream, "_new_recognizer", lambda rate, path: FakeRecognizer())
    asr_stream._SESSIONS.clear()
    yield
    asr_stream._SESSIONS.clear()


def test_streaming_session_accumulates_and_finalizes():
    # 上传是“入队即返回”，解码在后台线程；所以分片数要在收尾时才有最终值
    asr_stream.feed("run-1", b"\x00\x00" * 160, final=False)
    asr_stream.feed("run-1", b"\x00\x00" * 160, final=False)
    last = asr_stream.feed("run-1", b"\x00\x00" * 160, final=True)

    assert last["final"] is True
    assert last["ok"] is True
    assert last["chunks"] == 3
    assert last["timed_out"] is False
    assert last["audio_ms"] == pytest.approx(30.0, rel=0.01)
    assert last["text"] == "你在说什么"
    assert asr_stream.active_sessions() == 0


def test_partial_text_is_normalized():
    asr_stream.feed("run-2", b"\x00\x00" * 8)
    deadline = time.time() + 2.0
    partial = None
    while time.time() < deadline:
        partial = asr_stream._SESSIONS["run-2"].partial
        if partial:
            break
        time.sleep(0.01)
    assert partial == "你在"
    asr_stream.reset("run-2")


def test_rejects_bad_payload():
    with pytest.raises(ValueError):
        asr_stream.feed("", b"\x00\x00")
    with pytest.raises(ValueError):
        asr_stream.feed("run", b"")
    with pytest.raises(ValueError):
        asr_stream.feed("run", b"\x00")  # 奇数字节
    with pytest.raises(ValueError):
        asr_stream.feed("run", b"\x00\x00" * (asr_stream.MAX_CHUNK_BYTES // 2 + 1))


def test_reset_drops_session():
    asr_stream.feed("run-3", b"\x00\x00" * 8)
    assert asr_stream.active_sessions() == 1
    assert asr_stream.reset("run-3") is True
    assert asr_stream.reset("run-3") is False
    assert asr_stream.active_sessions() == 0


def test_expired_sessions_are_cleaned(monkeypatch):
    asr_stream.feed("run-4", b"\x00\x00" * 8)
    session = asr_stream._SESSIONS["run-4"]
    session.touched_at -= asr_stream.SESSION_TTL_SECONDS + 1
    assert asr_stream.active_sessions() == 0


def test_session_count_is_capped(monkeypatch):
    monkeypatch.setattr(asr_stream, "MAX_SESSIONS", 3)
    for index in range(3):
        asr_stream.feed(f"cap-{index}", b"\x00\x00" * 8)
        asr_stream._SESSIONS[f"cap-{index}"].touched_at -= 10 - index
    assert asr_stream.active_sessions() == 3

    asr_stream.feed("cap-new", b"\x00\x00" * 8)
    assert asr_stream.active_sessions() == 3
    assert "cap-0" not in asr_stream._SESSIONS
    assert "cap-new" in asr_stream._SESSIONS


def test_failed_decode_reports_error(monkeypatch):
    """解码抛异常时不能假装成功：要报 ok=False、带错误原因，并清掉会话。"""

    class BrokenRecognizer(FakeRecognizer):
        def AcceptWaveform(self, data: bytes) -> bool:
            raise RuntimeError("boom")

    monkeypatch.setattr(asr_stream, "_new_recognizer", lambda rate, path: BrokenRecognizer())
    result = asr_stream.feed("run-broken", b"\x00\x00" * 8, final=True)

    assert result["ok"] is False
    assert "boom" in (result.get("error") or "")
    assert asr_stream.active_sessions() == 0


def test_snapshot_reports_limits():
    asr_stream.feed("run-snap", b"\x00\x00" * 8)
    snap = asr_stream.snapshot()
    assert snap["active_sessions"] == 1
    assert snap["max_sessions"] == asr_stream.MAX_SESSIONS
    assert snap["max_chunk_bytes"] == asr_stream.MAX_CHUNK_BYTES
    asr_stream.reset("run-snap")


def test_redecode_uses_saved_audio(monkeypatch):
    calls = {}

    def fake_recognize(pcm, sample_rate=16000, model_path=None):
        calls["bytes"] = len(pcm) * 2
        calls["rate"] = sample_rate
        return {"engine": "fake", "text": "小松鼠送给朵朵什么礼物"}

    monkeypatch.setattr(asr_stream.asr_tools, "recognize_pcm", fake_recognize)
    asr_stream.feed("re-1", b"\x00\x00" * 160)
    last = asr_stream.feed("re-1", b"\x00\x00" * 160, final=True)
    assert last["final"] is True

    result = asr_stream.redecode("re-1")
    assert result["text"] == "小松鼠送给朵朵什么礼物"
    assert calls["rate"] == 16000
    assert calls["bytes"] == 640


def test_redecode_without_cache_reports_clear_error():
    with pytest.raises(ValueError):
        asr_stream.redecode("never-said")


def test_metrics_track_finalize():
    before = asr_stream.metrics()
    asr_stream.feed("m-ok", b"\x00\x00" * 160, final=True)
    after = asr_stream.metrics()
    assert after["finalize"] == before["finalize"] + 1
    assert after["recent_cached"] >= 1


def test_reset_all_clears_sessions():
    asr_stream.feed("bulk-1", b"\x00\x00" * 8)
    asr_stream.feed("bulk-2", b"\x00\x00" * 8)
    cleared = asr_stream.reset_all()
    assert cleared >= 2
    assert asr_stream.active_sessions() == 0


# ===== 原有触控判定（回归，不涉及本次触控增强）=====


def test_hit_inside_box_and_within_radius():
    bbox = [100, 100, 140, 140]
    inside = _hit_info(120, 120, bbox, 44)
    assert inside["hit"] is True and inside["distance_px"] == 0.0

    near = _hit_info(160, 120, bbox, 44)
    assert near["hit"] is True and near["distance_px"] == 20.0

    far = _hit_info(200, 120, bbox, 44)
    assert far["hit"] is False and far["distance_px"] == 60.0

    diagonal = _hit_info(144, 144, bbox, 44)
    assert diagonal["hit"] is True and diagonal["distance_px"] == pytest.approx(5.7, abs=0.1)


def test_hit_without_bbox_is_false():
    result = _hit_info(10, 10, None, 44)
    assert result["hit"] is False
    assert result["distance_px"] is None
    assert result["hit_radius"] == 44


def test_overlay_rejects_non_png_and_missing():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    client = TestClient(app)
    assert client.get("/api/m4/overlay/whatever.txt").status_code == 404
    assert client.get("/api/m4/overlay/nope.png").status_code == 404


# ===== 新增语音接口：缓存重置 / 纠错适配 =====


def test_cache_reset_endpoint_returns_counts():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    client = TestClient(app)
    body = client.post("/api/m4/cache/reset", json={}).json()
    assert "tts_cleared" in body
    assert "asr_cleared" in body


def test_normalize_query_adapter_contract():
    from backend.routers.m4_demo import _normalize_query

    result = _normalize_query("与卿以后发生了什么")
    for key in ("original", "normalized", "changed", "corrections"):
        assert key in result
    assert isinstance(result["normalized"], str) and result["normalized"]