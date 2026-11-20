"""多 Agent 编排骨架：状态对象 + Agent 基类 + 编排器。

当前接入：understand、story、video（桩）、composer（自动合成）、interaction 五个 Agent。
"""
from .base import BaseAgent
from .composer import ComposerAgent
from .context import PipelineState, new_state
from .evaluation import EvaluationCase, evaluate
from .interaction import InteractionAgent
from .orchestrator import Orchestrator
from .retrieval import ConversationMemory, M1Retriever
from .safety import ContentSafetyFilter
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
    "ComposerAgent",
    "InteractionAgent",
    "M1Retriever",
    "ConversationMemory",
    "ContentSafetyFilter",
    "EvaluationCase",
    "evaluate",
]
