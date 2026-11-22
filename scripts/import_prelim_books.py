"""把企业预选赛素材包的 6 本绘本转成“可用的页面图 + 元数据”。

为什么需要：
    素材 PDF 是纯图片版（无文字层），但每页都嵌着 JP2/PNG 大图。
    触控、逐帧识别、视频合成都需要“页面图”，这里用 pypdf 抽出每页最大的那张图，
    转成标准 PNG，并生成 book.json（页数、音频清单、必选动作数）。

输出：
    人工智能-冯硕腾/artifacts/prelim/{book}/page_01.png ...
    人工智能-冯硕腾/artifacts/prelim/{book}/book.json

用法：
    python scripts/import_prelim_books.py --src "E:\\ds\\_yuxuan\\企业预选赛绘本素材\\绘本素材"
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_ROOT = ROOT / "人工智能-冯硕腾" / "artifacts" / "prelim"
DEFAULT_SRC = Path(r"E:\ds\_yuxuan\企业预选赛绘本素材\绘本素材")


def page_images(page) -> list:
    try:
        return list(page.images)
    except Exception:
        return []


def render_with_fitz(pdf_path: Path, out_dir: Path, dpi: int = 150) -> list[list[int]] | None:
    """优先用 PyMuPDF 渲染整页（快且稳定）；没装就返回 None 走 pypdf 提取。"""
    try:
        import fitz  # type: ignore
    except Exception:
        return None
    sizes: list[list[int]] = []
    document = fitz.open(str(pdf_path))
    for index, page in enumerate(document, start=1):
        target = out_dir / f"page_{index:02d}.png"
        if target.exists() and target.stat().st_size > 1000:
            sizes.append([0, 0])
            continue
        pixmap = page.get_pixmap(dpi=dpi)
        pixmap.save(str(target))
        sizes.append([pixmap.width, pixmap.height])
    document.close()
    return sizes


def save_largest_image(page, target: Path) -> tuple[int, int] | None:
    images = page_images(page)
    if not images:
        return None
    best = max(images, key=lambda item: len(item.data or b""))
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(best.data))
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.save(target, "PNG")
        return image.size
    except Exception as exc:  # JPEG2000 解码失败等
        print(f"    [warn] 图片解码失败：{type(exc).__name__}: {exc}")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入预选赛绘本页面图")
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    args = parser.parse_args(argv)
    src = Path(args.src)
    if not src.exists():
        print(f"[FAIL] 素材目录不存在：{src}", file=sys.stderr)
        return 2

    from pypdf import PdfReader

    pdfs = sorted(src.glob("*.pdf"))
    if not pdfs:
        print(f"[FAIL] 没有 PDF：{src}", file=sys.stderr)
        return 2

    summary = []
    for pdf in pdfs:
        book = pdf.stem
        out_dir = OUT_ROOT / book
        out_dir.mkdir(parents=True, exist_ok=True)
        reader = PdfReader(str(pdf))
        sizes: list[list[int]] = []
        rendered = render_with_fitz(pdf, out_dir)
        if rendered is not None:
            sizes = rendered
        else:
            for index, page in enumerate(reader.pages, start=1):
                target = out_dir / f"page_{index:02d}.png"
                if target.exists() and target.stat().st_size > 1000:
                    sizes.append([0, 0])
                    continue
                size = save_largest_image(page, target)
                sizes.append(list(size) if size else [0, 0])

        audio = sorted((src / book).glob("*.wav")) if (src / book).is_dir() else []
        scripting = (src / f"{book}.txt").read_text(encoding="utf-8") if (src / f"{book}.txt").exists() else ""
        required = [line.strip() for line in scripting.splitlines() if "必选" in line]
        meta = {
            "book": book,
            "source_pdf": str(pdf),
            "pages": len(reader.pages),
            "page_images": [item for item in sizes if item[0]],
            "audio_files": [item.name for item in audio],
            "required_actions": required,
            "text_layer": False,
            "note": "PDF 为纯图片版；文字内容需 OCR/视觉理解后才能用于问答与检索",
        }
        (out_dir / "book.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        ok = len(meta["page_images"])
        summary.append((book, len(reader.pages), ok, len(audio), len(required)))
        print(f"{book}: PDF {len(reader.pages)} 页 → 成功导出 {ok} 页，音频 {len(audio)}，必选 {len(required)}")

    print("\n汇总：")
    for book, pages, ok, audio, required in summary:
        flag = "OK" if ok == pages else "注意"
        print(f"  [{flag}] {book}: {ok}/{pages} 页图, {audio} 音频, {required} 必选项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())