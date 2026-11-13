"""主备路由：主 → 备 → 缓存 → 固定话术，每次切换都留痕。

一次 complete() 的输出就是一个"响应信封"，前端照它渲染：
    ok=true, degraded=false  → 正常答案
    ok=false, degraded=true  → 显示 message + 兜底文本，并提示"网络不太好"
"""

from __future__ import annotations

import os

from .. import envfmt
from ..latency.recorder import Recorder
from ..latency.schema import make_span, new_run_id
from .breaker import CircuitBreaker
from .fallback import CANNED_TEXT, AnswerCache, envelope
from .providers import MockProvider, policies_from_config, providers_from_config
from .retry import RetryExhausted, RetryPolicy, call_with_retry


class Router:
    def __init__(
        self,
        providers: list,
        *,
        policy: RetryPolicy | None = None,
        breaker_kwargs: dict | None = None,
        cache: AnswerCache | None = None,
        recorder: Recorder | None = None,
        canned_text: str = CANNED_TEXT,
    ):
        if not providers:
            raise ValueError("至少需要一个提供方（离线时用 MockProvider）")
        names = [p.name for p in providers]
        if len(names) != len(set(names)):
            raise ValueError(f"提供方名称必须唯一：{names}")
        self.providers = providers
        self.policy = policy or RetryPolicy()
        breaker_kwargs = breaker_kwargs or {}
        self.breakers = {p.name: CircuitBreaker(**breaker_kwargs) for p in providers}
        self.cache = cache
        self.recorder = recorder
        self.canned_text = canned_text

    # ---------- 埋点 ----------
    def _span(self, run_id: str, provider: str, attempt: int, status: str, dur_ms: float, **attrs) -> None:
        if not self.recorder:
            return
        payload = {"provider": provider, "attempt": attempt, **attrs}
        self.recorder.add(
            make_span(
                "llm",
                run_id,
                tier="server",
                start_ms=0.0,
                dur_ms=dur_ms,
                status=status,
                attempt=attempt,
                attrs=payload,
            )
        )

    # ---------- 主流程 ----------
    def complete(self, prompt: str, run_id: str | None = None, *, cache_write: bool = True) -> dict:
        run_id = run_id or new_run_id()
        t0 = envfmt.perf_ms()
        attempts: list[dict] = []
        errors: list[str] = []

        for p in self.providers:
            br = self.breakers[p.name]
            if not br.allow():
                errors.append(f"{p.name}: 熔断中，直接跳过")
                attempts.append({"provider": p.name, "attempt": 0, "ok": False, "skipped": True, "reason": "circuit_open"})
                self._span(run_id, p.name, 1, "degraded", 0.0, reason="circuit_open")
                continue

            def wrapped(attempt_no: int, _p=p):
                st = envfmt.perf_ms()
                try:
                    res = _p.complete(prompt)
                except Exception as exc:  # noqa: BLE001
                    self._span(run_id, _p.name, attempt_no, "error", envfmt.perf_ms() - st, error=str(exc)[:160])
                    raise
                self._span(run_id, _p.name, attempt_no, "ok", envfmt.perf_ms() - st, model=getattr(res, "model", ""))
                return res

            try:
                result, used = call_with_retry(wrapped, self.policy)
            except RetryExhausted as exc:
                br.record_failure()
                reason = str(exc.last_error) if exc.last_error else "unknown"
                errors.append(f"{p.name}: {reason}")
                attempts.append({"provider": p.name, "attempt": exc.attempts, "ok": False, "reason": reason[:200]})
                continue

            br.record_success()
            attempts.append({"provider": p.name, "attempt": used, "ok": True, "ms": round(result.total_ms, 1)})
            took = envfmt.perf_ms() - t0
            if cache_write and self.cache is not None:
                self.cache.put(prompt, result.text)
            return envelope(
                text=result.text,
                degraded=False,
                provider=p.name,
                attempts=attempts,
                took_ms=took,
                trace_id=run_id,
                errors=errors,
            )

        # 所有线路都失败 → 兜底
        cached = self.cache.get(prompt) if self.cache is not None else None
        if cached:
            text, fallback = cached, "cache"
            message = "网络有点不稳定，先把上次讲过的内容再说一遍。"
        else:
            text, fallback = self.canned_text, "static"
            message = "网络有点慢，我先说一句备用的，稍后再试一次。"
        took = envfmt.perf_ms() - t0
        self._span(run_id, "-", 1, "degraded", 0.0, fallback=fallback)
        return envelope(
            text=text,
            degraded=True,
            provider=None,
            attempts=attempts,
            took_ms=took,
            trace_id=run_id,
            fallback=fallback,
            message=message,
            errors=errors,
        )

    def health(self) -> list[dict]:
        return [{"provider": name, **br.snapshot()} for name, br in self.breakers.items()]

    # ---------- 构造 ----------
    @classmethod
    def from_config(cls, cfg_path: str | None = None, *, recorder: Recorder | None = None, offline: bool = False) -> "Router":
        path = cfg_path or envfmt.path("configs", "providers.json")
        cfg = envfmt.read_json(path, {}) or {}
        providers = providers_from_config(path)
        if offline:
            providers = [p for p in providers if isinstance(p, MockProvider)] or [MockProvider()]
        if not providers:
            providers = [MockProvider()]
        policy, bkwargs = policies_from_config(path)
        fallback_cfg = cfg.get("fallback") or {}
        cache_path = fallback_cfg.get("cache_path") or envfmt.path("logs", "answer_cache.json")
        if not os.path.isabs(cache_path):
            cache_path = envfmt.path(cache_path)
        cache = AnswerCache(cache_path)
        return cls(
            providers,
            policy=policy,
            breaker_kwargs={"failure_threshold": bkwargs[0], "cooldown_s": bkwargs[1], "half_open_max": bkwargs[2]},
            cache=cache,
            recorder=recorder,
            canned_text=fallback_cfg.get("canned_text") or CANNED_TEXT,
        )
