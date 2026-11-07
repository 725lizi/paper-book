"""DeepSeek Provider（OpenAI 兼容）。

特点：推理与代码能力强、函数调用稳定、成本低；适合脚本、结构化 JSON、
工具函数、复杂逻辑与日常开发。纯文本模型，视觉能力默认关闭。
"""
from __future__ import annotations

from ..base import Capabilities
from .openai_compatible import OpenAICompatibleProvider


class DeepSeekProvider(OpenAICompatibleProvider):
    _name = "deepseek"
    _capabilities = Capabilities(
        vision=False,
        streaming=True,
        tool_calling=True,
        json_mode=True,
        reasoning=True,
    )

    # 官方默认端点（可被 yaml 覆盖）
    DEFAULT_BASE_URL = "https://api.deepseek.com"
    DEFAULT_MODEL = "deepseek-chat"
