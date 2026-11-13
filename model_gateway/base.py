"""模型接入层统一数据契约与抽象基类。

设计目标：把 DeepSeek、Qwen、豆包、智谱、Kimi 等不同模型包成同一个"插座"，
上层业务只依赖这里的统一接口，不直接依赖任何一家的 SDK；换模型只改配置、不改业务代码。

本文件只定义"约定"（有哪些数据、有哪些方法），不包含具体调用实现。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterator, Literal, Optional

# 角色类型：system 设定人设/规则，user 用户，assistant 模型，tool 工具返回
Role = Literal["system", "user", "assistant", "tool"]


@dataclass
class Capabilities:
    """描述一个模型支持哪些能力，业务侧据此选择或降级。

    大白话：这是模型的"技能清单"，告诉上层它能不能看图、能不能流式输出等。
    """

    vision: bool = False          # 多模态：能否理解图片（OCR/VLM 用）
    streaming: bool = True        # 流式输出：一个字一个字往外蹦
    tool_calling: bool = False    # 函数调用/工具调用（多 Agent 编排用）
    json_mode: bool = False       # 能否稳定输出结构化 JSON
    reasoning: bool = False       # 是否带深度推理
    tts: bool = False             # 语音合成（部分平台另走专用接口）
    asr: bool = False             # 语音识别（多走专用接口，这里仅标记）
    image_generation: bool = False  # 文生图/图生图（如 Seedream）
    video_generation: bool = False  # 文生视频/图生视频（如 Seedance，异步任务）


@dataclass
class Message:
    """一条对话消息。

    content 为文本；images 为可选的图片列表（多模态时使用），
    元素可以是 http(s) 链接、本地路径，或 data:image/...;base64 的 data URI。
    """

    role: Role
    content: str = ""
    images: list[str] = field(default_factory=list)
    name: Optional[str] = None                 # role=tool 时的工具名
    tool_call_id: Optional[str] = None         # 工具调用的对应 id
    tool_calls: Optional[list[dict[str, Any]]] = None  # assistant 发起的工具调用

    @staticmethod
    def user(text: str, images: Optional[list[str]] = None) -> "Message":
        return Message(role="user", content=text, images=images or [])

    @staticmethod
    def system(text: str) -> "Message":
        return Message(role="system", content=text)

    @staticmethod
    def assistant(text: str) -> "Message":
        return Message(role="assistant", content=text)


@dataclass
class ToolSpec:
    """工具/函数规格（OpenAI function calling 风格）。

    name 工具名，description 说明，parameters 为 JSON Schema 字典。
    """

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ChatRequest:
    """统一的对话请求参数。"""

    messages: list[Message]
    model: Optional[str] = None            # 不传则用该 provider 的默认模型
    temperature: float = 0.7
    max_tokens: Optional[int] = None
    tools: Optional[list[ToolSpec]] = None
    tool_choice: Optional[str] = None      # "auto" / "none" / 指定工具名
    json_mode: bool = False                # 要求输出 JSON
    stream: bool = False
    stop: Optional[list[str]] = None
    extra: dict[str, Any] = field(default_factory=dict)  # 透传给各家的特殊参数


@dataclass
class Usage:
    """token 用量统计，用于成本与延迟分析。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class ChatResponse:
    """统一的对话返回结果，屏蔽各家字段差异。"""

    content: str
    model: str = ""
    finish_reason: Optional[str] = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    raw: Any = None                        # 原始响应，排查问题时用


@dataclass
class ImageGenerationRequest:
    """文生图统一请求参数。"""

    prompt: str
    model: Optional[str] = None
    size: Optional[str] = None              # 比例（如 "16:9"）或具体像素（如 "1024x1024"）
    n: int = 1
    response_format: str = "url"            # url | b64_json
    output_format: Optional[str] = None     # png | jpeg
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImageGenerationResult:
    """文生图返回结果（单张）。"""

    url: Optional[str] = None
    b64_json: Optional[str] = None
    model: str = ""
    raw: Any = None


class BaseProvider(ABC):
    """所有模型 Provider 的抽象基类（统一插座的"接口标准"）。

    子类必须实现 _name、_capabilities 以及 chat / stream_chat；
    通用的 OpenAI 兼容实现见 providers/openai_compatible.py。
    """

    #: 子类覆盖：provider 名称与默认能力
    _name: str = "base"
    _capabilities: Capabilities = Capabilities()

    def __init__(self, model: Optional[str] = None, **kwargs: Any) -> None:
        self.model = model
        self.init_kwargs = kwargs

    @property
    def name(self) -> str:
        return self._name

    @property
    def capabilities(self) -> Capabilities:
        return self._capabilities

    def supports(self, capability: str) -> bool:
        return bool(getattr(self._capabilities, capability, False))

    @abstractmethod
    def chat(self, request: ChatRequest) -> ChatResponse:
        """一次性返回完整回答。"""

    @abstractmethod
    def stream_chat(self, request: ChatRequest) -> Iterator[str]:
        """流式返回文本增量（逐段 yield 文本）。"""

    def close(self) -> None:
        """释放底层客户端资源（可选实现）。"""

    def __enter__(self) -> "BaseProvider":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
