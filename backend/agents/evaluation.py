"""本地问答评测器：跑一批标注问题，自动算正确率，离线可复现。

大白话：要知道“回答正确率”够不够企业要求的 0.60，不能靠感觉。先准备一批
带标准答案的问题——标注好“该命中哪一页、答案里该出现哪个关键词”，让系统
逐条回答，再自动比对：证据页对不对、关键词有没有。最后统计答对比例，并输出
每条明细，错在哪一目了然，方便针对性改进。

判定口径（写清楚、可复现）：
- page_ok：实际证据页与期望页有交集；
- keyword_ok：答案包含 must_contain（没要求就不卡）；
- correct：page_ok 且 keyword_ok。证据页是问答正确性的核心，所以以页为准。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .retrieval import M1Retriever


@dataclass
class EvaluationCase:
    case_id: str
    question: str
    expected_pages: list[int] = field(default_factory=list)
    must_contain: Optional[str] = None


def judge(case: EvaluationCase, result: dict[str, Any]) -> dict[str, Any]:
    actual_pages = result.get("evidence_pages", [])
    expect_no_evidence = not case.expected_pages
    if expect_no_evidence:
        # 期望无证据：系统正确地“不硬答”（实际也没给证据页）才算对
        page_ok = len(actual_pages) == 0
    else:
        page_ok = bool(set(case.expected_pages) & set(actual_pages))
    keyword_ok = True
    if case.must_contain:
        keyword_ok = case.must_contain in result.get("answer", "")
    return {
        "case_id": case.case_id,
        "question": case.question,
        "answer": result.get("answer", ""),
        "actual_pages": actual_pages,
        "expected_pages": case.expected_pages,
        "expect_no_evidence": expect_no_evidence,
        "page_ok": page_ok,
        "keyword_ok": keyword_ok,
        "correct": page_ok and keyword_ok,
    }


def evaluate(
    book_state: dict[str, Any],
    cases: list[EvaluationCase],
    retriever: Optional[M1Retriever] = None,
    memory: Optional[Any] = None,
) -> dict[str, Any]:
    """memory 可选：多轮记忆对象，按题目顺序贯穿（模拟真实伴读会话）。不传则单轮。"""
    retriever = retriever or M1Retriever(book_state)
    details = []
    for case in cases:
        result = retriever.answer(case.question, memory)
        details.append(judge(case, result))

    total = len(cases)
    correct = sum(1 for d in details if d["correct"])
    return {
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "threshold": 0.60,
        "meets_threshold": (correct / total) >= 0.60 if total else False,
        "details": details,
    }
