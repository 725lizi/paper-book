"""豆包（火山方舟 Ark）Provider，走 Ark 的 OpenAI 兼容接口。

特点：中文表达与儿童文案友好、前端接线与报错处理顺手；火山同时提供语音
（TTS/ASR）与视觉能力，语音通常另走专用接口，这里仅标记能力。

注意：Ark 的 model 字段填"推理接入点 ID（endpoint id）"，在配置里设置。
"""
from __future__ import annotations

from ..base import Capabilities
from .openai_compatible import OpenAICompatibleProvider


class DoubaoProvider(OpenAICompatibleProvider):
    _name = "doubao"
    _capabilities = Capabilities(
        vision=True,
        streaming=True,
        tool_calling=True,
        json_mode=True,
        reasoning=False,
        tts=True,
        asr=True,
    )

    DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
    DEFAULT_MODEL = "your-endpoint-id"  # 火山控制台创建推理接入点后替换
