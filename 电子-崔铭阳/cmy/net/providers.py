"""模型服务适配层：OpenAI 兼容 HTTP 提供方 + 离线 mock 提供方。

换模型只改 configs/providers.json；本文件不出现任何具体厂商的业务逻辑。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .. import envfmt
from .retry import ProviderError

SYSTEM_PROMPT = "你是儿童绘本伴读助手，回答要用简单、友好、适合 6-8 岁孩子的话，不说教、不吓人。"
DEFAULT_CHAT_PATH = "/chat/completions"


@dataclass
class ProviderResult:
    text: str
    provider: str
    model: str = ""
    first_byte_ms: float = 0.0
    total_ms: float = 0.0
    meta: dict = field(default_factory=dict)


class MockProvider:
    """离线提供方：不联网、确定输出，用于开发期把链路跑通。"""

    def __init__(self, name: str = "local_mock", model: str = "mock-v0", delay_s: float = 0.12, text: str | None = None):
        self.name = name
        self.model = model
        self.delay_s = max(0.0, float(delay_s))
        self.text = text or "（离线 mock 回答）小兔子把大萝卜分给了森林里的朋友，大家都很开心。"

    def complete(self, prompt: str, *, timeout_s: float | None = None) -> ProviderResult:
        t0 = envfmt.perf_ms()
        if self.delay_s:
            time.sleep(self.delay_s)
        total = envfmt.perf_ms() - t0
        return ProviderResult(
            text=self.text,
            provider=self.name,
            model=self.model,
            first_byte_ms=total,
            total_ms=total,
            meta={"prompt_chars": len(prompt)},
        )


class HttpProvider:
    """OpenAI 兼容 /chat/completions。超时由 urllib 控制，不读环境代理。"""

    def __init__(
        self,
        name: str,
        base_url: str,
        *,
        api_key: str = "",
        model: str = "",
        timeout_s: float = 8.0,
        chat_path: str = DEFAULT_CHAT_PATH,
        temperature: float = 0.7,
        max_tokens: int = 0,
    ):
        self.name = name
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self.timeout_s = float(timeout_s)
        self.chat_path = "" if not chat_path else (chat_path if chat_path.startswith("/") else "/" + chat_path)
        self.temperature = temperature
        self.max_tokens = max(0, int(max_tokens or 0))

    def endpoint(self) -> str:
        if not self.chat_path:
            return self.base_url
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return self.base_url + self.chat_path

    def complete(self, prompt: str, *, timeout_s: float | None = None) -> ProviderResult:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": self.temperature,
            "stream": False,
        }
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.endpoint(), data=data, headers=headers, method="POST")

        t0 = envfmt.perf_ms()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s) as resp:
                first = envfmt.perf_ms()
                raw = resp.read()
                total = envfmt.perf_ms()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            raise ProviderError(f"上游返回 HTTP {exc.code} {body}", status=exc.code) from None
        except urllib.error.URLError as exc:
            raise ProviderError(f"连接失败：{getattr(exc, 'reason', exc)}", status=None) from None
        except (TimeoutError, OSError) as exc:
            raise ProviderError(f"连接异常：{exc}", status=None) from None

        text = self._extract_text(raw)
        return ProviderResult(
            text=text,
            provider=self.name,
            model=self.model,
            first_byte_ms=first - t0,
            total_ms=total - t0,
            meta={"bytes": len(raw)},
        )

    @staticmethod
    def _extract_text(raw: bytes) -> str:
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            raise ProviderError("上游返回的不是 JSON", status=None, retryable=False) from None
        if isinstance(obj, dict):
            if obj.get("text"):
                return str(obj["text"])
            choices = obj.get("choices")
            if isinstance(choices, list) and choices:
                first = choices[0] or {}
                msg = first.get("message") or {}
                if msg.get("content"):
                    return str(msg["content"])
                if first.get("text"):
                    return str(first["text"])
            if obj.get("response"):
                return str(obj["response"])
        raise ProviderError("上游 JSON 里找不到文本字段", status=None, retryable=False)


def providers_from_config(cfg_path: str | None = None) -> list:
    """按配置构造提供方列表；enabled=false 或缺 base_url 的自动跳过。"""
    path = cfg_path or envfmt.path("configs", "providers.json")
    cfg = envfmt.read_json(path, {}) or {}
    out = []
    for item in cfg.get("providers", []):
        kind = item.get("kind", "openai")
        name = item.get("name") or kind
        key_env = item.get("api_key_env") or ""
        api_key = os.environ.get(key_env, "") if key_env else ""
        enabled = bool(item.get("enabled", True))
        # 允许“有 Key 才启用”：没 Key 时不发无效请求、直接走 mock，
        # 避免每次问答都先 401 再重试，拖慢离线演示。
        if not enabled and not (item.get("auto_enable_with_key") and api_key):
            continue
        if kind == "mock":
            out.append(
                MockProvider(
                    name=name,
                    model=item.get("model", "mock-v0"),
                    delay_s=float(item.get("delay_s", 0.12)),
                )
            )
            continue
        base_url = item.get("base_url") or ""
        if not base_url:
            continue
        out.append(
            HttpProvider(
                name,
                base_url,
                api_key=api_key,
                model=item.get("model", ""),
                timeout_s=float(item.get("timeout_s", 8.0)),
                max_tokens=int(item.get("max_tokens") or 0),
            )
        )
    return out


def policies_from_config(cfg_path: str | None = None):
    from .retry import RetryPolicy

    path = cfg_path or envfmt.path("configs", "providers.json")
    cfg = envfmt.read_json(path, {}) or {}
    r = cfg.get("retry") or {}
    b = cfg.get("breaker") or {}
    return RetryPolicy(
        attempts=int(r.get("attempts", 3)),
        base_delay_s=float(r.get("base_delay_s", 0.15)),
        factor=float(r.get("factor", 2.0)),
        jitter=float(r.get("jitter", 0.15)),
        max_delay_s=float(r.get("max_delay_s", 2.0)),
    ), (int(b.get("failure_threshold", 3)), float(b.get("cooldown_s", 5.0)), int(b.get("half_open_max", 1)))
