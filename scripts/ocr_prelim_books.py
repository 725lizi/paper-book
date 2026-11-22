"""对预选赛 6 本绘本的页面图做本地 OCR，产出带坐标的文字块。

为什么需要：
    素材 PDF 是纯图片版，查找/高亮/问答都要“字 + 位置”。
    RapidOCR 完全本地运行（不联网、不花钱），识别结果保存为每本一份 ocr.json：
        {"book": "...", "pages": [{"page": 1, "size": [w,h],
          "lines": [{"text": "积木城堡", "box": [[x1,y1],...], "score": 0.93}]}]}

用法：
    python scripts/ocr_prelim_books.py                    # 全部 6 本
    python scripts/ocr_prelim_books.py --book 中文绘本01   # 只跑一本
    python scripts/ocr_prelim_books.py --limit 3          # 每本只跑前 3 页（先验证）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRELIM = ROOT / "人工智能-冯硕腾" / "artifacts" / "prelim"


def build_engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:
        raise SystemExit(f"RapidOCR 不可用：{type(exc).__name__}: {exc}") from exc
    return RapidOCR()


def run_book(engine, book_dir: Path, limit: int | None = None) -> dict:
    from PIL import Image

    pages = sorted(book_dir.glob("page_*.png"))
    if limit:
        pages = pages[:limit]
    result = {"book": book_dir.name, "pages": []}
    temp_dir = book_dir / ".ocr_tmp"
    temp_dir.mkdir(exist_ok=True)
    for image_path in pages:
        started = time.perf_counter()
        image = Image.open(image_path)
        width, height = image.size
        # 跨页大图（2700+ 宽）直接送 OCR 很慢；缩到最长边 1400，坐标再换算回原图
        scale = 1.0
        feed_path = image_path
        if max(width, height) > 1400:
            scale = 1400 / max(width, height)
            resized = image.resize((int(width * scale), int(height * scale)))
            feed_path = temp_dir / image_path.name
            resized.save(feed_path)
        raw, _elapsed = engine(str(feed_path))
        lines = []
        for item in raw or []:
            box, text, score = item[0], item[1], item[2]
            if not text or not str(text).strip():
                continue
            points = [
                [float(point[0]) / scale, float(point[1]) / scale] for point in box
            ]
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            lines.append(
                {
                    "text": str(text).strip(),
                    "box": points,
                    "bbox": [min(xs), min(ys), max(xs), max(ys)],
                    "score": round(float(score), 3),
                }
            )
        page_no = int(image_path.stem.split("_")[-1])
        result["pages"].append({"page": page_no, "scale": round(scale, 4), "lines": lines})
        print(
            f"  {book_dir.name} 第 {page_no} 页：{len(lines)} 行文字 "
            f"({(time.perf_counter() - started):.1f}s)"
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="预选赛绘本页面 OCR")
    parser.add_argument("--book", default="", help="只处理一本（书名=目录名）")
    parser.add_argument("--limit", type=int, default=0, help="每本只跑前 N 页（0=全部）")
    parser.add_argument("--force", action="store_true", help="已有 ocr.json 也重跑")
    args = parser.parse_args(argv)

    if not PRELIM.is_dir():
        print(f"[FAIL] 页面图目录不存在：{PRELIM}（先跑 import_prelim_books.py）", file=sys.stderr)
        return 2

    engine = build_engine()
    books = sorted(path for path in PRELIM.iterdir() if path.is_dir())
    if args.book:
        books = [path for path in books if path.name == args.book]
    if not books:
        print("[FAIL] 没有匹配的绘本目录", file=sys.stderr)
        return 2

    summary = []
    for book_dir in books:
        target = book_dir / "ocr.json"
        if target.is_file() and not args.force:
            existing = json.loads(target.read_text(encoding="utf-8"))
            print(f"\n=== {book_dir.name} === 已有 {len(existing.get('pages') or [])} 页 OCR，跳过（--force 可重跑）")
            continue
        print(f"\n=== {book_dir.name} ===")
        started = time.perf_counter()
        data = run_book(engine, book_dir, args.limit or None)
        data["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        pages = len(data["pages"])
        lines = sum(len(page["lines"]) for page in data["pages"])
        cost = time.perf_counter() - started
        summary.append((book_dir.name, pages, lines, cost))
        print(f"  写入 {target.relative_to(ROOT)}：{pages} 页 / {lines} 行 / {cost:.0f}s")

    print("\n汇总：")
    for book, pages, lines, cost in summary:
        print(f"  {book}: {pages} 页, {lines} 行文字, {cost:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())