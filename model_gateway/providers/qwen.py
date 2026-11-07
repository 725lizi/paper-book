"""Qwen（通义千问）Provider，走 DashScope 的 OpenAI 兼容模式。

特点：旗舰 Qwen-Max 多模态/长上下文/长周期 Agent 能力强，适合多 Agent 总编排、
OCR/VLM 视觉定位与攻坚；Qwen-Plus 性价比高，用于日常降本。
"""
from __future__ import annotations

from ..base import Capabilities
from .openai_compatible import OpenAICompatibleProvider


class QwenProvider(OpenAICompatibleProvider):
    _name = "qwen"
    _capabilities = Capabilities(
        vision=True,
        streaming=True,
        tool_calling=True,
        json_mode=True,
        reasoning=True,
    )

    DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    DEFAULT_MODEL = "qwen-max"
