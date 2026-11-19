"""按官方口径出延迟报表：话音结束 → TTS 首音，按达标比例统计。

用法示例：
    python scripts/latency_report.py                        # 今天
    python scripts/latency_report.py --days 7               # 最近 7 天
    python scripts/latency_report.py --paths logs/latency_2026-11-15_poststream.jsonl
    python scripts/latency_report.py --days 7 --out reports/latency_quant.md --json

注意：只有 backend=real 且未被标 warmup/demo/failed 的 run 计入达标率；
mock/mixed 只出现在 backend 分布里，不进达标率（交付物不拿 mock 当成绩）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.latency import read_runs, render_markdown, summarize  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="延迟达标比例报表（话音结束→TTS首音）")
    parser.add_argument("--paths", nargs="*", default=None, help="要统计的 JSONL；默认按 --days 取 logs/latency_*.jsonl")
    parser.add_argument("--days", type=int, default=1, help="默认统计今天；N 表示最近 N 天")
    parser.add_argument("--target", type=float, default=2000.0, help="达标阈值（毫秒），默认 2000")
    parser.add_argument("--warmup-runs", type=int, default=0, help="额外把最前面 N 条当预热剔除")
    parser.add_argument("--out", default=None, help="把 markdown 报表写到这个路径")
    parser.add_argument("--json", action="store_true", help="打印 JSON 而不是 markdown")
    return parser.parse_args(argv)


def resolve_paths(days: int) -> list[Path]:
    log_dir = ROOT / "logs"
    if days <= 1:
        from datetime import datetime

        return [log_dir / f"latency_{datetime.now().strftime('%Y-%m-%d')}.jsonl"]
    return sorted(log_dir.glob("latency_*.jsonl"))[-days:]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    paths = [Path(item) for item in args.paths] if args.paths else resolve_paths(args.days)
    existing = [path for path in paths if path.exists()]
    if not existing:
        print("没有找到延迟日志：" + "、".join(str(path) for path in paths), file=sys.stderr)
        print("先在页面里跑几次语音问答，或用 --paths 指定日志文件。", file=sys.stderr)
        return 2

    runs, bad_lines = read_runs(existing)
    summary = summarize(runs, target_ms=args.target, warmup_runs=args.warmup_runs)
    summary["files"] = [path.name for path in existing]
    summary["bad_lines"] = bad_lines
    markdown = render_markdown(summary, [path.name for path in existing])

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
        print(f"报表已写入：{out_path}")

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(markdown)

    if bad_lines:
        print(f"提示：有 {len(bad_lines)} 行无法解析，已跳过：{', '.join(bad_lines[:5])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
