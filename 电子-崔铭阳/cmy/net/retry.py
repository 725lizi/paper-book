"""超时、重试与退避。

原则：
1. 只重试「重试有意义」的错误：超时、连接失败、429、5xx；401/403/400 不重试。
2. 指数退避 + 抖动，避免多个请求同时重试把上游打垮。
3. 重试次数有限，耗时有上限，绝不无限等（否则网页就白屏了）。
"""

from __future__ import annotations

import random
import socket
import time
from dataclasses import dataclass, field
from typing import Callable

RETRYABLE_STATUSES = (408, 425, 429, 500, 502, 503, 504)


class ProviderError(Exception):
    """上游模型服务错误。status 为 None 表示网络层失败（连不上/超时）。"""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        if retryable is None:
            retryable = status is None or status in RETRYABLE_STATUSES
        self.retryable = bool(retryable)

    def __str__(self) -> str:  # pragma: no cover - 展示用
        if self.status is None:
            return f"[网络] {self.message}"
        return f"[HTTP {self.status}] {self.message}"


class RetryExhausted(Exception):
    def __init__(self, attempts: int, last_error: Exception | None):
        super().__init__(f"重试 {attempts} 次仍失败：{last_error}")
        self.attempts = attempts
        self.last_error = last_error


@dataclass
class RetryPolicy:
    attempts: int = 3
    base_delay_s: float = 0.15
    factor: float = 2.0
    jitter: float = 0.15
    max_delay_s: float = 2.0
    #: 可注入假 sleep，测试里换成 no-op 让测试瞬间跑完
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def delay(self, attempt: int, rng: random.Random | None = None) -> float:
        d = min(self.max_delay_s, self.base_delay_s * (self.factor ** max(0, attempt - 1)))
        if self.jitter:
            r = rng or random
            d *= 1.0 + r.uniform(-self.jitter, self.jitter)
        return max(0.0, d)


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, ProviderError):
        return exc.retryable
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError)):
        return True
    # ConnectionRefusedError / NetworkUnreachableError / urllib 的 OSError 包装
    if isinstance(exc, OSError):
        return True
    return False


def call_with_retry(fn: Callable[[int], object], policy: RetryPolicy | None = None, on_attempt=None):
    """执行 fn(attempt)；成功返回 (结果, 实际尝试次数)，失败抛 RetryExhausted。"""
    policy = policy or RetryPolicy()
    last: Exception | None = None
    used = 0
    for attempt in range(1, max(1, policy.attempts) + 1):
        used = attempt
        try:
            value = fn(attempt)
            if on_attempt:
                on_attempt(attempt, value, None)
            return value, attempt
        except Exception as exc:  # noqa: BLE001 - 需要按错误类型分类
            last = exc
            if on_attempt:
                on_attempt(attempt, None, exc)
            if attempt >= policy.attempts or not is_retryable(exc):
                break
            policy.sleep(policy.delay(attempt))
    raise RetryExhausted(used, last)
