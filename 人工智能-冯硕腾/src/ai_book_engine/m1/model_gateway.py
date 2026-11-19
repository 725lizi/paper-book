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


# 提示词②：带名册“对号入座”。名册 JSON 在运行时注入；无名册时走旧的 PAGE_SYSTEM_PROMPT。
ROSTER_SYSTEM_PROMPT = '''
你是儿童绘本书页视觉理解器。我会给你：当前页图片、该页 OCR 文字，以及这本书的“角色名册”。
请严格只依据图片和 OCR 回答，不续写故事、不编造。

角色识别规则：
1. 画面中的角色，characters 里的 character_id 必须从名册中选择，并照抄名册的 canonical_name；
   只有确认出现了名册里没有的新角色时，才允许 character_id 填 “NEW”、is_new 填 true，并给出完整特征。
2. 海报、屏幕、印刷图案、图画里的人物，以及玩具、玩偶、车辆、道具，一律放进 objects 或
   poster_elements，不得放进 characters。
3. 同一角色不同造型仍用同一个 character_id。
4. 外观 appearance 用结构化短句描述：物种、性别/年龄段、主色、标志性配饰、发型，不要写长段落。
5. objects 必须列出本页关键物体（如积木城堡、生日卡片、爆米花、零食），没有关键物体才填空数组，
   不要默认留空。
6. bbox 用原图像素坐标 [x1,y1,x2,y2]；无法确认的字段填 null 或空数组。

本书角色名册（JSON）：
{roster_json}

只输出 JSON 对象，字段：page_no、summary、scene、visible_text、characters（character_id、name、
is_new、appearance、action、emotion、bbox、confidence）、objects、poster_elements、relations、
events、confidence。
'''.strip()


def build_roster_system_prompt(roster: dict[str, Any]) -> str:
    """把名册压缩成紧凑 JSON 后注入系统提示词。ensure_ascii=False 保留中文，便于模型理解。"""
    roster_json = json.dumps(roster, ensure_ascii=False, separators=(',', ':'))
    return ROSTER_SYSTEM_PROMPT.replace('{roster_json}', roster_json)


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
        roster: dict[str, Any] | None = None,
    ) -> None:
        self.provider_name = provider_name or os.getenv('M1_VLM_PROVIDER', 'doubao')
        self.model = model or os.getenv('M1_VLM_MODEL', '').strip() or None
        # 名册：给了就走“对号入座”提示词；不给则保持旧行为，保证向后兼容、可回退。
        self.roster = roster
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
        # 有名册走“对号入座”，无名册走旧提示词，两条路径都保留。
        system_prompt = (
            build_roster_system_prompt(self.roster) if self.roster else PAGE_SYSTEM_PROMPT
        )
        request = ChatRequest(
            messages=[Message.system(system_prompt), Message.user(prompt, [str(image_path)])],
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

