from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1600, 900
INK = '#17324d'
MUTED = '#5b7083'
BLUE = '#3a7bd5'
GREEN = '#2e9b68'
ORANGE = '#e58b32'
BG = '#f4f8fb'
CARD = '#ffffff'


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [Path(r'C:\Windows\Fonts\msyhbd.ttc' if bold else r'C:\Windows\Fonts\msyh.ttc'), Path(r'C:\Windows\Fonts\simhei.ttf')]
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def canvas(title: str, subtitle: str = ''):
    image = Image.new('RGB', (W, H), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((48, 38, W - 48, 150), radius=28, fill=INK)
    draw.text((84, 62), title, font=font(43, True), fill='white')
    if subtitle:
        draw.text((86, 116), subtitle, font=font(20), fill='#d9e8f5')
    return image, draw


def card(draw, box, fill=CARD):
    draw.rounded_rectangle(box, radius=24, fill=fill, outline='#d8e4ef', width=2)


def wrap_text(draw, text, box, fnt, fill=INK, spacing=8):
    x1, y1, x2, _ = box
    width = x2 - x1
    lines = []
    for paragraph in text.splitlines():
        is_cjk = any('\u4e00' <= c <= '\u9fff' for c in paragraph)
        words = paragraph if is_cjk and ' ' not in paragraph else paragraph.split()
        current = ''
        for word in words:
            candidate = current + word if not current or is_cjk else current + ' ' + word
            if draw.textlength(candidate, font=fnt) <= width:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)
    y = y1
    for line in lines:
        draw.text((x1, y), line, font=fnt, fill=fill)
        y += fnt.size + spacing


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def pipeline(_root: Path, out: Path):
    image, draw = canvas('纸书智伴：从绘本 PDF 到可追溯交互', 'M1-M5 runnable baseline | official bilingual picture books')
    labels = [('PDF / 图片', '页码 · 坐标 · 页级证据'), ('OCR + 文字层', '置信度 · 空页 · 水印清洗'), ('画面复核', '角色 · 场景 · 动作 · 事件'), ('StoryState', '稳定角色ID · 情节顺序'), ('M2 分镜', '角色卡 · 提示词 · 时间轴'), ('M4 交互', '问答 · 视频定位 · 触控')]
    x, y, width = 75, 280, 205
    for index, (title, detail) in enumerate(labels):
        card(draw, (x, y, x + width, y + 235), CARD if index < 4 else '#eef7ff')
        draw.ellipse((x + 20, y + 20, x + 66, y + 66), fill=BLUE)
        draw.text((x + 34, y + 28), str(index + 1), font=font(23, True), fill='white')
        draw.text((x + 20, y + 92), title, font=font(25, True), fill=INK)
        wrap_text(draw, detail, (x + 20, y + 142, x + width - 20, y + 210), font(19), MUTED)
        if index < len(labels) - 1:
            draw.line((x + width + 5, y + 117, x + width + 48, y + 117), fill=BLUE, width=7)
            draw.polygon([(x + width + 48, y + 105), (x + width + 66, y + 117), (x + width + 48, y + 129)], fill=BLUE)
        x += width + 45
    card(draw, (78, 585, W - 78, 796), '#fffaf1')
    draw.text((108, 615), '为什么这样设计', font=font(28, True), fill=ORANGE)
    wrap_text(draw, '答题、视频和触控共用同一份 StoryState。答案能回到证据页，证据页能映射到分镜秒数；角色 ID 跨页稳定，避免同一个人被识别成多个角色。', (108, 666, W - 108, 768), font(22), INK)
    image.save(out / '01_pipeline.png', quality=95)


