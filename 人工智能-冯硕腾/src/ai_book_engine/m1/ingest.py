from __future__ import annotations

import re
from dataclasses import dataclass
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
        pages.append(
            SourcePage(
                page_no=page_no,
                image_path=image_path.resolve(),
                source_kind='pdf',
                width=bitmap.width,
                height=bitmap.height,
                embedded_text=embedded_text,
            )
        )
    document.close()
    if not pages:
        raise ValueError('PDF没有页面')
    return pages

