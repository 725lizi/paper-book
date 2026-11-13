"""浏览器埋点上报入口：POST /api/spans 的处理逻辑。

浏览器侧（web/probe.js）测量完会把 span 数组 POST 过来，与 Python 侧写入
同一个 logs/latency.jsonl，报表就能看到「浏览器 + 服务端」合并时间线。
"""

from __future__ import annotations

from .. import envfmt
from .recorder import Recorder
from .schema import validate_span

MAX_SPANS_PER_REQUEST = 500


def ingest(payload, recorder: Recorder | None = None) -> dict:
    """接收 {"spans": [...]} 或直接数组；逐条校验，坏数据只跳过不报错。"""
    rec = recorder or Recorder()
    if isinstance(payload, dict):
        spans = payload.get("spans")
        if spans is None and "run_id" in payload:
            spans = [payload]
    else:
        spans = payload
    if not isinstance(spans, list):
        return {"ok": False, "accepted": 0, "skipped": 0, "error": "payload 必须是数组或 {spans:[...]}"}

    accepted = skipped = 0
    errors: list[str] = []
    for item in spans[:MAX_SPANS_PER_REQUEST]:
        if not isinstance(item, dict):
            skipped += 1
            continue
        errs = validate_span(item)
        if errs:
            skipped += 1
            if len(errors) < 5:
                errors.append("; ".join(errs))
            continue
        rec.add(item)
        accepted += 1

    total_skipped = skipped + max(0, len(spans) - MAX_SPANS_PER_REQUEST)
    return {
        "ok": accepted > 0 or total_skipped == 0,
        "accepted": accepted,
        "skipped": total_skipped,
        "errors": errors,
        "file": envfmt.rel(rec.path),
    }
