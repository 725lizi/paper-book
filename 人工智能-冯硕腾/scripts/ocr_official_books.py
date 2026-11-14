from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pypdfium2 as pdfium
from rapidocr_onnxruntime import RapidOCR


def _as_seconds(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return sum(float(item) for item in value)
    return float(value)


def ocr_pdf(pdf_path: Path, output_dir: Path, dpi: int, engine: RapidOCR) -> dict[str, Any]:
    book_id = pdf_path.stem
    page_dir = output_dir / book_id / 'pages'
    page_dir.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(pdf_path))
    pages = []
    try:
        for index in range(len(document)):
            page_no = index + 1
            page = document[index]
            image_path = page_dir / f'page_{page_no:04d}.png'
            if not image_path.exists():
                page.render(scale=dpi / 72.0).to_pil().save(image_path)

            try:
                embedded_text = page.get_textpage().get_text_range().strip()
            except Exception:
                embedded_text = ''

            image = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise FileNotFoundError(image_path)
            started = time.perf_counter()
            result, engine_elapsed = engine(image)
            elapsed = time.perf_counter() - started
            lines = []
            for item in result or []:
                box, text, score = item
                xs = [float(point[0]) for point in box]
                ys = [float(point[1]) for point in box]
                lines.append({
                    'text': str(text),
                    'score': round(float(score), 4),
                    'box': [
                        round(min(xs), 2),
                        round(min(ys), 2),
                        round(max(xs), 2),
                        round(max(ys), 2),
                    ],
                })
            lines.sort(key=lambda row: (row['box'][1], row['box'][0]))
            scores = [line['score'] for line in lines]
            pages.append({
                'page_no': page_no,
                'image_path': str(image_path.resolve()),
                'width': int(image.shape[1]),
                'height': int(image.shape[0]),
                'embedded_text': embedded_text,
                'ocr': {
                    'engine': 'rapidocr_onnxruntime',
                    'text': ''.join(line['text'] for line in lines),
                    'lines': lines,
                    'mean_score': round(statistics.fmean(scores), 4) if scores else None,
                    'min_score': round(min(scores), 4) if scores else None,
                    'elapsed_seconds': round(_as_seconds(engine_elapsed) or elapsed, 4),
                    'empty_page': not lines,
                    'low_confidence': bool(scores) and min(scores) < 0.45,
                },
            })
            print(f'{book_id} page {page_no}/{len(document)}: {len(lines)} lines', flush=True)
    finally:
        document.close()
    return {
        'book_id': book_id,
        'source_pdf': str(pdf_path.resolve()),
        'page_count': len(pages),
        'pages': pages,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='批量渲染官方绘本PDF并运行RapidOCR')
    parser.add_argument('--input-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--dpi', type=int, default=200)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    engine = RapidOCR()
    books = []
    for pdf_path in sorted(args.input_dir.glob('*.pdf')):
        books.append(ocr_pdf(pdf_path, args.output_dir, args.dpi, engine))
    report = {'dpi': args.dpi, 'engine': 'rapidocr_onnxruntime', 'books': books}
    target = args.output_dir / 'official_ocr.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(target)


if __name__ == '__main__':
    main()
