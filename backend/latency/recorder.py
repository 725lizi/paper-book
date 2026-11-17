"""把一次语音问答的计时点（span）原样落到 JSONL，供报表脚本统计。

一条记录 = 一次 run，字段：
    run_id / received_at / backend / warmup / demo / failed / attrs / spans

span 字段：name / start_ms / dur_ms / attrs
其中 speech_end 是"话音结束"锚点（dur_ms=0，attrs.marker=true），
playback 的 attrs.first_audio_at_ms 是 TTS 首音时刻；两者相减即官方口径
e2e_voice。时间轴都用浏览器 performance.now()，同一页面内可比。
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

#: 官方口径：话音结束 → TTS 首音不超过 2 秒
TARGET_MS = 2000.0

#: 单次上报上限，防止误把整段日志打回来
MAX_RUNS_PER_CALL = 50
MAX_SPANS_PER_RUN = 200

_WRITE_LOCK = threading.Lock()


def log_dir() -> Path:
    """延迟日志目录；可用 PAPERBOOK_LOG_DIR 覆盖（离线包/临时演练用）。"""
    override = os.environ.get("PAPERBOOK_LOG_DIR", "").strip()
    base = Path(override).expanduser() if override else Path(__file__).resolve().parents[2] / "logs"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def current_file(day: str | None = None) -> Path:
    """当天的延迟日志文件（不存在也算出路径，写入时才创建）。"""
    return log_dir() / f"latency_{day or _today()}.jsonl"


def _as_float(value: Any, field: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须是数字") from exc


def _normalize_span(span: dict[str, Any]) -> dict[str, Any]:
    name = str(span.get("name") or "").strip()
    if not name:
        raise ValueError("span.name 不能为空")
    attrs = span.get("attrs") or {}
    if not isinstance(attrs, dict):
        raise ValueError(f"span({name}).attrs 必须是对象")
    return {
        "name": name[:64],
        "start_ms": round(_as_float(span.get("start_ms"), f"span({name}).start_ms"), 2),
        "dur_ms": round(_as_float(span.get("dur_ms", 0), f"span({name}).dur_ms"), 2),
        "attrs": attrs,
    }


def _normalize_run(run: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(run, dict):
        raise ValueError("run 必须是对象")
    run_id = str(run.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("run.run_id 不能为空")
    spans_raw = run.get("spans") or []
    if not isinstance(spans_raw, list):
        raise ValueError("run.spans 必须是数组")
    if len(spans_raw) > MAX_SPANS_PER_RUN:
        raise ValueError(f"单次 run 的 span 不能超过 {MAX_SPANS_PER_RUN} 个")
    attrs = run.get("attrs") or {}
    if not isinstance(attrs, dict):
        raise ValueError("run.attrs 必须是对象")
    return {
        "run_id": run_id[:80],
        "received_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "backend": str(run.get("backend") or "unknown").strip()[:20],
        "warmup": bool(run.get("warmup", False)),
        "demo": bool(run.get("demo", False)),
        "failed": bool(run.get("failed", False)),
        "attrs": attrs,
        "spans": [_normalize_span(span) for span in spans_raw if isinstance(span, dict)],
    }


def append_runs(runs: list[dict[str, Any]], day: str | None = None) -> dict[str, Any]:
    """把一批 run 追加进当天 JSONL；返回写入条数与文件路径。"""
    if not isinstance(runs, list) or not runs:
        raise ValueError("runs 不能为空")
    if len(runs) > MAX_RUNS_PER_CALL:
        raise ValueError(f"单次最多上报 {MAX_RUNS_PER_CALL} 个 run")
    normalized = [_normalize_run(run) for run in runs]

    target = current_file(day)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(
        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in normalized
    )
    with _WRITE_LOCK:
        with target.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
    return {"saved_runs": len(normalized), "file": str(target)}


def reset_today(day: str | None = None) -> None:
    """清空当天日志（演练/演示前重置用，只删当天的 latency_*.jsonl）。"""
    target = current_file(day)
    with _WRITE_LOCK:
        if target.exists():
            target.unlink()
