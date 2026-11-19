"""通用 OpenAI 兼容实现。

DeepSeek、Qwen（DashScope 兼容模式）、智谱 GLM、Kimi(Moonshot)、豆包（火山方舟）
都提供 OpenAI 兼容的 HTTP 接口，因此可以共用这一套实现，差异只在 base_url / model / 密钥。

各具体 Provider 用子类继承本类，仅在需要特殊参数时覆盖对应方法。
"""
from __future__ import annotations

import base64
import io
import mimetypes
from pathlib import Path
from typing import Any, Iterator, Optional

from PIL import Image

from ..base import (
    Capabilities,
    ChatRequest,
    ChatResponse,
    ImageGenerationRequest,
    ImageGenerationResult,
    Message,
    ToolSpec,
    Usage,
)

try:
    from openai import OpenAI
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "未安装 openai 包，请先执行：python -m pip install openai"
    ) from exc


# 文生图比例 -> 1.5K 档合法像素（取值来自官方 Seedream 尺寸表，清晰度与成本平衡）
_IMAGE_RATIO_PRESETS: dict[str, str] = {
    "1:1": "1536x1536",
    "4:3": "1792x1344",
    "3:4": "1344x1792",
    "16:9": "2048x1152",
    "9:16": "1152x2048",
    "3:2": "1872x1248",
    "2:3": "1248x1872",
    "21:9": "2352x1008",
}
# 分辨率档位：方舟文生图接口直接支持
_IMAGE_SIZE_TIERS = {"1k", "1.5k", "2k"}


def _normalize_image_size(size: Optional[str]) -> Optional[str]:
    """把上层友好的"比例/档位"表达归一到方舟文生图合法的 size。

    - "16:9" 等比例：映射到 1.5K 档对应的合法像素
    - "1K/1.5K/2K" 档位、"宽x高" 像素：原样透传
    - 空值：返回 None（不传，让接口用默认值）
    - 无法识别：原样透传，交给接口明确报错，避免静默吞掉
    """
    if not size:
        return None
    text = size.strip()
    if not text:
        return None
    key = text.lower()
    if key in _IMAGE_SIZE_TIERS:
        return text
    if "x" in key:
        return text
    if ":" in text:
        mapped = _IMAGE_RATIO_PRESETS.get(text)
        if mapped:
            return mapped
    return text


def _prepare_local_image(path: Path) -> tuple[str, bytes]:
    with Image.open(path) as source:
        width, height = source.size
        if max(width, height) <= 1200 and path.stat().st_size <= 1_000_000:
            mime, _ = mimetypes.guess_type(str(path))
            return mime or "image/png", path.read_bytes()
        image = source.convert("RGB")
        if max(image.size) > 1200:
            image.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=86, optimize=True)
        return "image/jpeg", buffer.getvalue()


def _image_to_image_url(image: str) -> dict[str, str]:
    """把图片输入统一成 OpenAI 的 image_url 对象。

    支持：http(s) 链接、data URI、本地文件路径（本地文件转 base64）。
    """
    if image.startswith(("http://", "https://", "data:")):
        return {"url": image}

    path = Path(image)
    if not path.exists():
        raise FileNotFoundError(f"图片不存在：{image}")
    try:
        mime, payload = _prepare_local_image(path)
    except Exception:
        # Keep the original bytes for formats PIL cannot decode.
        mime, _ = mimetypes.guess_type(str(path))
        mime = mime or "image/png"
        payload = path.read_bytes()
    b64 = base64.b64encode(payload).decode("utf-8")
    return {"url": f"data:{mime};base64,{b64}"}


