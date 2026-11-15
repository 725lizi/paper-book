"""埋点统计报表：分环节 p50/p90/p95/p99、错误率、官方 2 秒口径判定。

官方口径（2026-11-12 官方 FAQ）：
    - 网页版、单机部署；
    - 计时「话音结束 → TTS 首音」，目标 2000ms；
    - 允许 warmup（预热）后再统计，按「达标比例」判定，p95 只作参考。

本模块用两个锚点算这个指标：
    speech_end.start_ms             话音结束的偏移
    playback.attrs.first_audio_at_ms 真正出声的偏移
差值就是 e2e_voice。取不到锚点、差值为负的 run 会被跳过并计数，
绝不拿"所有 span 之和"冒充官方口径。

两条 run 级过滤（见 schema.is_warmup / is_demo）：
    attrs.warmup=true  预热 run，不计入统计；
    attrs.demo=true    故障演示/自检 run，不计入统计。
旧数据没有这两个标记，全部按有效样本处理。

旧报表里的 e2e（所有环节串行求和）保留为 e2e_full，只作内部参考：
跨端 span 可能被重复计入，且包含话音前的采集时间，不能对外声称达标。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

from .. import envfmt
from .schema import STAGES, first_audio_at_ms, is_demo, is_marker, is_synthetic, is_warmup


def percentile(sorted_vals: list[float], q: float) -> float:
    """最近秩法（nearest-rank）；与常见监控口径一致，不插值。"""
    if not sorted_vals:
        return 0.0
    if q <= 0:
        return sorted_vals[0]
    idx = max(0, math.ceil(q * len(sorted_vals)) - 1)
    return sorted_vals[min(idx, len(sorted_vals) - 1)]


def stats(values: list[float]) -> dict:
    vals = sorted(values)
    n = len(vals)
    if not n:
        return {"count": 0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0, "min": 0.0}
    return {
        "count": n,
        "mean": round(sum(vals) / n, 2),
        "min": round(vals[0], 2),
        "p50": round(percentile(vals, 0.50), 2),
        "p90": round(percentile(vals, 0.90), 2),
        "p95": round(percentile(vals, 0.95), 2),
        "p99": round(percentile(vals, 0.99), 2),
        "max": round(vals[-1], 2),
    }


def group_by_run(spans: list[dict]) -> dict[str, list[dict]]:
    runs: dict[str, list[dict]] = {}
    for s in spans:
        runs.setdefault(str(s.get("run_id")), []).append(s)
    return runs


def classify_runs(spans: list[dict]) -> dict[str, list[str]]:
    """按 run 归类为 measured / warmup / demo。

    只要同一个 run 里有一条 span 带标记，整条 run 就按该标记处理：
    demo 优先于 warmup（演示数据本来就不会被当成预热）。返回每类的 run_id 列表，
    这样报表既能过滤，也能显示"剔除了多少次"，而不是悄悄扔掉数据。
    """
    kinds: dict[str, list[str]] = {"measured": [], "warmup": [], "demo": []}
    for run_id, run_spans in group_by_run(spans).items():
        if any(is_demo(s) for s in run_spans):
            kinds["demo"].append(run_id)
        elif any(is_warmup(s) for s in run_spans):
            kinds["warmup"].append(run_id)
        else:
            kinds["measured"].append(run_id)
    return kinds


def filter_measured(spans: list[dict], *, include_warmup: bool = False) -> tuple[list[dict], dict[str, list[str]]]:
    """只保留参与统计的 span：默认剔除 warmup 和 demo；demo 永远剔除。"""
    kinds = classify_runs(spans)
    keep = set(kinds["measured"])
    if include_warmup:
        keep |= set(kinds["warmup"])
    kept = [s for s in spans if str(s.get("run_id")) in keep]
    return kept, kinds



def e2e_durations(spans: list[dict]) -> list[float]:
    """全过程合计 = 同一次 run 内所有环节耗时之和（当前链路为串行）。

    仅作内部参考：跨端记录同一环节时会被重复计入，且包含话音结束前的采集时间。
    对外只用 voice_summary() 的 e2e_voice。
    """
    out = []
    for _, run_spans in group_by_run(spans).items():
        out.append(sum(float(s.get("dur_ms", 0.0)) for s in run_spans if s.get("status") != "degraded"))
    return out


def _backend_of(spans: list[dict]) -> str:
    """取出这条 run 的数据来源标记：synthetic / mock / real / unknown。

    优先看锚点 span 的 attrs.backend；没有就退回任意 span，便于旧数据兼容。
    """
    for s in spans:
        attrs = s.get("attrs") or {}
        if attrs.get("backend"):
            return str(attrs["backend"])
    if any(is_synthetic([s]) for s in spans):
        return "synthetic"
    return "unknown"


def voice_runs(spans: list[dict]) -> tuple[list[dict], int, int]:
    """算出每个 run 的「话音结束 → TTS 首音」。

    返回 (rows, missing, invalid)：
        rows    [{run_id, ms, backend, estimated}]
        missing 缺 speech_end 或 first_audio 锚点的 run 数
        invalid 首音早于话音结束（时钟异常）的 run 数

    调用方应先经过 filter_measured()：预热/演示 run 在统计入口就被剔除，
    这里只对"参与统计的 span"负责，避免把预热 run 算成锚点缺失。
    普通探针 run 没有锚点，属于正常情况，不应该被当成缺数据报警。
    """
    rows: list[dict] = []
    missing = invalid = 0
    for run_id, run_spans in group_by_run(spans).items():
        eos = [s for s in run_spans if s.get("name") == "speech_end"]
        playback = [s for s in run_spans if s.get("name") == "playback"]
        anchors = [a for a in (first_audio_at_ms(s) for s in playback) if a is not None]
        if not eos and not anchors:
            continue  # 普通探针 run，不参与语音口径
        if not eos or not anchors:
            missing += 1
            continue
        eos_ms = min(float(s.get("start_ms", 0.0)) for s in eos)
        first_ms = min(anchors)
        delta = first_ms - eos_ms
        if delta < 0:
            invalid += 1  # performance.now 同一时钟下不应出现，出现即数据异常
            continue
        est = any(bool((s.get("attrs") or {}).get("estimated")) for s in playback)
        rows.append(
            {
                "run_id": run_id,
                "ms": round(delta, 2),
                # 口径来源：优先看锚点 span 自己标的后端
                "backend": _backend_of([s for s in run_spans if s.get("name") in ("speech_end", "playback")] or run_spans),
                "estimated": est,
            }
        )
    rows.sort(key=lambda r: r["ms"])
    return rows, missing, invalid


def voice_summary(spans: list[dict], budget: dict, *, include_warmup: bool = False) -> dict:
    """按数据来源分组汇总 e2e_voice，并按官方「达标比例」口径给出判定。

    warmup / demo run 先按 run 剔除（demo 永远剔除），再算：
        达标次数 = e2e_voice ≤ 目标 的 run 数
        达标比例 = 达标次数 / 有效次数
    p50/p95 仍会输出，但只作参考，不再决定"达标/超门槛"。
    """
    kept, kinds = filter_measured(spans, include_warmup=include_warmup)
    rows, missing, invalid = voice_runs(kept)
    groups: dict[str, list[float]] = {}
    for r in rows:
        groups.setdefault(r["backend"], []).append(r["ms"])
    official = budget.get("official") or {}
    stat = str(official.get("stat") or "p95")
    target = official.get("e2e_voice")
    result = []
    for backend, vals in sorted(groups.items()):
        st = stats(vals)
        value = float(st.get(stat, st["p95"]))
        pass_count = sum(1 for v in vals if target and v <= float(target))
        pass_rate = (pass_count / len(vals)) if vals else 0.0
        verdict, basis = voice_verdict(
            backend,
            pass_rate,
            budget,
            stat=stat,
            n=len(vals),
            reference=value,
        )
        result.append(
            {
                "backend": backend,
                "stat": stat,
                **st,
                "pass_count": pass_count,
                "pass_rate": round(pass_rate, 4),
                "pass_rate_pct": round(pass_rate * 100, 1),
                "verdict": verdict,
                "basis": basis,
            }
        )
    return {
        "groups": result,
        "missing": missing,
        "invalid": invalid,
        "stat": stat,
        "target": target,
        "metric": str(official.get("metric") or "eos_to_first_audio"),
        "warmup_runs": len(kinds["warmup"]),
        "demo_runs": len(kinds["demo"]),
        "measured_runs": len(kinds["measured"]),
    }


def voice_verdict(
    backend: str,
    pass_rate: float,
    budget: dict,
    *,
    stat: str = "p95",
    n: int = 0,
    reference: float = 0.0,
) -> tuple[str, str]:
    """官方判定只给 real 数据；mock/合成数据明确标注"不判定"。

    mock 链路能验证流程与前后端开销，但 ASR/LLM/TTS 都是本地假实现，
    拿它声称"2 秒达标"会误导评委和队友，所以这里强制区分。
    pass_rate 是 0~1 的小数；pass_rate_min 也是 0~1（官方未公布时保持 null，
    报表只报比例，不自造及格线）。
    """
    official = budget.get("official") or {}
    target = official.get("e2e_voice")
    stat_label = stat.upper()
    if backend == "synthetic":
        return "合成数据不判定", "仅验证统计流程"
    if backend == "mock":
        if target:
            return "仅参考（mock 后端）", f"目标 {float(target):.0f}ms；真实服务接入后重测（{stat_label} 仅参考）"
        return "仅参考（mock 后端）", "官方目标未配置"
    if backend == "mixed":
        return "混合后端，仅参考", "ASR/TTS 为真实、回答未走真实模型；不能计入 real 达标比例"
    if not target:
        return "门槛未定", "官方目标未配置"

    rate_txt = f"达标比例 {pass_rate * 100:.1f}%（{int(round(pass_rate * n))}/{n}，目标 {float(target):.0f}ms）"
    ref_txt = f"；参考 {stat_label} {reference:.1f}ms"
    min_rate = official.get("pass_rate_min")
    if min_rate is None:
        return "仅统计", rate_txt + ref_txt + "；官方未公布最低比例"
    min_pct = float(min_rate) * 100
    if pass_rate * 100 + 1e-9 >= min_pct:
        return "达标", rate_txt + ref_txt + f"；队内自定最低 {min_pct:.0f}%"
    return "未达设定比例", rate_txt + ref_txt + f"；队内自定最低 {min_pct:.0f}%"


def budget_verdict(stage: str, value: float, budget: dict, *, stat: str = "p95") -> tuple[str, str]:
    """返回 (判定, 依据说明)。官方门槛优先；官方未给时用内部目标并明确标注。"""
    official = (budget.get("official") or {}).get(stage)
    internal = (budget.get("internal") or {}).get(stage)
    if official:
        if value <= float(official):
            return "达标", f"官方门槛 {float(official):.0f}ms"
        return "超门槛", f"官方门槛 {float(official):.0f}ms"
    if internal:
        ok = value <= float(internal)
        return ("内部目标内" if ok else "内部目标外"), f"内部目标 {float(internal):.0f}ms（非官方）"
    return "门槛未定", "分环节阈值未公布"


def stage_rows(spans: list[dict]) -> list[dict]:
    """分环节统计。锚点（speech_end）不参与 p95，避免 0ms 噪声。"""
    order = list(STAGES)
    buckets: dict[str, list[dict]] = {}
    for s in spans:
        if is_marker(s):
            continue  # speech_end 只有时间点，没有耗时
        buckets.setdefault(str(s.get("name")), []).append(s)

    names = [n for n in order if n in buckets] + sorted(n for n in buckets if n not in order)
    rows = []
    for name in names:
        items = buckets[name]
        durs = [float(i.get("dur_ms", 0.0)) for i in items]
        st = stats(durs)
        tiers = sorted({str(i.get("tier")) for i in items})
        errors = sum(1 for i in items if i.get("status") in ("error", "timeout"))
        returns = sum(1 for i in items if int(i.get("attempt", 1)) > 1)
        rows.append(
            {
                "key": name,
                "name": name,
                "tier": "/".join(tiers),
                "count": st["count"],
                "errors": errors,
                "retries": returns,
                "error_rate": round(errors / st["count"] * 100, 2) if st["count"] else 0.0,
                **{k: st[k] for k in ("mean", "p50", "p90", "p95", "p99", "max")},
            }
        )
    e2e = stats(e2e_durations(spans))
    rows.append({"key": "e2e_full", "name": "e2e_full（全过程合计，内部参考）", "tier": "-", "errors": 0, "retries": 0, "error_rate": 0.0, **{k: e2e[k] for k in ("count", "mean", "p50", "p90", "p95", "p99", "max")}})
    return rows


def load_budget(path: str | None) -> dict:
    if not path or not os.path.exists(path):
        return {"official": {}, "internal": {}, "note": ""}
    return envfmt.read_json(path, {"official": {}, "internal": {}, "note": ""}) or {}


def _stat_value(row: dict, stat: str) -> float:
    return float(row.get(stat, row.get("p95", 0.0)))


def to_markdown(
    spans: list[dict],
    budget: dict,
    *,
    source: str = "",
    bad_lines: int = 0,
    include_warmup: bool = False,
) -> str:
    kept, kinds = filter_measured(spans, include_warmup=include_warmup)
    rows = stage_rows(kept)
    runs = group_by_run(kept)
    synthetic = is_synthetic(kept)
    ts = sorted({str(s.get("ts_wall")) for s in kept if s.get("ts_wall")})
    voice = voice_summary(spans, budget, include_warmup=include_warmup)
    warmup_configured = (budget.get("warmup") or {}).get("runs")

    lines = []
    lines.append("## 延迟统计结果" if source else "# 延迟统计结果")
    lines.append("")
    lines.append(f"- 数据来源：`{source or '（未指定）'}`")
    lines.append(f"- 采集时间：{ts[0] if ts else '-'} → {ts[-1] if ts else '-'}")
    lines.append(f"- 样本：{len(spans)} 条 span / {len(group_by_run(spans))} 次 run；坏行 {bad_lines} 条")
    filter_bits = []
    if voice["warmup_runs"]:
        filter_bits.append(
            f"预热 {voice['warmup_runs']} 次"
            + (f"（配置 warmup.runs={warmup_configured}）" if warmup_configured is not None else "")
            + ("，按 --include-warmup 已计入" if include_warmup else "，已剔除")
        )
    if voice["demo_runs"]:
        filter_bits.append(f"演示/自检 {voice['demo_runs']} 次，已剔除")
    if filter_bits:
        lines.append("- 统计过滤：" + "；".join(filter_bits))
    lines.append(f"- 有效样本：{len(kept)} 条 span / {len(runs)} 次 run")
    if synthetic:
        lines.append("- **注意：本表含合成（synthetic）数据，仅用于验证埋点与报表流程，不得作为参赛实测成绩。**")
    lines.append("")

    # ---- 官方口径区（先看结论，再看分环节） ----
    target = voice["target"]
    head = "## 官方口径：话音结束 → TTS 首音"
    if target:
        head += f"（目标 {float(target):.0f}ms；按达标比例统计，{voice['stat'].upper()} 仅参考）"
    lines.append(head)
    lines.append("")
    if voice["groups"]:
        lines.append("| 数据来源 | 有效次数 | 达标次数 | 达标比例 | p50 | p95 | 最大 | 判定 | 依据 |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for g in voice["groups"]:
            lines.append(
                f"| {g['backend']} | {g['count']} | {g['pass_count']} | {g['pass_rate_pct']}% "
                f"| {g['p50']} | {g['p95']} | {g['max']} | {g['verdict']} | {g['basis']} |"
            )
    else:
        lines.append("暂无可用的锚点数据：需要同一次 run 里同时有 `speech_end` 和 `playback.attrs.first_audio_at_ms`。")
        if voice["warmup_runs"] and not include_warmup:
            lines.append("")
            lines.append("> 只有预热数据，有效样本为 0：预热完成后至少再跑一次正式测量，才会产生达标比例。")
    lines.append("")
    if voice["missing"] or voice["invalid"]:
        lines.append(
            f"> 锚点缺失 {voice['missing']} 次、时间倒挂 {voice['invalid']} 次，均已跳过，未计入上表。"
        )
        lines.append("")

    # ---- 分环节区 ----
    lines.append("## 分环节统计（定位瓶颈用）")
    lines.append("")
    lines.append("> 本节同样只统计有效样本（预热/演示 run 已剔除）。")
    lines.append("")
    lines.append("| 环节 | 端 | 次数 | 错误 | 重试 | 错误率 | 均值 | p50 | p90 | p95 | p99 | 最大 | 门槛判定 | 依据 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r["key"] == "e2e_full":
            verdict, basis = "—", "内部参考，不参与官方判定"
        else:
            verdict, basis = budget_verdict(r["key"], r["p95"], budget)
        lines.append(
            f"| {r['name']} | {r['tier']} | {r['count']} | {r['errors']} | {r['retries']} | {r['error_rate']}% "
            f"| {r['mean']} | {r['p50']} | {r['p90']} | {r['p95']} | {r['p99']} | {r['max']} | {verdict} | {basis} |"
        )
    lines.append("")
    note = (budget.get("note") or "").strip()
    if note:
        lines.append(f"> 门槛说明：{note}")
        lines.append("")
    warmup_note = (budget.get("warmup") or {}).get("note")
    if warmup_note:
        lines.append(f"> 预热规则：{warmup_note}")
        lines.append("")
    lines.append("> 分位数用最近秩法（nearest-rank），不插值；`p95` 表示 95% 的请求不慢于该值，仅作参考。")
    lines.append("> 分环节之间可能有重叠（例如 `playback` 含 TTS 网络与解码），只用于定位瓶颈，**不要相加**；端到端以 `e2e_voice` 为准。")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="延迟报表")
    ap.add_argument("path", nargs="?", default="logs/latency.jsonl")
    ap.add_argument("--budget", default="configs/latency_budget.json")
    ap.add_argument("--out", default=None)
    ap.add_argument(
        "--backend",
        default=None,
        help="只看某一类数据：mock / real / synthetic（用于把实测证据与合成数据分开出表）",
    )
    ap.add_argument(
        "--include-warmup",
        action="store_true",
        help="把预热 run 也算进来（排障用；默认剔除，演示/自检 run 永远剔除）",
    )
    args = ap.parse_args(argv)

    path = args.path
    if not os.path.isabs(path):
        path = envfmt.path(path)
    budget_path = args.budget
    if not os.path.isabs(budget_path):
        budget_path = envfmt.path(budget_path)

    spans, bad = envfmt.read_jsonl(path)
    if args.backend:
        # 同一份 JSONL 里可能同时有 synthetic、mock、real；出"实测证据"时
        # 只保留指定来源，避免把合成数据混进对外报告。
        spans = [s for s in spans if str((s.get("attrs") or {}).get("backend")) == args.backend]
        if not spans:
            print(f"[latency-report] 没有 backend={args.backend} 的数据：{path}", file=sys.stderr)
            return 1
    if not spans:
        print(f"[latency-report] 没有数据：{path}（先运行 `python -m cmy.cli simulate`）", file=sys.stderr)
        return 1

    md = to_markdown(
        spans,
        load_budget(budget_path),
        source=envfmt.rel(path),
        bad_lines=bad,
        include_warmup=args.include_warmup,
    )
    print(md)
    if args.out:
        out = args.out if os.path.isabs(args.out) else envfmt.path(args.out)
        envfmt.ensure_dir(os.path.dirname(out))
        with open(out, "w", encoding="utf-8") as f:
            f.write(md + "\n")
        print(f"\n[latency-report] 已写入 {envfmt.rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