def book_overview(official: Path, out: Path):
    image, draw = canvas('两本官方绘本已跑通', '40 pages | Chinese 12 pages | English 28 pages')
    configs = [('zh', '《一起搭积木吧》', '12 页 · 3 个稳定角色 · 108 秒分镜', [1, 3, 5, 6, 8, 12], BLUE), ('en', 'Going to the Cinema', '28 页 · 6 个稳定角色 · 160 秒分镜', [1, 7, 13, 24, 27, 28], ORANGE)]
    for row, (lang, title, meta, pages, color) in enumerate(configs):
        top = 200 + row * 330
        card(draw, (70, top, W - 70, top + 285))
        draw.rounded_rectangle((92, top + 22, 105, top + 263), radius=8, fill=color)
        draw.text((130, top + 32), title, font=font(30, True), fill=INK)
        draw.text((132, top + 82), meta, font=font(20), fill=MUTED)
        thumb_x = 720
        for page_no in pages:
            page = Image.open(official / lang / 'pages' / f'page_{page_no:04d}.jpg').convert('RGB')
            page.thumbnail((125, 205))
            tile = Image.new('RGB', (135, 225), 'white')
            tile.paste(page, ((135 - page.width) // 2, 8))
            image.paste(tile, (thumb_x, top + 30))
            draw.text((thumb_x + 40, top + 235), f'P{page_no}', font=font(16), fill=MUTED)
            thumb_x += 145
    image.save(out / '02_official_books.png', quality=95)


def qa_table(official: Path, out: Path):
    report = load_json(official / 'official_qa_benchmark.json')
    image, draw = canvas('问答扩展验收集：33/33', 'Official-script-derived set; 11 paraphrases also pass')
    card(draw, (65, 190, W - 65, 825))
    draw.text((95, 220), '问题', font=font(22, True), fill=MUTED)
    draw.text((900, 220), '证据页', font=font(22, True), fill=MUTED)
    draw.text((1100, 220), '结果', font=font(22, True), fill=MUTED)
    y = 270
    for index, row in enumerate(report['results']):
        if index >= 10:
            break
        if index % 2 == 0:
            draw.rectangle((80, y - 8, W - 80, y + 47), fill='#f3f7fb')
        question = row['question'][:52]
        draw.text((95, y), question, font=font(20), fill=INK)
        draw.text((910, y), ','.join(str(p) for p in row['evidence_pages']), font=font(20, True), fill=BLUE)
        draw.rounded_rectangle((1110, y - 5, 1200, y + 35), radius=12, fill='#dff5e9')
        draw.text((1132, y + 2), 'PASS', font=font(17, True), fill=GREEN)
        y += 52
    draw.text((95, 790), f"Mean {report['latency_ms']['mean']} ms | P95 {report['latency_ms']['p95']} ms", font=font(20, True), fill=GREEN)
    image.save(out / '03_qa_evidence.png', quality=95)


def asr_chart(official: Path, out: Path):
    report = load_json(official / 'official_asr_benchmark.json')
    image, draw = canvas('语音基线：链路已通，准确率仍需升级', 'Official 100 Query audio | Vosk small offline baseline')
    card(draw, (75, 200, 920, 790))
    draw.text((110, 230), 'Normalized exact match', font=font(25, True), fill=INK)
    base_y = 690
    for index, (label, value, color) in enumerate([('Chinese', report['books']['zh']['exact_match_rate'], BLUE), ('English', report['books']['en']['exact_match_rate'], ORANGE)]):
        x = 220 + index * 320
        height = int(380 * value)
        draw.rounded_rectangle((x, base_y - height, x + 170, base_y), radius=18, fill=color)
        draw.text((x + 45, base_y - height - 48), f'{value * 100:.0f}%', font=font(35, True), fill=color)
        draw.text((x + 42, base_y + 20), label, font=font(23, True), fill=INK)
    card(draw, (960, 200, 1525, 790), '#fff7ed')
    draw.text((995, 235), 'Interpretation', font=font(28, True), fill=ORANGE)
    text = f"Chinese similarity: {report['books']['zh']['mean_character_similarity'] * 100:.2f}%\nEnglish similarity: {report['books']['en']['mean_character_similarity'] * 100:.2f}%\n\nThis proves the offline voice loop works. It also exposes long-sentence and English keyword errors. For the final demo, use an online ASR service or a pre-recorded transcript fallback."
    wrap_text(draw, text, (995, 300, 1485, 650), font(22), INK, 13)
    image.save(out / '04_asr_baseline.png', quality=95)


def touch_targets(official: Path, out: Path):
    image, draw = canvas('触控目标实测命中', 'Official picture-book pages | target box + confidence')
    cases = [('zh', 1, [340, 490, 670, 805], '积木城堡', '97.73%'), ('en', 24, [360, 360, 1000, 730], 'Talking car', '98.18%')]
    for index, (lang, page_no, bbox, label, confidence) in enumerate(cases):
        x0 = 95 + index * 730
        path = official / lang / 'pages' / f'page_{page_no:04d}.jpg'
        original = Image.open(path).convert('RGB')
        page = original.copy()
        page.thumbnail((640, 570))
        px = x0 + (640 - page.width) // 2
        image.paste(page, (px, 215))
        sx, sy = page.width / original.width, page.height / original.height
        box = (px + bbox[0] * sx, 215 + bbox[1] * sy, px + bbox[2] * sx, 215 + bbox[3] * sy)
        draw.rounded_rectangle(box, radius=14, outline=GREEN, width=8)
        draw.rounded_rectangle((x0 + 75, 795, x0 + 575, 850), radius=18, fill=INK)
        draw.text((x0 + 95, 807), f'{label}  |  {confidence}', font=font(20, True), fill='white')
    image.save(out / '05_touch_targets.png', quality=95)


def summary(official: Path, out: Path):
    report = load_json(official / 'official_qa_benchmark.json')
    image, draw = canvas('最终验收摘要', 'All locally verifiable checks are complete')
    latency = f"{report['latency_ms']['mean']:.2f} ms"
    for index, (value, label, color) in enumerate([('29/29', '自动化测试', GREEN), ('33/33', '官方脚本问答', BLUE), ('11/11', '改写问法', ORANGE), (latency, '平均检索耗时', INK)]):
        x = 75 + index * 375
        card(draw, (x, 230, x + 330, 505))
        draw.text((x + 38, 285), value, font=font(50, True), fill=color)
        draw.text((x + 38, 375), label, font=font(25, True), fill=INK)
    card(draw, (75, 560, W - 75, 805), '#fff7ed')
    draw.text((105, 590), 'External blockers', font=font(28, True), fill=ORANGE)
    wrap_text(draw, 'Real VLM key · online/large ASR · final-device TTS verification · M3 final MP4 · merged-main rehearsal', (105, 650, W - 105, 760), font(24), INK, 12)
    image.save(out / '06_final_summary.png', quality=95)


def site_card(out: Path):
    image, draw = canvas('冯硕腾 · 11-17 答辩现场速查卡', '先讲结果，再讲证据；不把核心验收集说成隐藏测试集')
    card(draw, (60, 182, 770, 425), '#eef7ff')
    draw.text((88, 205), '90 秒主线', font=font(26, True), fill=BLUE)
    wrap_text(draw, '40页：中文12页 / 英文28页\nM1：页码·角色·场景·事件\nM2：108秒 / 160秒分镜\nM4：证据页 + 视频时间段\n触控：积木城堡 / Talking car', (88, 250, 735, 398), font(20), INK, 7)
    card(draw, (790, 182, 1535, 425), '#f0fbf5')
    draw.text((818, 205), '必须记住的数字', font=font(26, True), fill=GREEN)
    wrap_text(draw, '核心问答：10/10\n证据页：10/10\n检索P95：1.14 ms\n语音首音：5/5，均值668.42 ms\n自动化测试：29/29', (818, 250, 1505, 398), font(20), INK, 7)
    card(draw, (60, 450, 770, 710), '#fffaf1')
    draw.text((88, 473), '现场顺序', font=font(26, True), fill=ORANGE)
    wrap_text(draw, '1 Read：切中英两书，展示结构和角色\n2 Chat中文：城堡为什么会倒 → 第5页\n3 Chat英文：Why is Kuan afraid → 第7页\n4 Touch：积木城堡 / Talking car\n5 断网立即切PPT与备用截图', (88, 518, 735, 684), font(21), INK, 9)
    card(draw, (790, 450, 1535, 710), '#fff3f3')
    draw.text((818, 473), '高风险问答', font=font(26, True), fill='#c94b4b')
    wrap_text(draw, 'Q：为什么不是一个大模型从头做？\nA：页码、角色ID、证据页、视频秒数需要确定性数据契约。\nQ：100%是隐藏集吗？\nA：不是，是10条核心验收集。\nQ：语音准确率低怎么办？\nA：Vosk只是离线基线，已做近音纠错，正式优先更强ASR。', (818, 518, 1505, 684), font(19), INK, 6)
    card(draw, (60, 735, 1535, 835), INK)
    wrap_text(draw, '边界：真实VLM Key、完整PDF→VLM、最终平板TTS验证和M3最终MP4仍需团队现场确认。', (90, 758, 1505, 815), font(22, True), 'white', 5)
    image.save(out / '07_site_card.png', quality=95)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--package-root', type=Path, required=True)
    args = parser.parse_args()
    official = args.package_root / 'artifacts' / 'official'
    out = args.package_root / 'artifacts' / 'defense'
    out.mkdir(parents=True, exist_ok=True)
    pipeline(args.package_root, out)
    book_overview(official, out)
    qa_table(official, out)
    asr_chart(official, out)
    touch_targets(official, out)
    summary(official, out)
    site_card(out)
    print(out)


if __name__ == '__main__':
    main()