def _message_to_openai(message: Message) -> dict[str, Any]:
    """统一 Message -> OpenAI 消息字典。"""
    out: dict[str, Any] = {"role": message.role}

    if message.images:
        content: list[dict[str, Any]] = []
        if message.content:
            content.append({"type": "text", "text": message.content})
        for img in message.images:
            content.append({"type": "image_url", "image_url": _image_to_image_url(img)})
        out["content"] = content
    else:
        out["content"] = message.content

    if message.name is not None:
        out["name"] = message.name
    if message.tool_call_id is not None:
        out["tool_call_id"] = message.tool_call_id
    if message.tool_calls:
        out["tool_calls"] = message.tool_calls
    return out


def _tools_to_openai(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools
    ]


class OpenAICompatibleProvider:
    """OpenAI 兼容 Provider 的通用实现（Mixin 风格，配合子类使用）。

    子类需设置 _name、_capabilities，并在 __init__ 传入 base_url / api_key / model。
    """

    _name: str = "openai_compatible"
    _capabilities: Capabilities = Capabilities()

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: Optional[str] = None,
        default_model: Optional[str] = None,
        capabilities: Optional[Capabilities] = None,
        timeout: float = 60.0,
        **kwargs: Any,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model or default_model
        self.default_model = default_model
        if capabilities is not None:
            self._capabilities = capabilities
        self.client = OpenAI(
            base_url=base_url,
            api_key=api_key or "missing-key",
            timeout=timeout,
            **kwargs,
        )

    # ---- 属性，保持与 BaseProvider 一致的接口外观 ----
    @property
    def name(self) -> str:
        return self._name

    def supports(self, capability: str) -> bool:
        return bool(getattr(self._capabilities, capability, False))

    def _build_kwargs(self, request: ChatRequest) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": request.model or self.model,
            "messages": [_message_to_openai(m) for m in request.messages],
            "temperature": request.temperature,
        }
        if request.max_tokens is not None:
            kwargs["max_tokens"] = request.max_tokens
        if request.stop:
            kwargs["stop"] = request.stop
        if request.tools:
            kwargs["tools"] = _tools_to_openai(request.tools)
        if request.tool_choice:
            kwargs["tool_choice"] = request.tool_choice
        if request.json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        kwargs.update(request.extra or {})
        return kwargs

    def chat(self, request: ChatRequest) -> ChatResponse:
        resp = self.client.chat.completions.create(**self._build_kwargs(request))
        choice = resp.choices[0]
        message = choice.message
        usage = getattr(resp, "usage", None)
        return ChatResponse(
            content=message.content or "",
            model=getattr(resp, "model", ""),
            finish_reason=choice.finish_reason,
            tool_calls=getattr(message, "tool_calls", None) or [],
            usage=Usage(
                prompt_tokens=getattr(usage, "prompt_tokens", 0) if usage else 0,
                completion_tokens=getattr(usage, "completion_tokens", 0) if usage else 0,
                total_tokens=getattr(usage, "total_tokens", 0) if usage else 0,
            ),
            raw=resp,
        )

    def stream_chat(self, request: ChatRequest) -> Iterator[str]:
        stream = self.client.chat.completions.create(
            **self._build_kwargs(request), stream=True
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            piece = getattr(delta, "content", None)
            if piece:
                yield piece

    def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        """文生图：走 OpenAI 兼容的 images/generations，同步返回图片链接或 base64。"""
        kwargs: dict[str, Any] = {
            "model": request.model or getattr(self, "image_model", None) or self.model,
            "prompt": request.prompt,
            "response_format": request.response_format,
        }
        normalized_size = _normalize_image_size(request.size)
        if normalized_size:
            kwargs["size"] = normalized_size
        if request.output_format:
            kwargs["output_format"] = request.output_format
        if request.n and request.n != 1:
            kwargs["n"] = request.n
        kwargs.update(request.extra or {})
        resp = self.client.images.generate(**kwargs)
        item = resp.data[0]
        return ImageGenerationResult(
            url=getattr(item, "url", None),
            b64_json=getattr(item, "b64_json", None),
            model=getattr(resp, "model", "") or request.model or self.model or "",
            raw=resp,
        )

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()
