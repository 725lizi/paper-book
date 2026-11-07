"""调用日志工具：把一次模型调用记录成 JSON Lines，日志失败不影响主调用。"""
from __future__ import annotations

import inspect
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Optional

_MODULE_LOGGER = logging.getLogger(__name__)

DEFAULT_MAX_CHARS = 2000
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DIR = PROJECT_ROOT / "logs"

# 同一进程内所有 CallLogger 共用一把锁；跨进程依赖 O_APPEND 的顺序追加。
_WRITE_LOCK = threading.Lock()

# 只做“兜底脱敏”：绝不主动读取 provider 的 api_key / 请求头。
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{8,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|secret)\b(\s*[=:]\s*)[^\s,;\"']+"
        ),
        r"\1\2[REDACTED]",
    ),
)


def _redact_secrets(text: str) -> str:
    """把常见密钥形态替换为占位符，避免错误信息或用户输入把 Key 带进日志。"""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _truncate_text(text: str, max_chars: Optional[int]) -> str:
    """按字符数截断，并在结尾保留截断说明；max_chars=None 表示不截断。"""
    if max_chars is None or len(text) <= max_chars:
        return text

    suffix = f"…[truncated {len(text) - max_chars} chars]"
    keep = max_chars - len(suffix)
    if keep <= 0:
        return text[:max_chars]
    return text[:keep] + suffix


class CallState:
    """with 块内的调用状态：把响应放进来，日志才能记录输出与 token。"""

    def __init__(self) -> None:
        self.response: Any = None

    def set_response(self, response: Any) -> Any:
        """保存响应并原样返回，方便写成 state.set_response(provider.chat(req))。"""
        self.response = response
        return response


