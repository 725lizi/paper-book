"""重试、熔断、主备路由与降级的单元测试（不起网络，秒级完成）。"""

from __future__ import annotations

import os
import unittest

from cmy import envfmt
from cmy.net.breaker import CLOSED, HALF_OPEN, OPEN, CircuitBreaker
from cmy.net.fallback import AnswerCache
from cmy.net.providers import ProviderResult
from cmy.net.retry import ProviderError, RetryExhausted, RetryPolicy, call_with_retry
from cmy.net.router import Router


class FakeProvider:
    """按脚本返回文本或抛异常；最后一个行为会重复使用。"""

    def __init__(self, name: str, behaviors: list):
        self.name = name
        self.behaviors = list(behaviors)
        self.calls = 0

    def complete(self, prompt: str):
        self.calls += 1
        b = self.behaviors[min(self.calls - 1, len(self.behaviors) - 1)]
        if isinstance(b, Exception):
            raise b
        return ProviderResult(text=b, provider=self.name, total_ms=1.0)


def fast_policy(attempts: int = 3) -> RetryPolicy:
    return RetryPolicy(attempts=attempts, base_delay_s=0.0, factor=1.0, jitter=0.0, max_delay_s=0.0, sleep=lambda _s: None)


class RetryTest(unittest.TestCase):
    def test_retry_then_success(self):
        attempts = {"n": 0}

        def fn(attempt):
            attempts["n"] += 1
            if attempt < 3:
                raise ProviderError("boom", status=500)
            return "ok"

        value, used = call_with_retry(fn, fast_policy(3))
        self.assertEqual(value, "ok")
        self.assertEqual(used, 3)
        self.assertEqual(attempts["n"], 3)

    def test_non_retryable_stops_immediately(self):
        def fn(attempt):
            raise ProviderError("bad key", status=401)

        with self.assertRaises(RetryExhausted) as ctx:
            call_with_retry(fn, fast_policy(3))
        self.assertEqual(ctx.exception.attempts, 1)

    def test_exhausted_after_attempts(self):
        def fn(attempt):
            raise ProviderError("still bad", status=500)

        with self.assertRaises(RetryExhausted) as ctx:
            call_with_retry(fn, fast_policy(2))
        self.assertEqual(ctx.exception.attempts, 2)


class BreakerTest(unittest.TestCase):
    def test_open_half_open_closed(self):
        now = [1000.0]
        br = CircuitBreaker(failure_threshold=2, cooldown_s=5.0, half_open_max=1, clock=lambda: now[0])
        self.assertEqual(br.state, CLOSED)
        self.assertTrue(br.allow())
        br.record_failure()
        self.assertEqual(br.state, CLOSED)
        br.record_failure()
        self.assertEqual(br.state, OPEN)
        self.assertFalse(br.allow())
        now[0] += 6.0
        self.assertTrue(br.allow())
        self.assertEqual(br.state, HALF_OPEN)
        br.record_success()
        self.assertEqual(br.state, CLOSED)
        self.assertEqual(br.snapshot()["trips"], 1)

    def test_half_open_failure_reopens(self):
        now = [0.0]
        br = CircuitBreaker(failure_threshold=1, cooldown_s=1.0, half_open_max=1, clock=lambda: now[0])
        br.record_failure()
        now[0] += 2.0
        self.assertTrue(br.allow())
        br.record_failure()
        self.assertEqual(br.state, OPEN)


class RouterTest(unittest.TestCase):
    def _cache(self) -> AnswerCache:
        return AnswerCache(os.path.join(envfmt.temp_dir("cache-"), "cache.json"))

    def test_switch_to_backup(self):
        primary = FakeProvider("primary", [ProviderError("down", status=500)])
        backup = FakeProvider("backup", ["backup answer"])
        router = Router([primary, backup], policy=fast_policy(2), breaker_kwargs={"failure_threshold": 5}, cache=self._cache())
        res = router.complete("q")
        self.assertFalse(res["degraded"])
        self.assertEqual(res["provider"], "backup")
        self.assertEqual(res["text"], "backup answer")
        self.assertGreaterEqual(len(res["attempts"]), 2)

    def test_degrade_to_static_without_cache(self):
        a = FakeProvider("primary", [ProviderError("down", status=500)])
        b = FakeProvider("backup", [ProviderError("down", status=500)])
        router = Router([a, b], policy=fast_policy(2), breaker_kwargs={"failure_threshold": 5}, cache=self._cache())
        res = router.complete("q")
        self.assertTrue(res["degraded"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["fallback"], "static")
        self.assertTrue(res["text"])
        self.assertTrue(res["message"])
        self.assertTrue(res["trace_id"])

    def test_degrade_to_cache(self):
        cache = self._cache()
        cache.put("q", "上次的答案")
        a = FakeProvider("primary", [ProviderError("down", status=500)])
        b = FakeProvider("backup", [ProviderError("down", status=500)])
        router = Router([a, b], policy=fast_policy(1), breaker_kwargs={"failure_threshold": 5}, cache=cache)
        res = router.complete("q")
        self.assertTrue(res["degraded"])
        self.assertEqual(res["fallback"], "cache")
        self.assertEqual(res["text"], "上次的答案")

    def test_success_writes_cache(self):
        cache = self._cache()
        a = FakeProvider("primary", ["好答案"])
        router = Router([a], policy=fast_policy(1), cache=cache)
        res = router.complete("q")
        self.assertFalse(res["degraded"])
        self.assertEqual(cache.get("q"), "好答案")

    def test_open_breaker_skips_provider(self):
        a = FakeProvider("primary", ["never"])
        b = FakeProvider("backup", ["backup"])
        router = Router([a, b], policy=fast_policy(1), breaker_kwargs={"failure_threshold": 2}, cache=self._cache())
        br = router.breakers["primary"]
        br.record_failure()
        br.record_failure()
        self.assertFalse(br.allow())
        res = router.complete("q")
        self.assertEqual(a.calls, 0)
        self.assertEqual(res["provider"], "backup")

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            Router([FakeProvider("x", ["a"]), FakeProvider("x", ["b"])])


if __name__ == "__main__":
    unittest.main()
