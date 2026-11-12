"""贯穿全流程的状态对象与埋点工具。

大白话：四个 Agent 像接力赛，PipelineState 就是那根接力棒，
每个 Agent 把自己的产出写进来，再交给下一个；同时自动记录每个环节
花了多久、用了哪个模型、有没有报错，延迟和效率数据不用事后再补。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class StageRecord:
    """单个环节的一条埋点记录。"""

    stage: str
    status: str = "running"                       # running / success / failed / skipped
    started_at: str = ""
    ended_at: Optional[str] = None
    elapsed_seconds: Optional[float] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "elapsed_seconds": self.elapsed_seconds,
            "provider": self.provider,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "error": self.error,
        }


class StageContext:
    """配合 with 使用：进入时记开始时间，退出时自动算耗时并标记成功/失败。"""

    def __init__(
        self,
        state: "PipelineState",
        stage: str,
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        self.state = state
        self.record = StageRecord(stage=stage, provider=provider, model=model)
        self._clock_start = 0.0

    def __enter__(self) -> StageRecord:
        self.record.started_at = _utc_now_iso()
        self.record.status = "running"
        self._clock_start = time.perf_counter()
        self.state.timeline.append(self.record)
        self.state.current_stage = self.record.stage
        return self.record

    def __exit__(self, exc_type, exc, _tb) -> bool:
        self.record.elapsed_seconds = round(time.perf_counter() - self._clock_start, 4)
        self.record.ended_at = _utc_now_iso()
        if exc is None:
            self.record.status = "success"
        else:
            self.record.status = "failed"
            self.record.error = f"{type(exc).__name__}: {exc}"
        return False  # 不吞异常，交给编排器统一处理


@dataclass
class PipelineState:
    """一条生成任务从 PDF 到成片的完整状态。"""

    source_path: str                                  # 输入绘本 PDF 路径
    work_dir: str                                     # 本任务产物目录
    job_id: str = field(default_factory=lambda: f"job_{uuid.uuid4().hex[:12]}")
    status: str = "pending"                           # pending/running/success/failed
    current_stage: Optional[str] = None
    book_state: dict[str, Any] = field(default_factory=dict)   # M1 产出的 m1_book_state
    shots: list[dict[str, Any]] = field(default_factory=list)  # M2 分镜
    assets: list[dict[str, Any]] = field(default_factory=list)  # 视频/音频等产物
    timeline: list[StageRecord] = field(default_factory=list)
    error: Optional[str] = None
    created_at: str = field(default_factory=_utc_now_iso)

    def stage(self, name: str, provider: Optional[str] = None,
              model: Optional[str] = None) -> StageContext:
        """用法：with state.stage("understand"): ... 自动埋点。"""
        return StageContext(self, name, provider=provider, model=model)

    @property
    def total_elapsed_seconds(self) -> Optional[float]:
        done = [r.elapsed_seconds for r in self.timeline if r.elapsed_seconds is not None]
        return round(sum(done), 4) if done else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "current_stage": self.current_stage,
            "source_path": self.source_path,
            "work_dir": self.work_dir,
            "book_state": self.book_state,
            "shots": self.shots,
            "assets": self.assets,
            "timeline": [r.to_dict() for r in self.timeline],
            "total_elapsed_seconds": self.total_elapsed_seconds,
            "error": self.error,
            "created_at": self.created_at,
        }


def new_state(source_path: str | Path, work_dir: str | Path) -> PipelineState:
    """创建一条新任务状态，并确保产物目录存在。"""
    Path(work_dir).mkdir(parents=True, exist_ok=True)
    return PipelineState(source_path=str(source_path), work_dir=str(work_dir))
