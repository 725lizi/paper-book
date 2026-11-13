from __future__ import annotations

import json
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .io_utils import ensure_dir


PAGE_SIZE = (960, 720)
CREAM = "#fff7df"
GREEN = "#a8d68b"
DARK_GREEN = "#2d5a37"
INK = "#263238"


STORY_PAGES = [
    {
        "page_no": 1,
        "text": "清晨，小兔朵朵撑着红雨伞走进森林。她看见小松鼠在雨里发抖。",
        "summary": "清晨下雨，小兔朵朵带着红雨伞走进森林，发现小松鼠淋雨发抖。",
        "scene": "雨天森林入口",
        "characters": ["小兔朵朵", "小松鼠"],
        "action": "朵朵撑着红雨伞，看见淋雨的小松鼠。",
        "emotion": "担心",
        "objects": ["红雨伞", "小蘑菇"],
    },
    {
        "page_no": 2,
        "text": "朵朵把雨伞移到小松鼠头顶。两个好朋友一起躲到大树下。",
        "summary": "朵朵主动分享雨伞，两个好朋友一起在大树下躲雨。",
        "scene": "大树下",
        "characters": ["小兔朵朵", "小松鼠"],
        "action": "朵朵把雨伞移到小松鼠头顶，它们一起躲雨。",
        "emotion": "温暖",
        "objects": ["红雨伞", "大树", "松果"],
    },
    {
        "page_no": 3,
        "text": "雨停了，小松鼠把一颗松果送给朵朵。朵朵开心地笑了。",
        "summary": "雨停后，小松鼠用松果感谢朵朵，朵朵开心地笑了。",
        "scene": "雨后的森林",
        "characters": ["小兔朵朵", "小松鼠"],
        "action": "小松鼠把松果送给朵朵，朵朵笑了。",
        "emotion": "开心",
        "objects": ["松果", "彩虹"],
    },
]

EN_STORY_PAGES = [
    {
        'page_no': 1,
        'text': 'On a rainy morning, Duoduo the rabbit walks into the forest with a red umbrella. She sees Little Squirrel shivering in the rain.',
        'summary': 'Duoduo finds Little Squirrel getting wet in the rain.',
        'scene': 'Rainy forest entrance',
        'characters': ['Duoduo', 'Little Squirrel'],
        'action': 'Duoduo holds a red umbrella and sees Little Squirrel shivering.',
        'emotion': 'worried',
        'objects': ['red umbrella', 'little mushroom'],
    },
    {
        'page_no': 2,
        'text': 'Duoduo moves the umbrella over Little Squirrel. The two friends shelter together under a big tree.',
        'summary': 'Duoduo shares the umbrella, and the friends shelter under a big tree.',
        'scene': 'Under a big tree',
        'characters': ['Duoduo', 'Little Squirrel'],
        'action': 'Duoduo moves the umbrella over Little Squirrel.',
        'emotion': 'warm',
        'objects': ['red umbrella', 'big tree', 'acorn'],
    },
    {
        'page_no': 3,
        'text': 'The rain stops. Little Squirrel gives Duoduo an acorn as a gift. Duoduo smiles happily.',
        'summary': 'After the rain, Little Squirrel gives Duoduo an acorn and she smiles.',
        'scene': 'Forest after rain',
        'characters': ['Duoduo', 'Little Squirrel'],
        'action': 'Little Squirrel gives Duoduo an acorn.',
        'emotion': 'happy',
        'objects': ['acorn', 'rainbow'],
    },
]


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/simsun.ttc"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _wrap_cjk(text: str, width: int) -> list[str]:
    return [text[i : i + width] for i in range(0, len(text), width)]


