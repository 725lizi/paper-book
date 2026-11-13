"""模型接入层（model_gateway）。

统一封装 DeepSeek、Qwen、豆包、智谱、Kimi，向上提供同一套接口，
支持配置化热切换。快速上手：

    from model_gateway import get_provider, Message, ChatRequest

    provider = get_provider()                 # 用默认 provider
    resp = provider.chat(ChatRequest(messages=[Message.user("你好")]))
    print(resp.content)

    # 换模型：只改名字，业务代码不动
    qwen = get_provider("qwen")
"""
from .base import (
    BaseProvider,
    Capabilities,
    ChatRequest,
    ChatResponse,
    ImageGenerationRequest,
    ImageGenerationResult,
    Message,
    ToolSpec,
    Usage,
)
from .factory import PROVIDER_REGISTRY, get_provider, list_provider_keys

__all__ = [
    "BaseProvider",
    "Capabilities",
    "ChatRequest",
    "ChatResponse",
    "ImageGenerationRequest",
    "ImageGenerationResult",
    "Message",
    "ToolSpec",
    "Usage",
    "get_provider",
    "list_provider_keys",
    "PROVIDER_REGISTRY",
]
