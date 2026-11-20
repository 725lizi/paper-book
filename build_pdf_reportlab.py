# -*- coding: utf-8 -*-
"""把项目说明书 Markdown 用 reportlab 生成中文 PDF（剔除写作提示，含页码）。"""
import re
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_JUSTIFY, TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, Table, TableStyle,
    Preformatted, HRFlowable, KeepTogether,
)
from reportlab.pdfgen import canvas as _canvas

ROOT = Path(r"C:\Users\qq959\Projects\paper-book")
SRC = ROOT / "docs" / "项目说明书_框架.md"
OUT = ROOT / "项目说明书.pdf"
FONTS = r"C:\Windows\Fonts"

# ---------- 字体 ----------
pdfmetrics.registerFont(TTFont("YaHei", FONTS + r"\msyh.ttc", subfontIndex=0))
pdfmetrics.registerFont(TTFont("YaHei-Bold", FONTS + r"\msyhbd.ttc", subfontIndex=0))
pdfmetrics.registerFont(TTFont("NSimSun", FONTS + r"\simsun.ttc", subfontIndex=1))
pdfmetrics.registerFontFamily(
    "YaHei", normal="YaHei", bold="YaHei-Bold", italic="YaHei", boldItalic="YaHei-Bold"
)

# ---------- 样式 ----------
def ps(name, **kw):
    base = dict(fontName="YaHei", fontSize=10.5, leading=17, textColor=colors.HexColor("#1a1a1a"),
                spaceBefore=4, spaceAfter=4, alignment=TA_JUSTIFY, wordWrap="CJK")
    base.update(kw)
    return ParagraphStyle(name, **base)

S = {
    "h1": ps("h1", fontName="YaHei-Bold", fontSize=16, leading=22, textColor=colors.HexColor("#0f3d6e"),
             spaceBefore=10, spaceAfter=8, keepWithNext=True),
    "h2": ps("h2", fontName="YaHei-Bold", fontSize=13, leading=18, textColor=colors.HexColor("#134e8a"),
             spaceBefore=10, spaceAfter=5, keepWithNext=True),
    "h3": ps("h3", fontName="YaHei-Bold", fontSize=11.5, leading=16, textColor=colors.HexColor("#1d5b99"),
             spaceBefore=7, spaceAfter=3, keepWithNext=True),
    "body": ps("body"),
    "li": ps("li", spaceBefore=1.5, spaceAfter=1.5),
    "cell": ps("cell", fontSize=9, leading=13, alignment=TA_JUSTIFY, spaceBefore=1, spaceAfter=1),
    "cellh": ps("cellh", fontName="YaHei-Bold", fontSize=9.3, leading=13, textColor=colors.HexColor("#0f3d6e"),
                spaceBefore=1, spaceAfter=1),
    "code": ps("code", fontName="NSimSun", fontSize=8.4, leading=12, alignment=0, textColor=colors.HexColor("#222")),
}

# ---------- 行内格式 ----------
def inline(text):
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+?)`", r'<font name="NSimSun">\1</font>', text)
    return text

# ---------- 读取并剔除写作提示 ----------
lines = [ln for ln in SRC.read_text(encoding="utf-8").splitlines()
         if not ln.lstrip().startswith(">")]

story = []
i = 0
n = len(lines)

def split_table_row(r):
    r = r.strip()
    if r.startswith("|"):
        r = r[1:]
    if r.endswith("|"):
        r = r[:-1]
    return [c.strip() for c in r.split("|")]

while i < n:
    ln = lines[i]
    stripped = ln.strip()

    # 标题
    m = re.match(r"^(#{1,3})\s+(.*)$", stripped)
    if m:
        lvl = len(m.group(1))
        story.append(Paragraph(inline(m.group(2)), S[{1: "h1", 2: "h2", 3: "h3"}[lvl]]))
        i += 1
        continue

    # 水平线
    if stripped == "---":
        story.append(Spacer(1, 3))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#d0d7de"),
                                spaceBefore=2, spaceAfter=6))
        i += 1
        continue

    # 代码块
    if stripped.startswith("```"):
        i += 1
        buf = []
        while i < n and not lines[i].strip().startswith("```"):
            buf.append(lines[i].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
            i += 1
        i += 1
        story.append(Spacer(1, 3))
        pre = Preformatted("\n".join(buf), S["code"])
        code_tbl = Table([[pre]], colWidths=[A4[0] - 36 * mm])
        code_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f6f8")),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d8dee4")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ]))
        story.append(code_tbl)
        story.append(Spacer(1, 4))
        continue

    # 表格
    if "|" in ln and i + 1 < n and re.match(r"^\s*\|?[\s:\-|]+\|?\s*$", lines[i + 1]):
        header = split_table_row(ln)
        i += 2
        rows = []
        while i < n and "|" in lines[i] and lines[i].strip():
            rows.append(split_table_row(lines[i]))
            i += 1
        ncol = len(header)
        data = [[Paragraph(inline(h), S["cellh"]) for h in header]]
        for r in rows:
            r = (r + [""] * ncol)[:ncol]
            data.append([Paragraph(inline(c), S["cell"]) for c in r])
        # 列宽：首列偏窄，其余均分
        usable = A4[0] - 36 * mm
        if ncol == 2:
            widths = [usable * 0.28, usable * 0.72]
        else:
            widths = [usable / ncol] * ncol
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e3edf8")),
            ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#9db4cc")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f9fd")]),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(Spacer(1, 3))
        story.append(t)
        story.append(Spacer(1, 5))
        continue

    # 列表
    mlist = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", ln)
    if mlist:
        indent = len(mlist.group(1))
        level = indent // 2
        marker = mlist.group(2)
        if re.match(r"\d+\.", marker):
            bullet = marker
        else:
            bullet = "•" if level == 0 else "◦"
        st = ParagraphStyle("li_d", parent=S["li"], leftIndent=14 + level * 15,
                            bulletIndent=2 + level * 15)
        story.append(Paragraph(inline(mlist.group(3)), st, bulletText=bullet))
        i += 1
        continue

    # 普通段落（合并连续非空行）
    if stripped:
        buf = [stripped]
        i += 1
        while i < n and lines[i].strip() and not re.match(r"^(#{1,3}\s|[-*]\s|\d+\.\s|```|\|)", lines[i].strip()):
            buf.append(lines[i].strip())
            i += 1
        story.append(Paragraph(inline(" ".join(buf)), S["body"]))
        continue

    i += 1

# ---------- 页码 ----------
class NumberedCanvas(_canvas.Canvas):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for idx, state in enumerate(self._saved, start=1):
            self.__dict__.update(state)
            self.setFont("YaHei", 8)
            self.setFillColor(colors.HexColor("#888888"))
            self.drawCentredString(A4[0] / 2, 10 * mm, f"第 {idx} 页 / 共 {total} 页")
            _canvas.Canvas.showPage(self)
        _canvas.Canvas.save(self)

doc = BaseDocTemplate(
    str(OUT), pagesize=A4,
    leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
    title="项目说明书", author="灵犀一页",
)
frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="main")
doc.addPageTemplates([PageTemplate(id="p", frames=[frame])])
doc.build(story, canvasmaker=NumberedCanvas)
print("PDF saved:", OUT, OUT.stat().st_size, "bytes")
