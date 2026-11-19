"""延迟埋点上报与统计接口（给页面写 JSONL、给答辩现场看数）。

页面在话音结束时打 speech_end 锚点、TTS 首音时打 playback.first_audio_at_ms，
然后 POST /api/latency/spans 落盘；现场可直接打开 /api/latency/summary 看
达标比例，或跑 scripts/latency_report.py 生成 markdown 表。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.latency import append_runs, current_file, read_runs, render_markdown, summarize

router = APIRouter(tags=["latency"])


class SpanIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    start_ms: float = 0
    dur_ms: float = 0
    attrs: dict[str, Any] = Field(default_factory=dict)


class RunIn(BaseModel):
    run_id: str = Field(..., min_length=1, max_length=80)
    backend: str = Field(default="real", max_length=20)
    warmup: bool = False
    demo: bool = False
    failed: bool = False
    attrs: dict[str, Any] = Field(default_factory=dict)
    spans: list[SpanIn] = Field(default_factory=list)


class RunsIn(BaseModel):
    runs: list[RunIn] = Field(..., min_length=1)


@router.post("/latency/spans", summary="上报一次或多次语音问答的计时点")
async def post_spans(payload: RunsIn) -> dict[str, Any]:
    try:
        return append_runs([run.model_dump() for run in payload.runs])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/latency/summary", summary="按官方口径统计达标比例")
async def get_summary(
    days: int = Query(default=0, ge=0, le=30, description="0=只统计今天，N=最近 N 天"),
    target_ms: float = Query(default=2000.0, gt=0),
    markdown: bool = Query(default=False, description="true 返回 markdown 文本"),
) -> Any:
    log_dir = current_file().parent
    if days <= 0:
        paths = [current_file()]
    else:
        paths = sorted(log_dir.glob("latency_*.jsonl"))[-days:]
    runs, bad_lines = read_runs(paths)
    result = summarize(runs, target_ms=target_ms)
    result["files"] = [path.name for path in paths]
    result["bad_lines"] = bad_lines
    if markdown:
        return {"markdown": render_markdown(result, [path.name for path in paths])}
    return result
