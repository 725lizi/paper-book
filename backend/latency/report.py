"""按官方口径统计延迟：话音结束 → TTS 首音。

规则（和 02_延迟埋点规范 / 09_埋点接入一页纸 一致）：
- e2e_voice_ms = playback.first_audio_at_ms - speech_end.start_ms；
- 只统计 backend=real 的 run；mixed/mock/synthetic 只做参考，不进达标率；
- warmup=true、demo=true、failed=true 的 run 一律剔除；
- 达标 = e2e_voice_ms <= 2000ms，报"达标比例"，不承诺每条都达标；
- p95 只作参考，不当作达标依据。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .recorder import TARGET_MS


def read_runs(paths: Iterable[str | Path]) -> tuple[list[dict[str, Any]], list[str]]:
    """读取若干 JSONL，返回 (runs, 解析失败的行)。坏行跳过，不中断统计。"""
    runs: list[dict[str, Any]] = []
    bad_lines: list[str] = []
    for raw_path in paths:
        path = Path(raw_path)
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                text = line.strip()
                if not text:
                    continue
                try:
                    record = json.loads(text)
                except json.JSONDecodeError:
                    bad_lines.append(f"{path.name}:{line_no}")
                    continue
                if isinstance(record, dict) and record.get("run_id"):
                    runs.append(record)
                else:
                    bad_lines.append(f"{path.name}:{line_no}")
    return runs, bad_lines


def _span(run: dict[str, Any], name: str) -> dict[str, Any] | None:
    for span in run.get("spans") or []:
        if isinstance(span, dict) and span.get("name") == name:
            return span
    return None


def run_e2e_ms(run: dict[str, Any]) -> float | None:
    """取一次 run 的 e2e_voice_ms；缺锚点或缺首音返回 None。"""
    marker = _span(run, "speech_end")
    playback = _span(run, "playback")
    if marker is None or playback is None:
        return None
    first_audio = (playback.get("attrs") or {}).get("first_audio_at_ms")
    if first_audio is None:
        return None
    try:
        return round(float(first_audio) - float(marker.get("start_ms")), 2)
    except (TypeError, ValueError):
        return None


def run_stages_ms(run: dict[str, Any]) -> dict[str, float | None]:
    """把一次 run 拆成两段，用来判断慢在哪：识别/问答 vs TTS 起播。

    - answer_ms：话音结束 → 后端把答案返回（含识别收尾 + 检索）
    - tts_ms：答案返回 → TTS 真的出声（浏览器语音包/策略的锅）
    """
    marker = _span(run, "speech_end")
    answer = _span(run, "answer_ready")
    playback = _span(run, "playback")
    answer_ms = None
    tts_ms = None
    try:
        if marker and answer:
            answer_ms = round(float(answer.get("start_ms")) - float(marker.get("start_ms")), 2)
        first_audio = (playback or {}).get("attrs", {}).get("first_audio_at_ms")
        if answer and first_audio is not None:
            tts_ms = round(float(first_audio) - float(answer.get("start_ms")), 2)
    except (TypeError, ValueError):
        pass
    return {"answer_ms": answer_ms, "tts_ms": tts_ms}


def _percentile(values: list[float], ratio: float) -> float | None:
    """线性插值分位数（与 numpy 默认口径一致）。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * ratio
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def summarize(
    runs: list[dict[str, Any]],
    target_ms: float = TARGET_MS,
    warmup_runs: int = 0,
) -> dict[str, Any]:
    """统计达标比例与分位数。

    warmup_runs > 0 时，额外把整份日志最前面的 N 条当作预热剔除（默认 0，
    因为页面已经显式标了 warmup=true）。
    """
    excluded = {
        "warmup": 0,
        "demo": 0,
        "failed": 0,
        "backend_not_real": 0,
        "no_first_audio": 0,
        "warmup_leading": 0,
    }
    by_backend: dict[str, int] = {}
    by_mode: dict[str, int] = {}
    stage_answer: list[float] = []
    stage_tts: list[float] = []
    valid: list[float] = []

    for index, run in enumerate(runs):
        backend = str(run.get("backend") or "unknown")
        by_backend[backend] = by_backend.get(backend, 0) + 1
        mode = str((run.get("attrs") or {}).get("mode") or "unknown")
        by_mode[mode] = by_mode.get(mode, 0) + 1

        if run.get("failed"):
            excluded["failed"] += 1
            continue
        if run.get("demo"):
            excluded["demo"] += 1
            continue
        if run.get("warmup"):
            excluded["warmup"] += 1
            continue
        if warmup_runs and index < warmup_runs:
            excluded["warmup_leading"] += 1
            continue
        if backend != "real":
            excluded["backend_not_real"] += 1
            continue
        e2e = run_e2e_ms(run)
        if e2e is None:
            excluded["no_first_audio"] += 1
            continue
        valid.append(e2e)
        stages = run_stages_ms(run)
        if stages["answer_ms"] is not None:
            stage_answer.append(stages["answer_ms"])
        if stages["tts_ms"] is not None:
            stage_tts.append(stages["tts_ms"])

    passed = [value for value in valid if value <= target_ms]
    valid_count = len(valid)
    return {
        "target_ms": round(float(target_ms), 2),
        "runs_total": len(runs),
        "valid": valid_count,
        "pass": len(passed),
        "pass_rate": round(len(passed) / valid_count, 4) if valid_count else None,
        "p50_ms": _round(_percentile(valid, 0.50)),
        "p95_ms": _round(_percentile(valid, 0.95)),
        "min_ms": _round(min(valid) if valid else None),
        "max_ms": _round(max(valid) if valid else None),
        "mean_ms": _round(sum(valid) / valid_count if valid_count else None),
        "stage_ms": {
            "answer_p50": _round(_percentile(stage_answer, 0.50)),
            "answer_p95": _round(_percentile(stage_answer, 0.95)),
            "tts_p50": _round(_percentile(stage_tts, 0.50)),
            "tts_p95": _round(_percentile(stage_tts, 0.95)),
        },
        "excluded": excluded,
        "by_backend": by_backend,
        "by_mode": by_mode,
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 2)


