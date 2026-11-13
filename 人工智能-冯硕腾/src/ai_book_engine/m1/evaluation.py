from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests


class EvaluationNotConfigured(RuntimeError):
    pass


@dataclass
class EvaluationCase:
    case_id: str
    book_id: str
    question: str
    answer: str = ''
    evidence_pages: list[int] = field(default_factory=list)
    video_start: float | None = None
    video_end: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        return {
            'case_id': self.case_id,
            'book_id': self.book_id,
            'question': self.question,
            'answer': self.answer,
            'evidence_pages': self.evidence_pages,
            'video_clip': {
                'start': self.video_start,
                'end': self.video_end,
            },
            'metadata': self.metadata,
        }


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open('r', encoding='utf-8') as handle:
        for line_no, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                rows.append(json.loads(text))
            except json.JSONDecodeError as exc:
                raise ValueError(f'{path}:{line_no} JSON格式错误') from exc
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='\n') as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + '\n')


def submit_cases(cases: list[EvaluationCase], endpoint: str | None = None) -> dict[str, Any]:
    endpoint = endpoint or os.getenv('M1_EVALUATION_ENDPOINT', '').strip()
    if not endpoint:
        raise EvaluationNotConfigured('官方评测接口尚未确认或尚未配置M1_EVALUATION_ENDPOINT')
    headers = {'Content-Type': 'application/json'}
    token = os.getenv('M1_EVALUATION_TOKEN', '').strip()
    if token:
        headers['Authorization'] = f'Bearer {token}'
    response = requests.post(
        endpoint,
        headers=headers,
        json={'schema_version': 'm1-eval-request-pending', 'cases': [c.to_payload() for c in cases]},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()

