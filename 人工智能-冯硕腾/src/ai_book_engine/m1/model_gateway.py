from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)

from model_gateway.base import ChatRequest, Message
from model_gateway.factory import get_provider


# 可重试的瞬时错误：请求本身没毛病，断网、超时、限流、服务端5xx，重发大概率能成。
TRANSIENT_ERRORS = (
    APIConnectionError,
    APITimeoutError,
    RateLimitError,
    InternalServerError,
)


PAGE_SYSTEM_PROMPT = '''
你是儿童绘本书页视觉理解器。只依据图片和OCR回答，不续写故事。
无法确认的字段使用null或空数组，不能编造。必须区分角色、动作、关系、
关键物体、场景和画面文字。bbox使用原图像素坐标[x1,y1,x2,y2]。
只输出JSON对象。
'''.strip()


def parse_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith('```'):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip().startswith('```'):
            lines = lines[:-1]
        text = '\n'.join(lines).strip()
    start = text.find('{')
    end = text.rfind('}')
    if start < 0 or end < start:
        raise ValueError(f'模型没有返回JSON对象：{text[:200]}')
    return json.loads(text[start:end + 1])


class GatewayVisionModel:
    def __init__(
        self,
        provider_name: str | None = None,
        model: str | None = None,
    ) -> None:
        self.provider_name = provider_name or os.getenv('M1_VLM_PROVIDER', 'doubao')
        self.model = model or os.getenv('M1_VLM_MODEL', '').strip() or None
        self.provider = get_provider(self.provider_name)
        if self.model:
            self.provider.model = self.model
            self.provider.default_model = self.model

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            'provider': self.provider_name,
            'model': self.model or getattr(self.provider, 'model', ''),
        }

    def understand_page(self, image_path: Path, page_no: int, ocr_text: str) -> dict[str, Any]:
        prompt = f'''
页码：{page_no}
OCR文字：{ocr_text or '(空)'}
请输出：summary、scene、visible_text、characters（name、aliases、appearance、
action、emotion、bbox、confidence）、objects、relations、events、confidence。
visible_text只写画面中确实可见的文字，不要改写OCR。
'''.strip()
        request = ChatRequest(
            messages=[Message.system(PAGE_SYSTEM_PROMPT), Message.user(prompt, [str(image_path)])],
            temperature=0.1,
            json_mode=True,
            max_tokens=2200,
        )
        # 单页有限次重试：网络抖动/超时/限流/5xx，或模型偶发返回坏 JSON，都自动重发。
        max_retries = int(os.getenv('M1_VLM_MAX_RETRIES', '4'))
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                response = self.provider.chat(request)
                return parse_json_object(response.content)
            except (TRANSIENT_ERRORS + (ValueError,)) as exc:
                last_exc = exc
                if attempt >= max_retries:
                    break
                # 指数退避 2、4、8…秒，封顶 20 秒，给网络或服务恢复留时间。
                time.sleep(min(2 ** (attempt + 1), 20))
        raise last_exc or RuntimeError('视觉理解失败且无具体错误')

    def close(self) -> None:
        self.provider.close()


class DeepSeekFlashModel:
    def __init__(self, provider_name: str | None = None, model: str | None = None) -> None:
        self.provider_name = provider_name or os.getenv('M1_REASONING_PROVIDER', 'deepseek_flash')
        self.model = model or os.getenv('M1_DEEPSEEK_FLASH_MODEL', 'deepseek-flash')
        self.provider = get_provider(self.provider_name)
        self.provider.model = self.model
        self.provider.default_model = self.model

    def normalize_story(self, pages: list[dict[str, Any]]) -> dict[str, Any]:
        compact = [
            {
                'page_no': p['page_no'],
                'text': p['text']['normalized'],
                'visual': p['visual_content'],
            }
            for p in pages
        ]
        request = ChatRequest(
            messages=[
                Message.system('你负责校验儿童绘本图文对应和叙事顺序，只输出JSON。不得补造原文没有的情节。'),
                Message.user(json.dumps(compact, ensure_ascii=False)),
            ],
            temperature=0,
            json_mode=True,
            max_tokens=3000,
        )
        response = self.provider.chat(request)
        return parse_json_object(response.content)

    def smoke(self) -> dict[str, Any]:
        expected = json.dumps({'status': 'ok', 'model': 'DeepSeek-V4.1 Flash'}, ensure_ascii=False)
        request = ChatRequest(
            messages=[Message.user(f'只输出JSON：{expected}')],
            model=self.model,
            temperature=0,
            json_mode=True,
            max_tokens=80,
        )
        response = self.provider.chat(request)
        return {'requested_model': self.model, 'response': parse_json_object(response.content)}

    def close(self) -> None:
        self.provider.close()

