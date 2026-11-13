"""素材台账校验：6 本绘本 × 每本 50 条 Query 音频 = 300 条。

用途：素材下发后，按 assets_ledger.csv 模板登记；
本脚本负责报缺（哪本没登记、哪本音频不够、哪些行字段空），避免人工数漏。
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import Counter, defaultdict

EXPECTED_BOOKS = 6
QUERIES_PER_BOOK = 50

COLUMNS = [
    "素材类型",
    "素材编号",
    "所属绘本",
    "文件名",
    "格式",
    "分辨率或采样率",
    "大小KB",
    "页数或时长秒",
    "说话人/口音/噪声",
    "来源",
    "授权说明",
    "存放路径",
    "盘点人",
    "盘点日期",
    "验收状态",
    "备注",
]
REQUIRED_VALUE = ("素材类型", "素材编号", "文件名", "格式", "来源", "存放路径")


def load(path: str) -> tuple[list[dict], list[str]]:
    if not os.path.exists(path):
        return [], [f"台账文件不存在：{path}"]
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        missing = [c for c in COLUMNS if c not in header]
        rows = [dict(r) for r in reader]
    return rows, [f"表头缺少列：{', '.join(missing)}"] if missing else []


def summarize(rows: list[dict]) -> dict:
    books = []
    audio_by_book: dict[str, int] = defaultdict(int)
    type_counter = Counter()
    empty_required: list[str] = []

    for i, row in enumerate(rows, start=2):  # 从第 2 行开始（Excel 行号）
        kind = (row.get("素材类型") or "").strip()
        if not kind:
            continue
        type_counter[kind] += 1
        for col in REQUIRED_VALUE:
            if not (row.get(col) or "").strip():
                empty_required.append(f"第 {i} 行「{col}」为空")
        if kind in ("绘本", "绘本书"):
            books.append((row.get("素材编号") or "").strip())
        elif kind.lower() in ("query音频", "query", "query 音频"):
            key = (row.get("所属绘本") or "").strip()
            audio_by_book[key] += 1

    books = [b for b in books if b]
    missing_audio = {
        b: QUERIES_PER_BOOK - audio_by_book.get(b, 0) for b in books if audio_by_book.get(b, 0) < QUERIES_PER_BOOK
    }
    orphan_audio = [b for b in audio_by_book if b and b not in books]
    return {
        "rows": len(rows),
        "types": dict(type_counter),
        "books": books,
        "book_count": len(books),
        "audio_total": sum(audio_by_book.values()),
        "audio_by_book": dict(sorted(audio_by_book.items())),
        "missing_audio": missing_audio,
        "orphan_audio": orphan_audio,
        "empty_required": empty_required[:20],
        "empty_required_count": len(empty_required),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="素材台账校验")
    ap.add_argument("--csv", default="assets_ledger.csv")
    ap.add_argument("--strict", action="store_true", help="严格模式：不足 6 本 300 条即失败（素材实填后用）")
    args = ap.parse_args(argv)

    from . import envfmt  # 延迟导入：本模块也会被当作独立脚本直接跑

    path = args.csv if os.path.isabs(args.csv) else envfmt.path(args.csv)
    rows, errors = load(path)

    print(f"[ledger] 文件：{envfmt.rel(path)}")
    if errors:
        for e in errors:
            print(f"[ledger] 结构错误：{e}")
        return 2

    s = summarize(rows)
    print(f"[ledger] 已登记行数：{s['rows']}；类型分布：{s['types'] or '空'}")
    print(f"[ledger] 绘本：{s['book_count']}/{EXPECTED_BOOKS} 本  音频：{s['audio_total']}/{EXPECTED_BOOKS * QUERIES_PER_BOOK} 条")
    if s["audio_by_book"]:
        for b, n in s["audio_by_book"].items():
            flag = "OK" if n >= QUERIES_PER_BOOK else f"缺 {QUERIES_PER_BOOK - n}"
            print(f"  - 绘本 {b or '(未填所属绘本)'}: {n} 条（{flag}）")
    if s["orphan_audio"]:
        print(f"[ledger] 警告：以下音频的所属绘本没有登记绘本行：{s['orphan_audio']}")
    if s["empty_required_count"]:
        print(f"[ledger] 警告：{s['empty_required_count']} 处必填字段为空，例如：{s['empty_required'][:3]}")

    if args.strict:
        ok = s["book_count"] >= EXPECTED_BOOKS and s["audio_total"] >= EXPECTED_BOOKS * QUERIES_PER_BOOK and not s["orphan_audio"] and not s["empty_required_count"]
        print(f"[ledger] 严格模式：{'通过' if ok else '未通过'}")
        return 0 if ok else 1

    print("[ledger] 当前为模板/待填状态（素材到位后实填，再用 --strict 验收）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