def _draw_rabbit(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    scale: float = 1.0,
    umbrella: bool = False,
) -> None:
    s = scale
    body = (x - 34 * s, y - 22 * s, x + 34 * s, y + 72 * s)
    head = (x - 28 * s, y - 60 * s, x + 28 * s, y + 3 * s)
    draw.ellipse(body, fill="#f6f1ef", outline=INK, width=3)
    draw.ellipse(head, fill="#f6f1ef", outline=INK, width=3)
    draw.ellipse(
        (x - 21 * s, y - 112 * s, x - 7 * s, y - 48 * s),
        fill="#f6f1ef",
        outline=INK,
        width=3,
    )
    draw.ellipse(
        (x + 7 * s, y - 112 * s, x + 21 * s, y - 48 * s),
        fill="#f6f1ef",
        outline=INK,
        width=3,
    )
    draw.ellipse((x - 17 * s, y - 31 * s, x - 7 * s, y - 19 * s), fill=INK)
    draw.ellipse((x + 7 * s, y - 31 * s, x + 17 * s, y - 19 * s), fill=INK)
    draw.arc((x - 10 * s, y - 24 * s, x + 10 * s, y - 4 * s), 10, 170, fill=INK, width=2)
    draw.ellipse(
        (x - 7 * s, y - 15 * s, x + 7 * s, y - 3 * s),
        fill="#ef8e9b",
        outline=INK,
        width=1,
    )
    if umbrella:
        draw.line((x, y + 15 * s, x + 48 * s, y - 92 * s), fill="#663c2f", width=5)
        draw.pieslice(
            (x + 4 * s, y - 145 * s, x + 112 * s, y - 58 * s),
            180,
            360,
            fill="#e84f4f",
            outline=INK,
            width=3,
        )


def _draw_squirrel(draw: ImageDraw.ImageDraw, x: int, y: int, scale: float = 1.0) -> None:
    s = scale
    draw.ellipse(
        (x - 38 * s, y + 16 * s, x + 6 * s, y + 82 * s),
        fill="#c77b43",
        outline=INK,
        width=3,
    )
    draw.ellipse(
        (x - 20 * s, y - 15 * s, x + 35 * s, y + 52 * s),
        fill="#d99057",
        outline=INK,
        width=3,
    )
    draw.ellipse(
        (x - 10 * s, y - 48 * s, x + 30 * s, y - 5 * s),
        fill="#d99057",
        outline=INK,
        width=3,
    )
    draw.polygon(
        [
            (x - 5 * s, y - 39 * s),
            (x + 1 * s, y - 65 * s),
            (x + 11 * s, y - 38 * s),
        ],
        fill="#d99057",
        outline=INK,
    )
    draw.polygon(
        [
            (x + 14 * s, y - 37 * s),
            (x + 26 * s, y - 62 * s),
            (x + 30 * s, y - 34 * s),
        ],
        fill="#d99057",
        outline=INK,
    )
    draw.ellipse((x + 4 * s, y - 29 * s, x + 9 * s, y - 23 * s), fill=INK)
    draw.ellipse((x + 20 * s, y - 29 * s, x + 25 * s, y - 23 * s), fill=INK)
    draw.arc((x + 7 * s, y - 26 * s, x + 24 * s, y - 8 * s), 10, 170, fill=INK, width=2)


