"""延迟埋点/统计的离线测试（pytest 风格，不联网、不需要模型）。

运行：
    python -m pytest tests/test_latency_offline.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.latency import read_runs, render_markdown, summarize  # noqa: E402
from backend.latency.recorder import append_runs  # noqa: E402


def make_run(run_id: str, e2e_ms: float | None, **flags) -> dict:
    spans = [
        {"name": "speech_end", "start_ms": 1000.0, "dur_ms": 0, "attrs": {"marker": True}},
        {"name": "answer_ready", "start_ms": 1600.0, "dur_ms": 0, "attrs": {}},
    ]
    if e2e_ms is not None:
        spans.append(
            {
                "name": "playback",
                "start_ms": 1000.0 + e2e_ms,
                "dur_ms": 0,
                "attrs": {"first_audio_at_ms": 1000.0 + e2e_ms},
            }
        )
    return {
        "run_id": run_id,
        "backend": flags.pop("backend", "real"),
        "warmup": flags.pop("warmup", False),
        "demo": flags.pop("demo", False),
        "failed": flags.pop("failed", False),
        "attrs": {},
        "spans": spans,
    }


def test_only_real_runs_count_towards_pass_rate():
    runs = [
        make_run("r1", 1200),
        make_run("r2", 2400),
        make_run("mock1", 100, backend="mock"),
        make_run("mixed1", 100, backend="mixed"),
        make_run("warm1", 9000, warmup=True),
        make_run("demo1", 500, demo=True),
        make_run("fail1", 300, failed=True),
        make_run("nofirst", None),
    ]
    summary = summarize(runs, target_ms=2000)

    assert summary["runs_total"] == 8
    assert summary["valid"] == 2
    assert summary["pass"] == 1
    assert summary["pass_rate"] == 0.5
    assert summary["excluded"] == {
        "warmup": 1,
        "demo": 1,
        "failed": 1,
        "backend_not_real": 2,
        "no_first_audio": 1,
        "warmup_leading": 0,
    }


def test_percentiles_use_linear_interpolation():
    runs = [make_run(f"r{i}", value) for i, value in enumerate([1200, 1500, 1800, 1900, 2100, 2400, 3000, 4500])]
    summary = summarize(runs, target_ms=2000)
    assert summary["p50_ms"] == 2000.0
    assert summary["p95_ms"] == 3975.0
    assert summary["min_ms"] == 1200.0
    assert summary["max_ms"] == 4500.0


def test_empty_log_has_no_rate():
    summary = summarize([])
    assert summary["valid"] == 0
    assert summary["pass_rate"] is None
    assert "达标比例 | —" in render_markdown(summary)


def test_warmup_leading_runs_can_be_dropped():
    runs = [make_run(f"r{i}", 1000 + i) for i in range(5)]
    summary = summarize(runs, warmup_runs=2)
    assert summary["valid"] == 3
    assert summary["excluded"]["warmup_leading"] == 2


def test_append_and_read_roundtrip(tmp_path, monkeypatch):
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("PAPERBOOK_LOG_DIR", str(log_dir))

    result = append_runs([make_run("r1", 1500), make_run("r2", 2500)])
    assert result["saved_runs"] == 2

    path = Path(result["file"])
    assert path.parent == log_dir
    runs, bad = read_runs([path])
    assert bad == []
    assert [run["run_id"] for run in runs] == ["r1", "r2"]
    assert runs[0]["spans"][2]["attrs"]["first_audio_at_ms"] == 2500.0

    summary = summarize(runs, target_ms=2000)
    assert summary["valid"] == 2
    assert summary["pass"] == 1


def test_bad_lines_are_skipped_not_fatal(tmp_path):
    path = tmp_path / "latency_bad.jsonl"
    good = json.dumps(make_run("ok", 1000), ensure_ascii=False)
    path.write_text(good + "\n{not json}\n\n", encoding="utf-8")

    runs, bad = read_runs([path])
    assert len(runs) == 1
    assert bad == [f"{path.name}:2"]


def test_rejects_bad_payload(tmp_path, monkeypatch):
    monkeypatch.setenv("PAPERBOOK_LOG_DIR", str(tmp_path / "logs"))
    try:
        append_runs([])
    except ValueError:
        pass
    else:
        raise AssertionError("空 runs 应该被拒绝")

    try:
        append_runs([{"run_id": "", "spans": []}])
    except ValueError:
        pass
    else:
        raise AssertionError("空 run_id 应该被拒绝")
