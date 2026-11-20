from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.util import Inches


NOTES = [
    '从绘本 PDF 到统一故事状态。重点说明证据页、角色 ID 和视频时间轴共用同一份数据。',
    '两本官方绘本的真实产出。中文 12 页，英文 28 页，累计 40 页。',
    '核心跨页问答答案和证据页均通过，但这是团队验收集，不是隐藏测试集。',
    'Vosk 小模型只作为离线基线；正式展示优先在线 ASR，断网时使用预设文本兜底。',
    '官方绘本两个重点触控目标均已命中；复杂遮挡仍需在最终页面继续验证。',
    '总结本地可验证结果，并明确真实 VLM、在线 ASR、最终设备和 M3 成片仍为外部阻塞。',
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--assets', type=Path, required=True)
    args = parser.parse_args()
    assets = args.assets.resolve()
    images = sorted(assets.glob('*.png'))
    if not images:
        raise SystemExit('No slide images found')

    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    blank = presentation.slide_layouts[6]
    for index, image_path in enumerate(images):
        slide = presentation.slides.add_slide(blank)
        slide.shapes.add_picture(
            str(image_path),
            0,
            0,
            width=presentation.slide_width,
            height=presentation.slide_height,
        )
        if index < len(NOTES):
            slide.notes_slide.notes_text_frame.text = NOTES[index]

    pptx_path = assets / '冯硕腾_答辩素材.pptx'
    presentation.save(pptx_path)
    pdf_path = assets / '冯硕腾_答辩素材.pdf'
    raster = [Image.open(image).convert('RGB') for image in images]
    raster[0].save(pdf_path, save_all=True, append_images=raster[1:], resolution=144.0)
    print(pptx_path)
    print(pdf_path)


if __name__ == '__main__':
    main()
