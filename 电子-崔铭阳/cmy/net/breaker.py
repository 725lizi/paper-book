"""熔断器：连续失败就把这条线路"拉闸"，冷却后小流量试探，成功即恢复。

为什么需要：上游挂了的时候，继续每 0.5 秒重试只会让等待时间翻倍、现场更卡。
熔断让"已知坏掉的路"直接跳过，把时间留给备用线路和兜底话术。
"""

from __future__ import annotations

import time

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_s: float = 5.0,
        half_open_max: int = 1,
        clock=time.monotonic,
    ):
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_s = float(cooldown_s)
        self.half_open_max = max(1, int(half_open_max))
        self._clock = clock
        self._state = CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._half_calls = 0
        self.trips = 0  # 累计拉闸次数，报表用

    @property
    def state(self) -> str:
        # 只读访问时也推进冷却到期判定，方便展示
        if self._state == OPEN and self._clock() - self._opened_at >= self.cooldown_s:
            return HALF_OPEN
        return self._state

    def allow(self) -> bool:
        if self._state == CLOSED:
            return True
        if self._state == OPEN:
            if self._clock() - self._opened_at < self.cooldown_s:
                return False
            self._state = HALF_OPEN
            self._half_calls = 0
        # 半开：只放少量试探请求
        if self._half_calls < self.half_open_max:
            self._half_calls += 1
            return True
        return False

    def record_success(self) -> None:
        self._state = CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._half_calls = 0

    def record_failure(self) -> None:
        if self._state == HALF_OPEN:
            self._open()
            return
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._open()

    def _open(self) -> None:
        if self._state != OPEN:
            self.trips += 1
        self._state = OPEN
        self._opened_at = self._clock()
        self._half_calls = 0

    def snapshot(self) -> dict:
        return {
            "state": self.state,
            "failures": self._failures,
            "trips": self.trips,
            "cooldown_s": self.cooldown_s,
        }

    def __repr__(self) -> str:  # pragma: no cover
        return f"CircuitBreaker(state={self.state}, failures={self._failures})"
