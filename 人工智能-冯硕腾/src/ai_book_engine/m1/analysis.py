from __future__ import annotations

import difflib
import re
from typing import Any


SPACE_RE = re.compile(r'\s+')


def normalize_text(text: str) -> str:
    return SPACE_RE.sub(' ', text or '').strip()


def assess_text_quality(
    ocr: dict[str, Any],
    visible_text: str | None = None,
    low_average: float = 0.72,
    minimum_score: float = 0.45,
) -> dict[str, Any]:
    blocks = ocr.get('lines', [])
    scores = [float(row.get('score', 0)) for row in blocks]
    raw = str(ocr.get('raw_ocr_text') or ocr.get('text', ''))
    normalized = normalize_text(str(ocr.get('text', '')))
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
        'character_count': len(SPACE_RE.sub('', normalized)),
        'blocks': blocks,
        'quality_flags': flags,
        'review_status': 'needs_human_review' if flags else 'auto_pass',
        'vlm_text_similarity': round(similarity, 4) if similarity is not None else None,
        'normalization_source': ocr.get('normalization_source', 'rapidocr'),
    }


def _name_key(value: str) -> str:
    return normalize_text(value).lower()


class CharacterRegistry:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.by_key: dict[str, dict[str, Any]] = {}

    def _find(self, name: str, aliases: list[str], appearance: str) -> dict[str, Any] | None:
        candidates = [name, *aliases]
        for candidate in candidates:
            key = _name_key(candidate)
            if key and key in self.by_key:
                return self.by_key[key]
        if appearance:
            signature = set(normalize_text(appearance))
            best = None
            best_score = 0.0
            for record in self.records:
                other = set(normalize_text(record.get('appearance', '')))
                score = len(signature & other) / max(1, len(signature | other))
                if score > best_score:
                    best = record
                    best_score = score
            if best is not None and best_score >= 0.72:
                return best
        for candidate in candidates:
            key = _name_key(candidate)
            for existing_key, record in self.by_key.items():
                if len(key) >= 2 and (key in existing_key or existing_key in key):
                    return record
        return None

    def bind(
        self,
        observation: dict[str, Any],
        page_no: int,
        visual_index: int,
    ) -> dict[str, Any]:
        name = str(observation.get('name') or observation.get('local_name') or '').strip()
        aliases = [str(v).strip() for v in observation.get('aliases', []) if str(v).strip()]
        appearance = str(observation.get('appearance') or '')
        record = self._find(name, aliases, appearance)
        if record is None:
            character_id = f'char_{len(self.records) + 1:03d}'
            record = {
                'character_id': character_id,
                'canonical_name': name or f'未命名角色{len(self.records) + 1}',
                'aliases': list(dict.fromkeys(aliases)),
                'appearance': appearance,
                'pages': [],
            }
            self.records.append(record)
            for value in [record['canonical_name'], *aliases]:
                key = _name_key(value)
                if key:
                    self.by_key[key] = record
        else:
            for alias in aliases:
                key = _name_key(alias)
                if key:
                    self.by_key[key] = record
                if alias not in record['aliases']:
                    record['aliases'].append(alias)
            if appearance and not record.get('appearance'):
                record['appearance'] = appearance
        if page_no not in record['pages']:
            record['pages'].append(page_no)
        return {
            'character_id': record['character_id'],
            'name': record['canonical_name'],
            'aliases': record['aliases'],
            'visual_instance_id': f'P{page_no:03d}_C{visual_index:02d}',
            'appearance': appearance,
            'action': str(observation.get('action') or ''),
            'emotion': str(observation.get('emotion') or ''),
            'bbox': observation.get('bbox'),
            'confidence': float(observation.get('confidence') or 0.0),
        }

