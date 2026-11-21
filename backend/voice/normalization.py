from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class NormalizationResult:
    original: str
    normalized: str
    corrections: list[dict[str, str]] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.original != self.normalized

    def to_dict(self) -> dict[str, Any]:
        return {
            'original': self.original,
            'normalized': self.normalized,
            'changed': self.changed,
            'corrections': self.corrections,
        }


# Domain aliases only. Do not put full answers here.
ALIASES: tuple[tuple[str, str], ...] = (
    ('\u4e0e\u537f', '\u96e8\u505c'),
    ('\u7389\u5a77', '\u96e8\u505c'),
    ('\u7389\u4ead', '\u96e8\u505c'),
    ('\u96e8\u4ead', '\u96e8\u505c'),
    ('\u72ec\u5750', '\u6735\u6735'),
    ('\u677e\u624b', '\u677e\u9f20'),
    ('\u677e\u6811', '\u677e\u9f20'),
    ('\u63a9\u9762', '\u9875\u9762'),
    ('\u591c\u9762', '\u9875\u9762'),
    ('\u79ef\u7c73', '\u79ef\u6728'),
    ('\u79ef\u6bcd', '\u79ef\u6728'),
    ('\u7cfb\u6728', '\u79ef\u6728'),
)


def normalize_voice_query(query: str, book_title: str = '') -> NormalizationResult:
    original = (query or '').strip()
    text = original
    corrections: list[dict[str, str]] = []

    for source, target in ALIASES:
        if source in text:
            text = text.replace(source, target)
            corrections.append({'from': source, 'to': target, 'kind': 'domain_alias'})

    # Constrained grammar correction; it does not supply an answer.
    if '\u79ef\u6728' in book_title:
        corrected = re.sub(
            r'\u4ed6\u4eec\u5728(?:\u7b54|\u5927|\u5e72)\u4ec0\u4e48',
            '\u4ed6\u4eec\u5728\u642d\u4ec0\u4e48',
            text,
        )
        if corrected != text:
            corrections.append({
                'from': text,
                'to': corrected,
                'kind': 'book_context_grammar',
            })
            text = corrected

    return NormalizationResult(original=original, normalized=text, corrections=corrections)
