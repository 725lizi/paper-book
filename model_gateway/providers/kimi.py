"""Kimi（Moonshot）Provider（OpenAI 兼容）。

特点：长上下文、长文档处理强，适合说明书、来源清单等长文档的阅读与整理。
视觉能力视所用模型而定，默认关闭，可在配置中开启。
"""
from __future__ import annotations

from ..base import Capabilities
from .openai_compatible import OpenAICompatibleProvider


class KimiProvider(OpenAICompatibleProvider):
    _name = "kimi"
    _capabilities = Capabilities(
        vision=False,
        streaming=True,
        tool_calling=True,
        json_mode=True,
        reasoning=False,
    )

    DEFAULT_BASE_URL = "https://api.moonshot.cn/v1"
    DEFAULT_MODEL = "moonshot-v1-32k"
