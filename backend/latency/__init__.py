"""延迟埋点与达标统计（官方口径：话音结束 → TTS 首音 ≤ 2 秒）。

只做两件事：
1. recorder：把浏览器上报的 run/span 追加进 logs/latency_<日期>.jsonl；
2. report：按口径过滤（预热/演示/失败/非 real）后算有效次数、达标比例、p50/p95。
"""
from __future__ import annotations

from .recorder import TARGET_MS, append_runs, current_file, log_dir
from .report import read_runs, render_markdown, summarize

__all__ = [
    "TARGET_MS",
    "append_runs",
    "current_file",
    "log_dir",
    "read_runs",
    "render_markdown",
    "summarize",
]
