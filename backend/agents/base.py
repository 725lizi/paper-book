"""所有 Agent 的统一抽象基类。

大白话：给每个环节定一个统一的"干活规矩"——都叫 run，进来是状态对象，
出去还是同一个状态对象。编排器只认这个规矩，不关心里面具体怎么实现，
所以换模型、换实现、单独测试都不影响其他环节。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .context import PipelineState


class BaseAgent(ABC):
    """四个环节 Agent 的共同模板。"""

    #: 环节名，子类覆盖，也用于埋点
    name: str = "base"

    def __init__(self, **config: Any) -> None:
        # 保留各 Agent 的自定义配置，避免子类重复写 __init__
        self.config = config

    @abstractmethod
    def run(self, state: PipelineState) -> PipelineState:
        """读取并更新状态，返回同一个 state。"""

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name}>"
