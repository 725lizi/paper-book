from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


def compact(text: str) -> str:
    return ''.join(ch for ch in text.casefold() if ch.isalnum())


ENGLISH_STOPWORDS = {'the', 'a', 'an', 'is', 'are', 'was', 'were', 'who', 'what', 'why', 'where', 'when', 'how', 'does', 'do', 'did', 'to', 'of', 'in', 'on', 'at', 'during', 'after', 'before', 'and', 'or', 'it', 'he', 'she', 'they'}


def tokens(text: str) -> set[str]:
    value = text.casefold()
    words = {token for token in re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]+', value)}
    result = {word for word in words if word not in ENGLISH_STOPWORDS}
    for word in words:
        if re.fullmatch(r'[\u4e00-\u9fff]+', word):
            result.update(word[i:i + 2] for i in range(max(0, len(word) - 1)))
    return result


@dataclass(frozen=True)
class KnowledgeAnswer:
    fact_id: str
    pages: list[int]
    characters: list[str]
    answer: str
    confidence: float
    matched_alias: str


class StoryKnowledgeBase:
    def __init__(self, path: Path | None = None) -> None:
        self.books: dict[str, list[dict[str, Any]]] = {}
        if path and path.exists():
            payload = json.loads(path.read_text(encoding='utf-8'))
            self.books = payload.get('books', {})

    def answer(self, book_id: str, query: str) -> KnowledgeAnswer | None:
        facts = self.books.get(book_id, [])
        if not facts:
            return None
        query_norm = compact(query)
        query_tokens = tokens(query)
        if not query_norm:
            return None
        best: dict[str, Any] | None = None
        best_score = 0.0
        for fact in facts:
            for alias in fact.get('aliases', []):
                alias_norm = compact(alias)
                if not alias_norm:
                    continue
                score = 0.0
                if query_norm == alias_norm:
                    score = 1000.0 + len(alias_norm)
                elif len(alias_norm) >= 3 and alias_norm in query_norm:
                    score = 300.0 + len(alias_norm)
                elif len(query_norm) >= 4 and query_norm in alias_norm:
                    score = 220.0 + len(query_norm)
                else:
                    alias_tokens = tokens(alias)
                    overlap = len(query_tokens & alias_tokens)
                    if overlap:
                        score = 40.0 * overlap / max(1, len(alias_tokens))
                if score > best_score:
                    best_score = score
                    best = {'fact': fact, 'alias': alias}
        if best is None or best_score < 10.0:
            return None
        fact = best['fact']
        return KnowledgeAnswer(
            fact_id=str(fact['fact_id']),
            pages=[int(page) for page in fact.get('pages', [])],
            characters=[str(name) for name in fact.get('characters', [])],
            answer=str(fact.get('answer', '')),
            confidence=round(min(0.98, 0.65 + best_score / 1500.0), 4),
            matched_alias=str(best['alias']),
        )
