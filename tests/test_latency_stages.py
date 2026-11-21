"""延迟统计的拆解字段（阶段耗时 + 识别模式分布）离线测试。

这两个字段是 2026-11-19 加的：用来一眼看出“慢在识别还是慢在 TTS 起播”、
以及“这次到底走没走流式”。它们出错会导致答辩时归因错误，所以单独立测试守住。

运行：
    python -m pytest tests/test_latency_stages.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.latency.report import render_markdown, run_stages_ms, summarize  # noqa: E402


def _run(
    run_id: str,
    *,
    mode: str,
    backend: str = "real",
    speech_end: float = 1000.0,
    answer_ready: float = 1200.0,
    first_audio: float = 1400.0,
    warmup: bool = False,
    demo: bool = False,
    failed: bool = False,
) -> dict:
    spans = [
        {"name": "speech_end", "start_ms": speech_end, "dur_ms": 0, "attrs": {"marker": True}},
        {"name": "answer_ready", "start_ms": answer_ready, "dur_ms": 0, "attrs": {"route": "stream"}},
        {"name": "playback", "start_ms": first_audio, "dur_ms": 0, "attrs": {"first_audio_at_ms": first_audio}},
    ]
    return {
        "run_id": run_id,
        "backend": backend,
        "warmup": warmup,
        "demo": demo,
        "failed": failed,
        "attrs": {"mode": mode},
        "spans": spans,
    }


def test_run_stages_split_answer_and_tts():
    stages = run_stages_ms(_run("r1", mode="voice-stream"))
    assert stages["answer_ms"] == 200.0
    assert stages["tts_ms"] == 200.0


def test_summary_reports_stage_percentiles_and_mode_counts():
    runs = [
        _run("a", mode="voice-stream", speech_end=0, answer_ready=100, first_audio=300),
        _run("b", mode="voice-stream", speech_end=0, answer_ready=200, first_audio=500),
        _run("c", mode="voice-whole", speech_end=0, answer_ready=3200, first_audio=3300),
    ]
    summary = summarize(runs)
    assert summary["valid"] == 3
    assert summary["by_mode"] == {"voice-stream": 2, "voice-whole": 1}
    assert summary["stage_ms"]["answer_p50"] == 200.0  # (100, 200, 3200) 的中位数
    assert summary["stage_ms"]["tts_p50"] == 200.0


def test_summary_ignores_warmup_and_failed_in_stages():
    runs = [
        _run("ok", mode="voice-stream", speech_end=0, answer_ready=100, first_audio=200),
        _run("warm", mode="voice-stream", speech_end=0, answer_ready=5000, first_audio=5100, warmup=True),
        _run("bad", mode="voice-stream", speech_end=0, answer_ready=9000, first_audio=9100, failed=True),
    ]
    summary = summarize(runs)
    assert summary["valid"] == 1
    assert summary["stage_ms"]["answer_p50"] == 100.0
    assert summary["excluded"]["warmup"] == 1
    assert summary["excluded"]["failed"] == 1


def test_markdown_contains_breakdown_and_mode_distribution():
    summary = summarize([_run("a", mode="voice-stream")])
    text = render_markdown(summary, ["latency_2026-11-19.jsonl"])
    assert "拆解" in text
    assert "识别模式分布" in text
    assert "voice-stream" in text