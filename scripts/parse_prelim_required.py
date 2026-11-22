"""解析裁判/企业素材包里的 6 本绘本脚本，列出所有【必选】项并归类。

输出：reports/必选项清单.md + 控制台汇总
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"E:\ds\_yuxuan\企业预选赛绘本素材\绘本素材")
OUT = Path(r"E:\ds\paper-book\reports\必选项清单.md")
ACTION_WORDS = ("播放", "暂停", "继续", "结束播放", "Play", "Pause")


def classify(text: str) -> str:
    body = re.sub(r"^\d+\.\s*", "", text)
    body = re.sub(r"[（(]\s*必选\s*[)）]", "", body).strip()
    if body in ACTION_WORDS:
        return "播放控制"
    if body.startswith("找到"):
        return "定位画面"
    if body.startswith("[点击]"):
        return "点击目标"
    if body.startswith("高亮"):
        return "高亮文本"
    if body.startswith("查找"):
        return "检索文本"
    if body.endswith("？") or body.endswith("?") or body.startswith(("Why", "What", "Who", "Did", "Is", "Where")):
        return "问答"
    return "其他"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    rows: list[tuple[str, str, str, str]] = []
    counter: Counter = Counter()
    per_book: dict[str, Counter] = {}
    for script in sorted(ROOT.glob("*.txt")):
        book = script.stem
        per_book[book] = Counter()
        for line in script.read_text(encoding="utf-8").splitlines():
            if "必选" not in line:
                continue
            step = re.match(r"^(\d+)\.", line.strip())
            kind = classify(line)
            rows.append((book, step.group(1) if step else "?", kind, line.strip()))
            counter[kind] += 1
            per_book[book][kind] += 1

    lines = ["# 企业预选赛素材包：必选项清单", "", f"共 {len(rows)} 个必选动作。", "", "## 按类型汇总", ""]
    lines += ["| 类型 | 数量 |", "|---|---|"]
    lines += [f"| {kind} | {count} |" for kind, count in counter.most_common()]
    for book, counts in per_book.items():
        lines += ["", f"## {book}（{sum(counts.values())} 项）", "", "| 步骤 | 类型 | 内容 |", "|---|---|---|"]
        for row in rows:
            if row[0] != book:
                continue
            lines.append(f"| {row[1]} | {row[2]} | {row[3]} |")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"总必选动作：{len(rows)}")
    for kind, count in counter.most_common():
        print(f"  {kind}: {count}")
    for book, counts in per_book.items():
        print(f"{book}: {dict(counts)}")
    print(f"清单已写入：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())