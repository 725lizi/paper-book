# -*- coding: utf-8 -*-
"""把项目说明书 Markdown 转成带打印样式的 HTML（剔除写作提示引用块）。"""
from pathlib import Path
import markdown

ROOT = Path(r"C:\Users\qq959\Projects\paper-book")
SRC = ROOT / "docs" / "项目说明书_框架.md"
OUT_HTML = Path(r"C:\Users\qq959\AppData\Local\Temp\项目说明书.html")

raw_lines = SRC.read_text(encoding="utf-8").splitlines()
# 剔除写作提示引用块（以 > 开头的行），保留正文
clean_lines = [ln for ln in raw_lines if not ln.lstrip().startswith(">")]
clean_md = "\n".join(clean_lines)

body_html = markdown.markdown(
    clean_md,
    extensions=["tables", "fenced_code", "sane_lists", "toc"],
    output_format="html5",
)

CSS = """
@page { size: A4; margin: 20mm 18mm 18mm 18mm; }
* { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0;
  font-family: "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "Source Han Sans SC", sans-serif;
  color: #1a1a1a; font-size: 10.5pt; line-height: 1.7;
}
h1 {
  font-size: 17pt; color: #0f3d6e; margin: 0 0 10pt;
  padding-bottom: 5pt; border-bottom: 2px solid #0f3d6e;
  page-break-before: always; page-break-after: avoid;
}
h1:first-child { page-break-before: avoid; }
h2 {
  font-size: 13.5pt; color: #134e8a; margin: 14pt 0 6pt;
  page-break-after: avoid;
}
h3 { font-size: 11.5pt; color: #1d5b99; margin: 10pt 0 4pt; page-break-after: avoid; }
p { margin: 5pt 0; text-align: justify; }
ul, ol { margin: 5pt 0; padding-left: 22pt; }
li { margin: 2.5pt 0; }
strong { color: #0c2f54; }
hr { border: none; border-top: 1px solid #d0d7de; margin: 12pt 0; }
table {
  width: 100%; border-collapse: collapse; margin: 8pt 0;
  font-size: 9.3pt; page-break-inside: auto;
}
thead { display: table-header-group; }
tr { page-break-inside: avoid; }
th, td {
  border: 1px solid #9db4cc; padding: 5pt 7pt; text-align: left;
  vertical-align: top; word-break: break-word;
}
th { background: #e3edf8; color: #0f3d6e; font-weight: 700; }
tbody tr:nth-child(even) { background: #f6f9fd; }
pre {
  background: #f4f6f8; border: 1px solid #d8dee4; border-radius: 4px;
  padding: 9pt 11pt; font-family: "Cascadia Code", "Consolas", "Courier New", monospace;
  font-size: 8.6pt; line-height: 1.45; white-space: pre; overflow-wrap: normal;
  page-break-inside: avoid;
}
code {
  font-family: "Cascadia Code", "Consolas", monospace;
  background: #f0f3f6; padding: 1pt 4pt; border-radius: 3px; font-size: 9pt;
}
pre code { background: none; padding: 0; }
blockquote { margin: 6pt 0; padding: 6pt 10pt; border-left: 3px solid #b6c6d8; background: #f7f9fc; }
a { color: #134e8a; text-decoration: none; }
"""

html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>项目说明书</title>
<style>{CSS}</style>
</head>
<body>
{body_html}
</body>
</html>
"""

OUT_HTML.write_text(html_doc, encoding="utf-8")
print("HTML written:", OUT_HTML, OUT_HTML.stat().st_size, "bytes")
print("body elements approx:", body_html.count("<h1"), "h1,", body_html.count("<table"), "tables")
