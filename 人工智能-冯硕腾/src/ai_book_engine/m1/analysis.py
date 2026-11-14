from __future__ import annotations

import difflib
import re
from typing import Any

from .character_merge import CharacterMergeEngine


SPACE_RE = re.compile(r'\s+')


def normalize_text(text: str) -> str:
    return SPACE_RE.sub('', text or '')


def assess_text_quality(
    ocr: dict[str, Any],
    visible_text: str | None = None,
    low_average: float = 0.72,
    minimum_score: float = 0.45,
) -> dict[str, Any]:
    blocks = ocr.get('lines', [])
    scores = [float(row.get('score', 0)) for row in blocks]
    raw = str(ocr.get('text', ''))
    normalized = normalize_text(raw)
    avg = sum(scores) / len(scores) if scores else 0.0
    min_score = min(scores) if scores else 0.0
    flags = []
    if not normalized:
        flags.append('empty_text')
    if normalized and len(normalized) < 3:
        flags.append('very_short_text')
    if scores and avg < low_average:
        flags.append('low_average_confidence')
    if scores and min_score < minimum_score:
        flags.append('low_single_line_confidence')
    similarity = None
    if visible_text is not None and normalized:
        similarity = difflib.SequenceMatcher(None, normalized, normalize_text(visible_text)).ratio()
        if similarity < 0.65:
            flags.append('ocr_vlm_text_mismatch')
    return {
        'raw': raw,
        'normalized': normalized,
        'confidence_avg': round(avg, 4),
        'confidence_min': round(min_score, 4),
        'character_count': len(normalized),
        'blocks': blocks,
        'quality_flags': flags,
        'review_status': 'needs_human_review' if flags else 'auto_pass',
        'vlm_text_similarity': round(similarity, 4) if similarity is not None else None,
    }


def _name_key(value: str) -> str:
    return normalize_text(value).lower()


class CharacterRegistry:
    """角色归并注册表：委托 character_merge.CharacterMergeEngine 实现。

    保留旧接口 bind(observation, page_no, visual_index) 不变；新增 finalize()：
    全部页绑定完成后做全局聚类、重排稳定 character_id 并回填引用。
    story.characters 应在 finalize() 之后取 self.records（最终角色册）。
    """

    def __init__(self) -> None:
        self._engine = CharacterMergeEngine()
        self.records: list[dict[str, Any]] = []

    def bind(
        self,
        observation: dict[str, Any],
        page_no: int,
        visual_index: int,
    ) -> dict[str, Any]:
        """在线粗绑定（阶段一）：返回契约一致的页面角色条目。"""
        return self._engine.observe(observation, page_no, visual_index)

    def finalize(self) -> dict[str, Any]:
        """全局聚类（阶段二）：重排稳定 id、回填引用、产出角色册与合并日志。"""
        result = self._engine.finalize()
        self.records = result['records']
        return result

