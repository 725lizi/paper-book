"""编排器：按顺序驱动各 Agent，统一处理状态、进度和异常。

大白话：它是"总调度"，拿着接力棒（PipelineState）依次喊每个 Agent 干活，
每跑完一个就可以通过回调通知前端进度；哪个环节报错，就把整条任务标记为失败
并记下原因，不会让系统无声卡死。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Optional

from .base import BaseAgent
from .composer import ComposerAgent
from .context import PipelineState
from .interaction import InteractionAgent
from .story import StoryAgent
from .understand import UnderstandAgent
from .video import VideoAgent

# 进度回调：接收当前状态快照（dict）
ProgressCallback = Callable[[dict], None]


class Orchestrator:
    def __init__(self, agents: list[BaseAgent]) -> None:
        if not agents:
            raise ValueError("至少需要一个 Agent")
        self.agents = agents

    @classmethod
    def default(cls) -> "Orchestrator":
        """完整顺序：理解 -> 分镜 -> 视频 -> 自动合成 -> 交互。"""
        return cls([
            UnderstandAgent(),
            StoryAgent(),
            VideoAgent(),
            ComposerAgent(),
            InteractionAgent(),
        ])

    def run(
        self,
        state: PipelineState,
        on_progress: Optional[ProgressCallback] = None,
    ) -> PipelineState:
        state.status = "running"
        if on_progress:
            on_progress(state.to_dict())
        try:
            for agent in self.agents:
                state = agent.run(state)
                if on_progress:
                    on_progress(state.to_dict())
            state.status = "success"
            if on_progress:
                on_progress(state.to_dict())
        except Exception as exc:  # noqa: BLE001 - 编排层统一兜底并记录
            state.status = "failed"
            state.error = f"{type(exc).__name__}: {exc}"
            if on_progress:
                on_progress(state.to_dict())
            raise
        return state
