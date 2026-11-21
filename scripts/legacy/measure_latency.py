"""交互问答延迟测量（纯标准库，离线，不耗模型）。

大白话：企业要求“孩子说完话到系统开口”不超过 2 秒。完整的 2 秒里包含
识别、检索、生成、TTS 首音几块。现在语音还没接通，先把“文字问答”这一块
的耗时测出来，确认它只占很小的预算；等 TTS 接通后再补上首音时间，就能
得到完整的端到端延迟。

用法：python scripts/measure_latency.py
"""
from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agents import InteractionAgent, PipelineState, new_state  # noqa: E402

# 内置一份小型 book_state，保证脚本离线可复现
BOOK_STATE = {
    "book_id": "latency-sample",
    "title": "延迟测试绘本",
    "pages": [
        {
            "page_no": 1,
            "text": {"raw": "小兔朵朵打着一把雨伞走在森林里，旁边有小松鼠。"},
            "characters": [{"name": "小兔朵朵", "bbox": [10, 20, 100, 200]}],
            "visual_content": {
                "summary": "小兔朵朵撑着雨伞，画面里有雨伞和小松鼠。",
                "emotion": "开心",
                "objects": ["雨伞", "松果"],
            },
            "scene": {"name": "森林"},
        },
        {
            "page_no": 2,
            "text": {"raw": "小松鼠在树下躲雨，松果落在地上。"},
            "characters": [{"name": "小松鼠", "bbox": [30, 40, 120, 180]}],
            "visual_content": {
                "summary": "小松鼠在躲雨，地上有松果。",
                "emotion": "安静",
                "objects": ["松果"],
            },
            "scene": {"name": "大树下"},
        },
    ],
}

QUESTIONS = [
    "雨伞在第几页？",
    "小松鼠在做什么？",
    "松果在哪里？",
    "小兔朵朵开心吗？",
]
WARMUP = 3
RUNS = 30


def percentile(values: list[float], pct: float) -> float:
    if len(values) == 1:
        return values[0]
    ordered = sorted(values)
    index = (len(ordered) - 1) * pct
    low = int(index)
    high = min(low + 1, len(ordered) - 1)
    frac = index - low
    return ordered[low] * (1 - frac) + ordered[high] * frac


def main() -> int:
    state = new_state(ROOT / "latency.pdf", ROOT / "latency_job")
    state.book_state = BOOK_STATE
    agent = InteractionAgent(use_llm=False)  # 润色会引入网络，基线测纯检索
    agent.run(state)

    # warmup：排除首次初始化、模块加载的一次性开销
    for _ in range(WARMUP):
        agent.ask(state, QUESTIONS[0])

    all_ms: list[float] = []
    print(f"每个问题测 {RUNS} 次，单位毫秒（ms）")
    for q in QUESTIONS:
        samples = []
        for _ in range(RUNS):
            start = time.perf_counter()
            agent.ask(state, q)
            samples.append((time.perf_counter() - start) * 1000)
        all_ms.extend(samples)
        print(
            f"  {q:<12} avg={statistics.mean(samples):6.2f}  "
            f"p50={percentile(samples, 0.5):6.2f}  p95={percentile(samples, 0.95):6.2f}  "
            f"max={max(samples):6.2f}"
        )

    print("-" * 60)
    print(f"整体文字问答：avg={statistics.mean(all_ms):.2f}ms  "
          f"p95={percentile(all_ms, 0.95):.2f}ms  max={max(all_ms):.2f}ms")
    print("说明：这是纯检索耗时，远小于 2000ms 预算；TTS 首音等语音链路接通后补测。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
