"""埋点采集器：线程安全追加 JSONL，供服务端与浏览器上报共用。"""

from __future__ import annotations

import contextlib
import os

from .. import envfmt
from .schema import make_span, validate_span


class Recorder:
    def __init__(self, path: str | None = None, *, strict: bool = True):
        self.path = path or envfmt.path("logs", "latency.jsonl")
        self.strict = strict
        self._writer = envfmt.JsonlWriter(self.path)
        self.errors: list[str] = []

    def reset(self) -> None:
        self._writer.reset()

    def add(self, span: dict) -> dict:
        errs = validate_span(span)
        if errs:
            self.errors.extend(errs)
            if self.strict:
                raise ValueError(f"span 不合法: {errs}")
        self._writer.append(span)
        return span

    def stages(self, run_id: str, *, tier: str = "browser") -> "_StageScope":
        return _StageScope(self, run_id, tier)

    def close(self) -> None:
        pass  # 每条记录即写即刷，无需额外关闭


class _StageScope:
    """with rec.stages(run_id) as st: with st.stage("asr"): ..."""

    def __init__(self, rec: Recorder, run_id: str, tier: str):
        self.rec = rec
        self.run_id = run_id
        self.tier = tier
        self._t0 = envfmt.perf_ms()
        self._last = self._t0
        self.spans: list[dict] = []

    def offset(self) -> float:
        return envfmt.perf_ms() - self._t0

    @contextlib.contextmanager
    def stage(self, name: str, status: str = "ok", **attrs):
        start_off = self.offset()
        t0 = envfmt.perf_ms()
        real_status = status
        try:
            yield self
        except Exception:
            real_status = "error"
            raise
        finally:
            dur = envfmt.perf_ms() - t0
            span = make_span(
                name,
                self.run_id,
                tier=self.tier,
                start_ms=start_off,
                dur_ms=dur,
                status=real_status,
                attrs=attrs,
            )
            self.rec.add(span)
            self.spans.append(span)

    def mark(self, name: str, dur_ms: float, status: str = "ok", **attrs) -> dict:
        """已知耗时时直接记一条（例如浏览器侧已算好的指标）。"""
        span = make_span(
            name,
            self.run_id,
            tier=self.tier,
            start_ms=self.offset() - dur_ms,
            dur_ms=dur_ms,
            status=status,
            attrs=attrs,
        )
        self.rec.add(span)
        self.spans.append(span)
        return span