def render_markdown(summary: dict[str, Any], sources: Iterable[str | Path] | None = None) -> str:
    """把统计结果渲染成可直接贴进说明书/PPT 的 markdown 表。"""
    target = summary.get("target_ms", TARGET_MS)
    pass_rate = summary.get("pass_rate")
    pass_rate_text = "—" if pass_rate is None else f"{pass_rate * 100:.1f}%"
    excluded = summary.get("excluded", {})
    by_backend = summary.get("by_backend", {})
    by_mode = summary.get("by_mode", {})
    stage = summary.get("stage_ms", {})

    lines = [
        "# 延迟量化表（话音结束 → TTS 首音）",
        "",
        f"- 口径：话音结束 → TTS 首音 ≤ {target:.0f}ms 记为达标，按**达标比例**统计",
        "- 只统计 backend=real 的真实链路；mixed/mock 与预热、演示、失败样本一律剔除",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 日志总跑次 | {summary.get('runs_total', 0)} |",
        f"| 有效次数 | {summary.get('valid', 0)} |",
        f"| 达标次数 | {summary.get('pass', 0)} |",
        f"| 达标比例 | {pass_rate_text} |",
        f"| p50 | {_fmt(summary.get('p50_ms'))} |",
        f"| p95（参考） | {_fmt(summary.get('p95_ms'))} |",
        f"| min / max | {_fmt(summary.get('min_ms'))} / {_fmt(summary.get('max_ms'))} |",
        f"| 均值 | {_fmt(summary.get('mean_ms'))} |",
        f"| 拆解：话音结束 → 有答案（p50/p95） | {_fmt(stage.get('answer_p50'))} / {_fmt(stage.get('answer_p95'))} |",
        f"| 拆解：有答案 → TTS 起播（p50/p95） | {_fmt(stage.get('tts_p50'))} / {_fmt(stage.get('tts_p95'))} |",
        "",
        "剔除明细："
        + "，".join(
            [
                f"预热 {excluded.get('warmup', 0)}",
                f"演示 {excluded.get('demo', 0)}",
                f"失败 {excluded.get('failed', 0)}",
                f"非 real {excluded.get('backend_not_real', 0)}",
                f"缺首音 {excluded.get('no_first_audio', 0)}",
            ]
        ),
    ]
    if by_backend:
        lines.append("")
        lines.append(
            "backend 分布："
            + "，".join(f"{name} {count}" for name, count in sorted(by_backend.items()))
        )
    if by_mode:
        lines.append("")
        lines.append(
            "识别模式分布（voice-stream=流式，voice-whole=整段兜底）："
            + "，".join(f"{name} {count}" for name, count in sorted(by_mode.items()))
        )
    if sources:
        lines.append("")
        lines.append("数据来源：" + "、".join(str(item) for item in sources))
    lines.append("")
    return "\n".join(lines)


def _fmt(value: Any) -> str:
    return "—" if value is None else f"{float(value):.1f}ms"
