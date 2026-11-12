"""多 Agent 编排骨架：状态对象 + Agent 基类 + 编排器。

当前接入：内容理解（M1）、故事分镜（M2）、视频生成（M3 桩）。后续接 interaction。
"""
from .base import BaseAgent
from .context import PipelineState, new_state
from .orchestrator import Orchestrator
from .story import StoryAgent
from .understand import UnderstandAgent
from .video import VideoAgent

__all__ = [
    "BaseAgent",
    "PipelineState",
    "new_state",
    "Orchestrator",
    "UnderstandAgent",
    "StoryAgent",
    "VideoAgent",
]
