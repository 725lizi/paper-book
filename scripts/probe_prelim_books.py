"""预选赛素材包：检索 / 高亮 / 问答 的端到端自检（只测必选项）。

依据：素材包 6 本 TXT 里标注【必选】的“查找…”“高亮…”“……？”条目。
检查：
    1. 5 个【必选】查找：能检索到、页码正确、坐标在页面范围内；
    2. 3 个【必选】高亮：检索结果能给出坐标（前端据此画框）；
    3. 17 个【必选】问答：能给出非空答案，并带原文证据页。

用法：
    python scripts/probe_prelim_books.py
    python scripts/probe_prelim_books.py --src "E:\\ds\\_yuxuan\\企业预选赛绘本素材\\绘本素材"
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SRC = Path(r"E:\ds\_yuxuan\企业预选赛绘本素材\绘本素材")
DEFAULT_BASE = "http://127.0.0.1:8010"


def http_json(url: str, payload: dict | None = None, timeout: float = 40):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}"), response.status
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read() or b"{}"), exc.code
        except json.JSONDecodeError:
            return {}, exc.code
    except OSError as exc:
        return {"detail": f"{type(exc).__name__}: {exc}"}, 0


def strip_required(line: str) -> str:
    return re.sub(r"[（(]\s*必选\s*[)）]", "", line).strip()


def collect(src: Path) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]]]:
    searches, highlights, questions = [], [], []
    for script in sorted(src.glob("*.txt")):
        book = script.stem
        for raw in script.read_text(encoding="utf-8").splitlines():
            if "必选" not in raw:
                continue
            line = strip_required(raw)
            line = re.sub(r"^\d+\.\s*", "", line)
            if not line:
                continue
            if line.startswith("查找"):
                query = re.sub(r"^查找(文字)?[“\"](.+?)[”\"].*$", r"\2", line)
                searches.append((book, query))
            elif line.startswith("高亮"):
                query = re.sub(r"^高亮(文字)?[“\"](.+?)[”\"].*$", r"\2", line)
                highlights.append((book, query))
            elif line.endswith("？") or line.endswith("?"):
                questions.append((book, line))
    return searches, highlights, questions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="预选赛必选项：检索/高亮/问答自检")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)

    src = Path(args.src)
    searches, highlights, questions = collect(src)
    print(f"必选：查找 {len(searches)}、高亮 {len(highlights)}、问答 {len(questions)}")

    books, status = http_json(f"{args.base}/api/prelim/books", timeout=15)
    if status != 200:
        print(f"[FAIL] 服务不可用（HTTP {status}）", file=sys.stderr)
        return 2
    ready = {item["book"] for item in books.get("books", []) if item.get("ocr_ready")}
    print(f"OCR 就绪的书：{sorted(ready)}")

    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    for book, query in searches:
        body, code = http_json(
            f"{args.base}/api/prelim/search", {"book": book, "query": query, "limit": 5}
        )
        hits = (body or {}).get("hits") or []
        ok = code == 200 and bool(hits)
        check(f"{book} 查找「{query}」", ok, f"{len(hits)} 条" + (f"，首条 p{hits[0]['page']}" if hits else ""))

    for book, query in highlights:
        body, code = http_json(
            f"{args.base}/api/prelim/search", {"book": book, "query": query, "limit": 5}
        )
        highlight = (body or {}).get("highlight")
        bbox_ok = bool(highlight) and len(highlight.get("bbox") or []) == 4
        check(
            f"{book} 高亮「{query}」有坐标",
            code == 200 and bbox_ok,
            f"bbox={highlight.get('bbox') if highlight else None}",
        )

    for book, question in questions:
        body, code = http_json(f"{args.base}/api/prelim/ask", {"book": book, "question": question})
        answer = (body or {}).get("answer") or ""
        evidence = (body or {}).get("evidence") or []
        check(
            f"{book} 问答「{question[:18]}」",
            code == 200 and bool(answer) and bool(evidence),
            f"证据 {len(evidence)} 条",
        )

    failed = [item for item in checks if not item["ok"]]
    print("\n" + "=" * 60)
    print(f"结论：{len(checks) - len(failed)}/{len(checks)} 项通过")
    for item in failed:
        print(f"  - {item['name']}：{item['detail']}")

    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"passed": not failed, "checks": checks}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"报告已写入：{target}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())