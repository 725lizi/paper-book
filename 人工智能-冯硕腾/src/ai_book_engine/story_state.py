from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .providers import OpenAICompatibleClient


PAGE_SYSTEM_PROMPT = """
你是儿童绘本多模态理解器。只输出JSON，不输出Markdown。
必须识别：页面中的文字、人物、别名、动作、表情、关系、关键物体、场景、
事件摘要，以及该页事件与前后页的可能关系。无法确认的字段写null或[]，
不得编造。人物同一性优先使用跨页可追踪的外貌、服装和角色称谓。
""".strip()


STORY_SYSTEM_PROMPT = """
你是儿童绘本故事导演。目标是把结构化页面理解整理成适合4-8岁儿童的
连续故事，并生成视频分镜。不能改变原故事事实；对含糊处使用保守表达。
输出JSON，包含story_title、story_text、characters、events、shots。
每个shot必须写明page_no、summary、start_state、end_state、visual_prompt、
negative_prompt、narration和duration_seconds。
""".strip()


def _stable_id(prefix: str, value: str) -> str:
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def _page_fallback(
    page: dict[str, Any],
    ocr: dict[str, Any],
    vlm_client: OpenAICompatibleClient | None,
) -> tuple[dict[str, Any], str]:
    if vlm_client is not None:
        prompt = (
            f"页码：{page['page_no']}\n"
            f"OCR文字：{ocr.get('text', '')}\n"
            "请按规定字段输出单页理解JSON。"
        )
        try:
            result = vlm_client.chat_json(
                PAGE_SYSTEM_PROMPT,
                prompt,
                image_path=Path(page["image_path"]),
            )
            return result, "vlm"
        except Exception as exc:
            fallback_error = f"VLM失败，已降级：{type(exc).__name__}: {exc}"
    else:
        fallback_error = "未配置VLM，使用演示真值/OCR保守解析"

    result = {
        "summary": page["summary"],
        "scene": page["scene"],
        "characters": page["characters"],
        "action": page["action"],
        "emotion": page["emotion"],
        "objects": page["objects"],
        "relations": [],
        "confidence": 0.92,
        "fallback_reason": fallback_error,
    }
    return result, "fallback"


def build_story_state(
    manifest: dict[str, Any],
    ocr_pages: dict[int, dict[str, Any]],
    vlm_client: OpenAICompatibleClient | None = None,
) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    characters: dict[str, dict[str, Any]] = {}
    events: list[dict[str, Any]] = []
    shots: list[dict[str, Any]] = []

    for index, page in enumerate(manifest["pages"]):
        page_no = int(page["page_no"])
        understanding, mode = _page_fallback(
            page,
            ocr_pages[page_no],
            vlm_client,
        )
        pages.append(
            {
                "page_no": page_no,
                "image_path": page["image_path"],
                "ocr": ocr_pages[page_no],
                "understanding": understanding,
                "understanding_mode": mode,
            }
        )
        for name in understanding.get("characters", []):
            character_id = _stable_id("char", str(name))
            characters[character_id] = {
                "character_id": character_id,
                "canonical_name": name,
                "aliases": [],
                "appearance_hint": f"保持绘本中的{name}外观与服装一致",
            }

        event_id = f"event_{page_no:02d}"
        events.append(
            {
                "event_id": event_id,
                "page_no": page_no,
                "summary": understanding.get("summary"),
                "characters": understanding.get("characters", []),
                "objects": understanding.get("objects", []),
                "scene": understanding.get("scene"),
                "action": understanding.get("action"),
                "emotion": understanding.get("emotion"),
                "causes": [f"event_{page_no - 1:02d}"] if page_no > 1 else [],
            }
        )
        start = float(index * 6)
        shots.append(
            {
                "shot_id": f"shot_{page_no:02d}",
                "page_no": page_no,
                "start": start,
                "end": start + 6,
                "summary": understanding.get("summary"),
                "start_state": understanding.get("scene"),
                "end_state": (
                    manifest["pages"][index + 1]["scene"]
                    if index + 1 < len(manifest["pages"])
                    else understanding.get("scene")
                ),
                "visual_prompt": (
                    f"{manifest['book']['style']}。{understanding.get('scene')}，"
                    f"{understanding.get('action')}，角色外观保持一致，儿童友好。"
                ),
                "negative_prompt": "恐怖，暴力，成人化，角色换脸，文字变形，肢体畸变",
                "narration": page["text"],
                "duration_seconds": 6,
            }
        )

    return {
        "schema_version": "0.1",
        "book": manifest["book"],
        "characters": list(characters.values()),
        "pages": pages,
        "events": events,
        "shots": shots,
        "assets": [],
        "quality": {
            "ocr_pages": len(ocr_pages),
            "vlm_pages": sum(p["understanding_mode"] == "vlm" for p in pages),
            "fallback_pages": sum(
                p["understanding_mode"] == "fallback" for p in pages
            ),
        },
    }

