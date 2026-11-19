"""语音流式识别与触控命中的离线测试（不联网、不加载模型）。

运行：
    python -m pytest tests/test_voice_stream_and_touch.py -q
"""
from __future__ import annotations

import sys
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
    first = asr_stream.feed("run-1", b"\x00\x00" * 160, final=False)
    assert first["final"] is False
    assert first["chunks"] == 1
    assert first["audio_ms"] == pytest.approx(10.0, rel=0.01)

    second = asr_stream.feed("run-1", b"\x00\x00" * 160, final=False)
    assert second["chunks"] == 2

    last = asr_stream.feed("run-1", b"\x00\x00" * 160, final=True)
    assert last["final"] is True
    # 中文结果去空格
    assert last["text"] == "你在说什么"
    # 收尾后会话必须被丢弃，避免内存泄漏
    assert asr_stream.active_sessions() == 0


def test_partial_text_is_normalized():
    result = asr_stream.feed("run-2", b"\x00\x00" * 8)
    assert result["partial"] == "你在"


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


def test_hit_inside_box_and_within_radius():
    bbox = [100, 100, 140, 140]
    inside = _hit_info(120, 120, bbox, 44)
    assert inside["hit"] is True and inside["distance_px"] == 0.0

    near = _hit_info(160, 120, bbox, 44)  # 距离 20，在容差内
    assert near["hit"] is True and near["distance_px"] == 20.0

    far = _hit_info(200, 120, bbox, 44)  # 距离 60，超出容差
    assert far["hit"] is False and far["distance_px"] == 60.0

    diagonal = _hit_info(144, 144, bbox, 44)  # 斜向 4√2 ≈ 5.66
    assert diagonal["hit"] is True and diagonal["distance_px"] == pytest.approx(5.7, abs=0.1)


def test_hit_without_bbox_is_false():
    result = _hit_info(10, 10, None, 44)
    assert result["hit"] is False
    assert result["distance_px"] is None
    assert result["hit_radius"] == 44