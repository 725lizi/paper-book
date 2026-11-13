from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from PIL import Image


IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}


@dataclass
class SourcePage:
    page_no: int
    image_path: Path
    source_kind: str
    width: int
    height: int
    embedded_text: str = ''
    hotspots: list[dict] = field(default_factory=list)


def natural_key(path: Path) -> list[object]:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r'(\d+)', path.name)
    ]


def _image_pages(paths: Iterable[Path], output_dir: Path) -> list[SourcePage]:
    pages = []
    for page_no, path in enumerate(sorted(paths, key=natural_key), start=1):
        with Image.open(path) as image:
            width, height = image.size
        pages.append(SourcePage(page_no, path.resolve(), 'image', width, height))
    return pages


def _extract_hotspots(raw_page: object, render_width: int, render_height: int) -> list[dict]:
    try:
        box = raw_page.mediabox
        page_width = float(box.width)
        page_height = float(box.height)
        annotations = raw_page.get('/Annots') or []
    except Exception:
        return []
    hotspots = []
    for index, reference in enumerate(annotations, start=1):
        try:
            annotation = reference.get_object()
            rect = [float(value) for value in annotation.get('/Rect', [])]
            if len(rect) != 4 or page_width <= 0 or page_height <= 0:
                continue
            x1, y1, x2, y2 = rect
            nx1, nx2 = sorted([x1 / page_width, x2 / page_width])
            ny1, ny2 = sorted([1 - y2 / page_height, 1 - y1 / page_height])
            action = annotation.get('/A')
            action = action.get_object() if hasattr(action, 'get_object') else action
            uri = action.get('/URI') if action else None
            destination = annotation.get('/Dest')
            subtype = str(annotation.get('/Subtype', ''))
            content = annotation.get('/Contents') or annotation.get('/T') or ''
            hotspots.append({
                'hotspot_id': f'hotspot_{index:03d}',
                'type': subtype.lstrip('/'),
                'label': str(content or uri or destination or subtype),
                'uri': str(uri) if uri else None,
                'destination': str(destination) if destination else None,
                'normalized_bbox': [round(nx1, 6), round(ny1, 6), round(nx2, 6), round(ny2, 6)],
                'bbox': [
                    round(nx1 * render_width, 2),
                    round(ny1 * render_height, 2),
                    round(nx2 * render_width, 2),
                    round(ny2 * render_height, 2),
                ],
            })
        except Exception:
            continue
    return hotspots


def load_source_pages(input_path: Path, output_dir: Path, dpi: int = 200) -> list[SourcePage]:
    input_path = input_path.resolve()
    if not input_path.exists():
        raise FileNotFoundError(input_path)
    if input_path.is_dir():
        images = [p for p in input_path.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES]
        if not images:
            raise ValueError(f'目录中没有支持的图片：{input_path}')
        return _image_pages(images, output_dir)
    if input_path.suffix.lower() in IMAGE_SUFFIXES:
        return _image_pages([input_path], output_dir)
    if input_path.suffix.lower() != '.pdf':
        raise ValueError(f'不支持的输入格式：{input_path.suffix}')
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise RuntimeError('PDF输入需要pypdfium2，执行 pip install pypdfium2') from exc
    page_dir = output_dir / 'pages'
    page_dir.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(input_path))
    try:
        from pypdf import PdfReader
        pypdf_pages = PdfReader(str(input_path)).pages
    except Exception:
        pypdf_pages = []
    pages = []
    scale = dpi / 72.0
    for index in range(len(document)):
        page_no = index + 1
        page = document[index]
        bitmap = page.render(scale=scale)
        image_path = page_dir / f'page_{page_no:04d}.png'
        bitmap.to_pil().save(image_path)
        try:
            embedded_text = page.get_textpage().get_text_range().strip()
        except Exception:
            embedded_text = ''
        raw_page = pypdf_pages[index] if index < len(pypdf_pages) else None
        hotspots = _extract_hotspots(raw_page, bitmap.width, bitmap.height) if raw_page else []
        pages.append(
            SourcePage(
                page_no=page_no,
                image_path=image_path.resolve(),
                source_kind='pdf',
                width=bitmap.width,
                height=bitmap.height,
                embedded_text=embedded_text,
                hotspots=hotspots,
            )
        )
    document.close()
    if not pages:
        raise ValueError('PDF没有页面')
    return pages