def _draw_tree(draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
    draw.rectangle((x - 30, y - 105, x + 30, y + 210), fill="#8a5a37", outline=INK, width=3)
    draw.ellipse((x - 170, y - 250, x + 150, y - 12), fill="#5da659", outline=DARK_GREEN, width=4)
    draw.ellipse((x - 110, y - 285, x + 190, y - 50), fill="#79bd67", outline=DARK_GREEN, width=4)


def _draw_page(page_no: int) -> Image.Image:
    image = Image.new("RGB", PAGE_SIZE, CREAM)
    draw = ImageDraw.Draw(image)
    draw.rectangle((28, 26, PAGE_SIZE[0] - 28, PAGE_SIZE[1] - 26), outline="#e3c98d", width=3)

    for x in range(0, PAGE_SIZE[0], 120):
        draw.ellipse((x - 90, 470, x + 90, 700), fill=GREEN)

    draw.rounded_rectangle((62, 55, 898, 190), radius=22, fill="#fffdf5", outline="#e5cf9b", width=3)
    page = STORY_PAGES[page_no - 1]
    y = 78
    for line in _wrap_cjk(page["text"], 23):
        draw.text((92, y), line, font=_font(30), fill=INK)
        y += 45

    _draw_tree(draw, 220, 430)

    if page_no == 1:
        for rain_x in range(90, 900, 82):
            draw.line((rain_x, 230, rain_x - 22, 340), fill="#76add8", width=3)
        _draw_rabbit(draw, 360, 440, 1.0, umbrella=True)
        _draw_squirrel(draw, 650, 445, 1.0)
        draw.ellipse((836, 552, 880, 596), fill="#ec6b5e", outline=INK, width=3)
        draw.rectangle((853, 592, 863, 615), fill="#f0d3aa", outline=INK, width=2)
    elif page_no == 2:
        draw.arc((540, 250, 840, 530), 200, 340, fill="#76add8", width=3)
        _draw_rabbit(draw, 445, 455, 1.08, umbrella=True)
        _draw_squirrel(draw, 610, 464, 0.88)
        draw.ellipse((748, 586, 781, 618), fill="#a46b3e", outline=INK, width=2)
    else:
        draw.arc((90, 210, 880, 880), 200, 340, fill="#ef6a63", width=9)
        draw.arc((120, 240, 850, 850), 200, 340, fill="#f2b94b", width=7)
        draw.arc((150, 270, 820, 820), 200, 340, fill="#65b96d", width=5)
        _draw_rabbit(draw, 340, 454, 1.1)
        _draw_squirrel(draw, 605, 462, 0.92)
        draw.ellipse((545, 410, 585, 450), fill="#a46b3e", outline=INK, width=3)
        draw.line((552, 400, 577, 390), fill=DARK_GREEN, width=4)

    draw.text((848, 665), f"{page_no}", font=_font(24, bold=True), fill="#7d6b50")
    return image


def generate_sample_book(output_dir: Path) -> dict:
    image_dir = ensure_dir(output_dir)
    page_paths = []
    for page in STORY_PAGES:
        path = image_dir / f"page_{page['page_no']:02d}.png"
        _draw_page(page["page_no"]).save(path)
        page_paths.append(str(path.resolve()))

    manifest = {
        "book": {
            "book_id": "public_sample_rabbit_umbrella",
            "title": "小兔的雨伞",
            "language": "zh",
            "style": "温暖水彩儿童绘本，柔和轮廓，米白与森林绿主色",
            "license": "本项目原创合成样图，可用于比赛演示",
        },
        "pages": [
            {
                **page,
                "image_path": page_paths[index],
            }
            for index, page in enumerate(STORY_PAGES)
        ],
        "click_case": {
            "page_no": 1,
            "x": 858,
            "y": 574,
            "target": "小蘑菇",
            "expected_bbox": [836, 552, 880, 596],
            "stress": "小目标",
        },
    }
    manifest_path = image_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def generate_english_sample_book(output_dir: Path) -> dict:
    image_dir = ensure_dir(output_dir)
    page_paths = []
    for page in EN_STORY_PAGES:
        image = _draw_page(page['page_no'])
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((62, 55, 898, 205), radius=22, fill='#fffdf5', outline='#e5cf9b', width=3)
        y = 76
        for line in textwrap.wrap(page['text'], width=52):
            draw.text((88, y), line, font=_font(25), fill=INK)
            y += 32
        path = image_dir / f"page_{page['page_no']:02d}.png"
        image.save(path)
        page_paths.append(str(path.resolve()))
    manifest = {
        'book': {
            'book_id': 'public_sample_rabbit_umbrella_en',
            'title': "Duoduo's Umbrella",
            'language': 'en',
            'style': 'warm watercolor children book, soft outlines, cream and forest green palette',
            'license': 'Original synthetic sample generated by this project',
        },
        'pages': [
            {**page, 'image_path': page_paths[index]}
            for index, page in enumerate(EN_STORY_PAGES)
        ],
        'click_case': {
            'page_no': 1,
            'x': 858,
            'y': 574,
            'target': 'little mushroom',
            'expected_bbox': [836, 552, 880, 596],
            'stress': 'small target',
        },
    }
    (image_dir / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    return manifest

