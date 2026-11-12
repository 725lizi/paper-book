"""多 Agent 编排骨架：状态对象 + Agent 基类 + 编排器。

当前接入：内容理解（M1）。后续按 story/video/interaction 扩展。
"""
from .base import BaseAgent
from .context import PipelineState, new_state
from .orchestrator import Orchestrator
from .understand import UnderstandAgent

__all__ = [
    "BaseAgent",
    "PipelineState",
    "new_state",
    "Orchestrator",
    "UnderstandAgent",
]
