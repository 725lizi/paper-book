"""合成链路埋点数据：在没有真实模型的情况下先把报表/基线流程跑通。

输出的每条 span 都带 attrs.synthetic = true，报表会显著标注，
避免和真实实测数据混淆（参赛材料里只允许用真实实测数字）。
"""

from __future__ import annotations

import argparse
import math
import os
import random
import sys

from .. import envfmt
from .recorder import Recorder
from .schema import make_span, new_run_id

# 环节 → (端, 中位数ms, 对数正态 sigma)
PROFILE: dict[str, tuple[str, float, float]] = {
    "capture": ("browser", 160.0, 0.35),
    "asr": ("server", 420.0, 0.45),
    "normalize": ("server", 15.0, 0.55),
    "retrieve": ("server", 95.0, 0.40),
    "llm": ("server", 950.0, 0.50),
    "tts_first_byte": ("server", 420.0, 0.35),
    "tts_done": ("server", 680.0, 0.30),
    "playback": ("browser", 45.0, 0.50),
    "render": ("browser", 22.0, 0.40),
}


def _sample(rng: random.Random, median: float, sigma: float) -> float:
    return max(1.0, rng.lognormvariate(math.log(median), sigma))


def generate(runs: int = 200, seed: int = 42, warmup: int = 0) -> list[dict]:
    """生成合成 run；前 warmup 条带 attrs.warmup=true，报表会按预热剔除。"""
    rng = random.Random(seed)
    spans: list[dict] = []
    warmup = max(0, min(int(warmup), int(runs)))
    for i in range(runs):
        run_id = new_run_id()
        is_warmup_run = i < warmup
        offset = 0.0
        fail_stage = None
        if rng.random() < 0.03:  # 3% 的 run 某一环失败并重试一次
            fail_stage = rng.choice(list(PROFILE))
        for name, (tier, median, sigma) in PROFILE.items():
            dur = _sample(rng, median, sigma)
            if rng.random() < 0.02:  # 2% 长尾
                dur *= rng.uniform(2.0, 4.5)
            attrs = {"synthetic": True, "backend": "synthetic"}
            if is_warmup_run:
                attrs["warmup"] = True
            if name in ("llm", "asr", "tts_first_byte"):
                attrs["provider"] = "mock"
                attrs["model"] = "mock-v0"
            if name == fail_stage:
                spans.append(make_span(name, run_id, tier=tier, start_ms=offset, dur_ms=min(dur, 5000), status="timeout", attrs={**attrs, "reason": "simulated_timeout"}))
                offset += min(dur, 5000)
                retry = max(1.0, dur * rng.uniform(0.7, 1.3))
                spans.append(make_span(name, run_id, tier=tier, start_ms=offset, dur_ms=retry, status="ok", attempt=2, attrs={**attrs, "retried": True}))
                offset += retry
                continue
            # 合成数据也要有锚点，否则 e2e_voice 的统计流程无法演练：
            # 采集结束 = 话音结束，播放结束 = 首音（合成场景假设无输出缓冲）。
            if name == "playback":
                attrs["first_audio_at_ms"] = round(offset + dur, 3)
            spans.append(make_span(name, run_id, tier=tier, start_ms=offset, dur_ms=dur, attrs=attrs))
            offset += dur
            if name == "capture":
                # speech_end 是零耗时锚点，放在采集之后、识别之前
                spans.append(
                    make_span(
                        "speech_end",
                        run_id,
                        tier="browser",
                        start_ms=offset,
                        dur_ms=0.0,
                        attrs={"marker": True, "backend": "synthetic", "source": "synthetic_vad", **({"warmup": True} if is_warmup_run else {})},
                    )
                )
    return spans


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成合成埋点数据")
    ap.add_argument("--runs", type=int, default=200)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--warmup", type=int, default=0, help="前 N 条 run 标为预热（不计入统计）")
    ap.add_argument("--out", default=None)
    ap.add_argument("--append", action="store_true")
    args = ap.parse_args(argv)

    out = args.out or envfmt.path("logs", "latency.jsonl")
    if not os.path.isabs(out):
        out = envfmt.path(out)
    rec = Recorder(out)
    if not args.append:
        rec.reset()

    spans = generate(args.runs, args.seed, warmup=args.warmup)
    for s in spans:
        rec.add(s)

    from .report import e2e_durations, filter_measured, load_budget, stats, voice_summary

    kept, _kinds = filter_measured(spans)
    e2e = stats(e2e_durations(kept))
    budget = load_budget(envfmt.path("configs", "latency_budget.json"))
    voice = voice_summary(spans, budget)
    print(f"[simulate] 已写入 {len(spans)} 条合成 span（{args.runs} 次 run，其中预热 {voice['warmup_runs']} 次）→ {envfmt.rel(out)}")
    print(f"[simulate] 合成全过程合计：p50={e2e['p50']}ms  p95={e2e['p95']}ms  max={e2e['max']}ms")
    if voice["groups"]:
        g = voice["groups"][0]
        print(
            f"[simulate] 合成话音结束→首音：有效 {g['count']} 次，达标比例 {g['pass_rate_pct']}%，"
            f"p50={g['p50']}ms  p95={g['p95']}ms（仅流程演练，非实测）"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
