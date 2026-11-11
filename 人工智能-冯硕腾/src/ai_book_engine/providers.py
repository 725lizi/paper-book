from __future__ import annotations

import base64
import json
import mimetypes
import os
from pathlib import Path
from typing import Any

import requests


def extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"模型输出中未找到JSON对象: {text[:200]}")
    return json.loads(text[start : end + 1])


class OpenAICompatibleClient:
    """Minimal client for DeepSeek and OpenAI-compatible VLM endpoints."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: int = 90,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @classmethod
    def from_env(cls, prefix: str) -> "OpenAICompatibleClient | None":
        api_key = os.getenv(f"{prefix}_API_KEY", "").strip()
        model = os.getenv(f"{prefix}_MODEL", "").strip()
        base_url = os.getenv(f"{prefix}_BASE_URL", "").strip()
        if prefix == "DEEPSEEK" and not base_url:
            base_url = "https://api.deepseek.com"
        if not (api_key and model and base_url):
            return None
        return cls(base_url=base_url, api_key=api_key, model=model)

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_path: Path | None = None,
    ) -> dict[str, Any]:
        user_content: str | list[dict[str, Any]] = user_prompt
        if image_path is not None:
            mime = mimetypes.guess_type(image_path.name)[0] or "image/png"
            encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
            user_content = [
                {"type": "text", "text": user_prompt},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{encoded}"},
                },
            ]
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        response = requests.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(
                item.get("text", "")
                for item in content
                if isinstance(item, dict)
            )
        return extract_json_object(str(content))