class CallLogger:
    """JSON Lines 调用日志器：线程安全、目录自动创建、失败静默降级。"""

    def __init__(
        self,
        log_dir: str | Path | None = None,
        max_chars: Optional[int] = DEFAULT_MAX_CHARS,
    ) -> None:
        self.log_dir = Path(log_dir).expanduser() if log_dir else DEFAULT_LOG_DIR
        self.max_chars = None if max_chars is None else max(0, int(max_chars))
        self.last_log_path: Optional[Path] = None
        self._ensure_log_dir()

    def _ensure_log_dir(self) -> None:
        """提前建目录；失败只告警，不阻断后续模型调用。"""
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _MODULE_LOGGER.warning("调用日志目录不可用（不影响主调用）：%s", exc)

    def path_for(self, when: Optional[datetime] = None) -> Path:
        """返回某个时间点对应的日志文件路径（默认今天）。"""
        moment = when or datetime.now().astimezone()
        return self.log_dir / f"calls_{moment:%Y%m%d}.jsonl"

    def call(self, provider: Any, request: Any) -> Any:
        """调用 provider.chat(request)，成功或失败都记一条，再返回原响应。"""
        started_at = datetime.now().astimezone()
        started = time.perf_counter()
        try:
            response = provider.chat(request)
        except BaseException as exc:
            self._record(provider, request, None, started_at, started, exc)
            raise
        self._record(provider, request, response, started_at, started, None)
        return response

    @contextmanager
    def track(self, provider: Any, request: Any) -> Iterator[CallState]:
        """上下文管理器：with 块里调用模型，并把响应放进 state。

        用法：
            with logger.track(provider, request) as state:
                state.response = provider.chat(request)
        """
        started_at = datetime.now().astimezone()
        started = time.perf_counter()
        state = CallState()
        try:
            yield state
        except BaseException as exc:
            self._record(provider, request, None, started_at, started, exc)
            raise
        else:
            self._record(provider, request, state.response, started_at, started, None)

    def tracked(
        self,
        func: Optional[Callable[..., Any]] = None,
        *,
        provider_arg: str = "provider",
        request_arg: str = "request",
    ) -> Callable[..., Any]:
        """装饰器：仅用于同步函数；函数需有 provider / request 参数（名字可改）。

        用法：
            @logger.tracked
            def ask(provider, request):
                return provider.chat(request)
        """

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            signature = inspect.signature(fn)

            @wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                provider = None
                request = None
                try:
                    bound = signature.bind_partial(*args, **kwargs)
                    provider = bound.arguments.get(provider_arg)
                    request = bound.arguments.get(request_arg)
                except TypeError:
                    # 绑定失败也照常执行，日志里记为 unknown。
                    pass

                started_at = datetime.now().astimezone()
                started = time.perf_counter()
                try:
                    response = fn(*args, **kwargs)
                except BaseException as exc:
                    self._record(provider, request, None, started_at, started, exc)
                    raise
                self._record(provider, request, response, started_at, started, None)
                return response

            return wrapper

        return decorator(func) if func is not None else decorator

    # ---- 记录组装 ----

    def _record(
        self,
        provider: Any,
        request: Any,
        response: Any,
        started_at: datetime,
        started: float,
        error: Optional[BaseException],
    ) -> None:
        """组装并写入一条记录；这里任何异常都不能影响主调用。"""
        try:
            record = self._build_record(
                provider=provider,
                request=request,
                response=response,
                latency_ms=round((time.perf_counter() - started) * 1000, 3),
                success=error is None,
                error=error,
                timestamp=started_at,
            )
            self._append(record, started_at)
        except Exception as exc:  # noqa: BLE001 - 日志失败必须静默降级
            self._warn("调用日志组装失败（不影响主调用）：%s", exc)

    def _build_record(
        self,
        *,
        provider: Any,
        request: Any,
        response: Any,
        latency_ms: float,
        success: bool,
        error: Optional[BaseException],
        timestamp: datetime,
    ) -> dict[str, Any]:
        model = (
            self._response_model(response)
            or self._safe_text(self._get(request, "model", ""))
            or self._provider_model(provider)
            or "unknown"
        )
        content = self._safe_text(self._get(response, "content", "")) if success else ""
        finish_reason = self._get(response, "finish_reason", None) if success else None

        return {
            "timestamp": timestamp.isoformat(timespec="milliseconds"),
            "provider": self._provider_name(provider),
            "model": model,
            "messages": self._messages_for_log(request),
            "content": content,
            "usage": self._usage_for_log(response) if success else _empty_usage(),
            "latency_ms": latency_ms,
            "success": success,
            "error": None if error is None else self._safe_text(self._format_error(error)),
            "finish_reason": (
                self._safe_text(str(finish_reason)) if finish_reason is not None else None
            ),
        }

    def _messages_for_log(self, request: Any) -> list[dict[str, Any]]:
        """只记录角色/文本等轻量字段，图片只记数量，避免 base64 撑爆日志。"""
        messages = self._get(request, "messages", [])
        if messages is None:
            return []
        if isinstance(messages, (str, bytes, Mapping)):
            messages = [messages]

        try:
            iterable = list(messages)
        except TypeError:
            iterable = [messages]

        return [self._message_for_log(message) for message in iterable]

    def _message_for_log(self, message: Any) -> dict[str, Any]:
        role = self._get(message, "role", "unknown")
        item: dict[str, Any] = {
            "role": str(role) if role else "unknown",
            "content": self._safe_text(self._get(message, "content", "")),
        }

        name = self._get(message, "name", None)
        if name:
            item["name"] = self._safe_text(str(name))

        tool_call_id = self._get(message, "tool_call_id", None)
        if tool_call_id:
            item["tool_call_id"] = self._safe_text(str(tool_call_id))

        images = self._get(message, "images", None)
        if images:
            try:
                item["image_count"] = len(images)
            except TypeError:
                item["image_count"] = 1

        tool_calls = self._get(message, "tool_calls", None)
        if tool_calls:
            try:
                item["tool_call_count"] = len(tool_calls)
            except TypeError:
                item["tool_call_count"] = 1

        return item

    def _usage_for_log(self, response: Any) -> dict[str, int]:
        usage = self._get(response, "usage", None)
        return {
            "prompt_tokens": _as_int(self._get(usage, "prompt_tokens", 0)),
            "completion_tokens": _as_int(
                self._get(usage, "completion_tokens", 0)
            ),
            "total_tokens": _as_int(self._get(usage, "total_tokens", 0)),
        }

    def _provider_name(self, provider: Any) -> str:
        if provider is None:
            return "unknown"
        try:
            name = getattr(provider, "name", None)
            if callable(name):
                name = name()
            return str(name) if name else type(provider).__name__
        except Exception:  # noqa: BLE001 - 属性异常不影响日志
            return type(provider).__name__

    def _provider_model(self, provider: Any) -> str:
        if provider is None:
            return ""
        try:
            model = getattr(provider, "model", None)
            return str(model) if model else ""
        except Exception:  # noqa: BLE001
            return ""

    def _response_model(self, response: Any) -> str:
        model = self._get(response, "model", "")
        return str(model) if model else ""

    def _safe_text(self, value: Any) -> str:
        """统一转字符串 → 脱敏 → 截断；任何对象都不会让日志崩溃。"""
        if value is None:
            return ""

        if not isinstance(value, str):
            try:
                if isinstance(value, (Mapping, list, tuple)):
                    value = json.dumps(value, ensure_ascii=False, default=str)
                elif isinstance(value, bytes):
                    value = value.decode("utf-8", errors="replace")
                else:
                    value = str(value)
            except Exception:  # noqa: BLE001
                value = repr(value)

        return _truncate_text(_redact_secrets(value), self.max_chars)

    @staticmethod
    def _format_error(error: BaseException) -> str:
        name = type(error).__name__
        message = str(error).strip()
        return f"{name}: {message}" if message else name

    @staticmethod
    def _get(obj: Any, key: str, default: Any = None) -> Any:
        """同时兼容 dataclass 对象和 dict 请求/响应。"""
        if obj is None:
            return default
        try:
            if isinstance(obj, Mapping):
                return obj.get(key, default)
            return getattr(obj, key, default)
        except Exception:  # noqa: BLE001 - 属性可能来自第三方对象
            return default

    # ---- 文件写入 ----

    def _append(self, record: dict[str, Any], when: datetime) -> None:
        """单行 JSON + O_APPEND 追加，目录缺失自动创建，失败只告警。"""
        path = self.path_for(when)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(
                record, ensure_ascii=False, separators=(",", ":"), default=str
            ) + "\n"
            data = line.encode("utf-8")

            with _WRITE_LOCK:
                fd = os.open(
                    path,
                    os.O_APPEND
                    | os.O_CREAT
                    | os.O_WRONLY
                    | getattr(os, "O_BINARY", 0),
                    0o644,
                )
                try:
                    view = memoryview(data)
                    while view:
                        written = os.write(fd, view)
                        if written <= 0:
                            raise OSError("日志写入返回 0 字节")
                        view = view[written:]
                finally:
                    os.close(fd)

            self.last_log_path = path
        except Exception as exc:  # noqa: BLE001 - 日志失败不影响主调用
            self._warn("调用日志写入失败（不影响主调用）：%s", exc)

    @staticmethod
    def _warn(message: str, *args: Any) -> None:
        try:
            _MODULE_LOGGER.warning(message, *args)
        except Exception:  # noqa: BLE001
            pass


def _empty_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


_DEFAULT_LOGGER = CallLogger()


def log_call(
    provider: Any,
    request: Any,
    *,
    logger: Optional[CallLogger] = None,
) -> Any:
    """便捷函数：内部执行 provider.chat(request) 并自动记录日志。"""
    return (logger or _DEFAULT_LOGGER).call(provider, request)


__all__ = [
    "CallLogger",
    "CallState",
    "DEFAULT_LOG_DIR",
    "DEFAULT_MAX_CHARS",
    "log_call",
]
