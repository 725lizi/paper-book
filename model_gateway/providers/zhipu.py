"""智谱 GLM Provider（OpenAI 兼容）。

特点：结构化 JSON、Function Call 稳定，适合工具函数、结构化输出与脑图数据转换。
视觉模型 GLM-4V 可在配置中开启 vision。
"""
from __future__ import annotations

from ..base import Capabilities
from .openai_compatible import OpenAICompatibleProvider


class ZhipuProvider(OpenAICompatibleProvider):
    _name = "zhipu"
    _capabilities = Capabilities(
        vision=True,
        streaming=True,
        tool_calling=True,
        json_mode=True,
        reasoning=False,
    )

    DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
    DEFAULT_MODEL = "glm-4-plus"
