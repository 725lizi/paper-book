"""聊天路由：把 /api/chat 与 /api/chat/stream 转成 model_gateway 调用，并统一映射错误。"""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any, Literal

import openai
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from model_gateway import ChatRequest, Message, get_provider
from model_gateway.base import BaseProvider

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

Role = Literal["system", "user", "assistant"]


class ChatMessage(BaseModel):
    """一条对话消息（对齐 model_gateway.Message 的入参子集）。"""

    role: Role = Field(..., description="system / user / assistant")
    content: str = Field(..., min_length=1, max_length=8000, description="消息正文")


class ChatRequestIn(BaseModel):
    """POST /api/chat 的请求体。"""

    messages: list[ChatMessage] = Field(..., min_length=1, max_length=50)


class ChatResponseOut(BaseModel):
    """POST /api/chat 的响应体。"""

    content: str = Field(..., description="模型回答")


def _create_provider() -> BaseProvider:
    """初始化 provider；密钥缺失、配置错误都在这里转成明确的 HTTP 错误。"""
    try:
        return get_provider()
    except RuntimeError as exc:  # 缺少 API Key / provider 被禁用
        logger.warning("模型 provider 不可用：%s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"模型服务未就绪：{exc}",
        ) from exc
    except (KeyError, FileNotFoundError) as exc:  # provider 名写错 / providers.yaml 缺失
        logger.exception("模型接入层配置错误")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"模型接入层配置错误：{exc}",
        ) from exc
    except Exception as exc:  # noqa: BLE001 - YAML 语法错误、依赖缺失等兜底
        logger.exception("模型接入层初始化失败")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"模型接入层初始化失败：{type(exc).__name__}",
        ) from exc


def _to_gateway_request(payload: ChatRequestIn) -> ChatRequest:
    """把 API 入参转换为 model_gateway 的统一请求对象。"""
    return ChatRequest(
        messages=[
            Message(role=item.role, content=item.content) for item in payload.messages
        ]
    )


def _http_error_from_exception(exc: Exception) -> HTTPException:
    """把 openai / 未知异常映射为面向调用方的状态码，避免裸 500 与堆栈外泄。"""
    if isinstance(exc, openai.AuthenticationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="模型鉴权失败：请检查 .env 中的 API Key 是否有效",
        )
    if isinstance(exc, openai.RateLimitError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="模型服务限流或额度不足，请稍后重试",
        )
    if isinstance(exc, openai.APITimeoutError):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="模型调用超时，请稍后重试",
        )
    if isinstance(exc, openai.APIConnectionError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="无法连接模型服务，请检查网络或 base_url 配置",
        )
    if isinstance(exc, openai.APIStatusError):
        logger.error("模型服务返回 HTTP %s：%s", exc.status_code, exc)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"模型服务返回异常状态：HTTP {exc.status_code}",
        )
    if isinstance(exc, openai.OpenAIError):
        logger.error("模型 SDK 错误：%s", exc)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"模型调用失败：{type(exc).__name__}",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"模型调用失败：{type(exc).__name__}",
    )


def _chat_blocking(gateway_request: ChatRequest) -> str:
    """同步调用模型（在线程池中执行，避免阻塞事件循环），用完即关闭连接。"""
    provider = _create_provider()
    try:
        response = provider.chat(gateway_request)
        logger.info(
            "provider=%s model=%s tokens=%s",
            provider.name,
            response.model,
            response.usage.total_tokens,
        )
        return response.content
    finally:
        provider.close()


def _sse(payload: dict[str, Any], event: str | None = None) -> str:
    """拼一条单行 SSE 消息，JSON 内的换行会被自动转义。"""
    prefix = f"event: {event}\n" if event else ""
    return f"{prefix}data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/chat", response_model=ChatResponseOut, summary="一次性对话")
async def chat(payload: ChatRequestIn) -> ChatResponseOut:
    """接收完整消息列表，返回模型完整回答。"""
    gateway_request = _to_gateway_request(payload)
    try:
        content = await run_in_threadpool(_chat_blocking, gateway_request)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一兜底，保证服务不崩
        logger.exception("模型调用失败")
        raise _http_error_from_exception(exc) from exc
    return ChatResponseOut(content=content)


@router.get("/chat/stream", summary="SSE 流式对话示例")
async def chat_stream(
    message: str = Query(..., min_length=1, max_length=4000, description="用户问题"),
) -> StreamingResponse:
    """以 SSE 逐段推送回答；错误在响应开始后通过 event: error 事件返回。"""
    provider = _create_provider()  # 在响应头发送前初始化，配置错误可返回真实状态码
    gateway_request = ChatRequest(messages=[Message.user(message)])

    async def event_generator() -> AsyncIterator[str]:
        try:
            # stream_chat 是同步生成器，放到线程池里逐段取，避免阻塞事件循环。
            async for piece in iterate_in_threadpool(provider.stream_chat(gateway_request)):
                yield _sse({"content": piece})
            yield "data: [DONE]\n\n"
        except Exception as exc:  # noqa: BLE001 - 响应已开始，只能通过 SSE 事件告知
            logger.exception("流式输出中断")
            error = _http_error_from_exception(exc)
            yield _sse({"code": error.status_code, "detail": error.detail}, event="error")
        finally:
            provider.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 让 Nginx 等反向代理不要缓冲 SSE
        },
    )
