"""降级与兜底：上游全挂时也要给用户一个说法，绝不让页面白屏。

兜底顺序：本地缓存（上次答过的同类问题）→ 固定话术（canned_text）。
"""

from __future__ import annotations

import hashlib
import json
import os

from .. import envfmt

CANNED_TEXT = "模型服务暂时有点忙，先把绘本里的原文说给你听：小兔子在森林里找到了一个大萝卜，它决定和朋友们一起分享。"


def prompt_key(prompt: str) -> str:
    return hashlib.sha256(prompt.strip().encode("utf-8")).hexdigest()[:16]


class AnswerCache:
    """极简本地缓存：键是问题哈希，值是上次成功的回答。"""

    def __init__(self, path: str | None = None, max_entries: int = 200):
        self.path = path or envfmt.path("logs", "answer_cache.json")
        self.max_entries = max(1, int(max_entries))
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        data = envfmt.read_json(self.path, {})
        if isinstance(data, dict):
            self._data = {k: v for k, v in data.items() if isinstance(v, dict) and v.get("text")}

    def get(self, prompt: str) -> str | None:
        item = self._data.get(prompt_key(prompt))
        return item.get("text") if item else None

    def put(self, prompt: str, text: str) -> None:
        if not text:
            return
        key = prompt_key(prompt)
        self._data[key] = {"text": text, "ts": envfmt.iso(), "prompt_head": prompt[:40]}
        if len(self._data) > self.max_entries:
            # 按写入时间淘汰最旧的一批
            ordered = sorted(self._data.items(), key=lambda kv: kv[1].get("ts", ""))
            for k, _ in ordered[: len(self._data) - self.max_entries]:
                self._data.pop(k, None)
        self._save()

    def _save(self) -> None:
        try:
            envfmt.write_json(self.path, self._data)
        except OSError:
            pass  # 缓存写失败不影响主流程

    def __len__(self) -> int:
        return len(self._data)


def envelope(
    *,
    text: str,
    degraded: bool,
    provider: str | None,
    attempts: list,
    took_ms: float,
    trace_id: str,
    fallback: str | None = None,
    message: str = "",
    errors: list | None = None,
) -> dict:
    """统一响应信封：前端只看 ok/degraded/message 决定怎么显示。"""
    return {
        "ok": not degraded,
        "degraded": bool(degraded),
        "text": text,
        "provider": provider,
        "fallback": fallback,
        "attempts": attempts,
        "took_ms": round(took_ms, 2),
        "trace_id": trace_id,
        "message": message,
        "errors": errors or [],
    }
