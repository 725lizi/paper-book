"""预选赛 6 本绘本：页面浏览、文字检索、高亮、问答（基于本地 OCR 结果）。

设计原则：
    1. 不依赖外部模型也能用：检索是确定性的关键词匹配，结果可复现；
    2. 需要更自然的回答时，再走 DeepSeek 润色（`.env` 里配了 Key 才启用）；
    3. 所有结果都带页码与文字框坐标，前端可直接画高亮；
    4. OCR 里的版权水印（“仅供…请勿外传”等）统一过滤，避免污染检索。

接口：
    GET  /api/prelim/books                   书目与页数
    GET  /api/prelim/page/{book}/{page_no}   页面图
    POST /api/prelim/search                  {"book","query","page_no?","limit?"}
    POST /api/prelim/ask                     {"book","question","page_no?"}
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
PRELIM_DIR = PACKAGE_ROOT / '人工智能-冯硕腾' / 'artifacts' / 'prelim'
WATERMARK = re.compile(r'仅供|请勿|外传|学而思内容|大阅读|赛题参赛|大赛|阅读树|出版物|ISBN')

router = APIRouter()


class SearchIn(BaseModel):
    book: str = Field(..., min_length=1, max_length=60)
    query: str = Field(..., min_length=1, max_length=120)
    page_no: int | None = None
    limit: int = Field(default=8, ge=1, le=50)


class AskIn(BaseModel):
    book: str = Field(..., min_length=1, max_length=60)
    question: str = Field(..., min_length=1, max_length=200)
    page_no: int | None = None


def _book_dir(book: str) -> Path:
    path = PRELIM_DIR / book
    if not path.is_dir():
        raise HTTPException(status_code=404, detail=f'绘本不存在：{book}')
    return path


def _load_ocr(book: str) -> dict[str, Any]:
    path = _book_dir(book) / 'ocr.json'
    if not path.is_file():
        raise HTTPException(status_code=503, detail=f'{book} 还没有 OCR 结果，先跑 scripts/ocr_prelim_books.py')
    return json.loads(path.read_text(encoding='utf-8'))


def _clean_lines(page: dict[str, Any]) -> list[dict[str, Any]]:
    lines = []
    for line in page.get('lines') or []:
        text = str(line.get('text') or '').strip()
        if not text or WATERMARK.search(text):
            continue
        if not line.get('bbox'):
            continue
        lines.append(line)
    return lines


def _normalize(text: str) -> str:
    return re.sub(r'[\s，。！？、；：“”‘’()（）,.!?;:\'"-]', '', text).lower()


def _score(query: str, text: str) -> float:
    """先精确包含，再按字覆盖率打分（对 OCR 断字更宽容）。"""
    q = _normalize(query)
    t = _normalize(text)
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    chars = set(q)
    hit = sum(1 for char in chars if char in t)
    return hit / len(chars)


@router.get('/prelim/books', summary='预选赛绘本清单')
async def prelim_books() -> dict[str, Any]:
    books = []
    for path in sorted(PRELIM_DIR.iterdir()) if PRELIM_DIR.is_dir() else []:
        if not path.is_dir():
            continue
        pages = len(list(path.glob('page_*.png')))
        ocr = path / 'ocr.json'
        books.append(
            {
                'book': path.name,
                'pages': pages,
                'ocr_ready': ocr.is_file(),
            }
        )
    return {'books': books}


@router.get('/prelim/page/{book}/{page_no}', summary='预选赛绘本页面图')
async def prelim_page(book: str, page_no: int) -> FileResponse:
    book_dir = _book_dir(book)
    matches = sorted(book_dir.glob(f'page_{page_no:02d}.png')) or sorted(book_dir.glob(f'page_{page_no}.png'))
    if not matches:
        raise HTTPException(status_code=404, detail=f'{book} 没有第 {page_no} 页')
    return FileResponse(matches[0])


@router.post('/prelim/search', summary='页内文字检索（返回页码 + 文字框，可直接高亮）')
async def prelim_search(payload: SearchIn) -> dict[str, Any]:
    data = _load_ocr(payload.book)
    hits: list[dict[str, Any]] = []
    for page in data.get('pages') or []:
        page_no = int(page.get('page') or 0)
        if payload.page_no and page_no != payload.page_no:
            continue
        for line in _clean_lines(page):
            score = _score(payload.query, line['text'])
            if score <= 0:
                continue
            hits.append(
                {
                    'page': page_no,
                    'text': line['text'],
                    'bbox': [round(float(value), 1) for value in line['bbox']],
                    'score': round(score, 3),
                }
            )
    hits.sort(key=lambda item: (-item['score'], item['page']))
    hits = hits[: payload.limit]
    return {
        'book': payload.book,
        'query': payload.query,
        'found': bool(hits),
        'hits': hits,
        'highlight': hits[0] if hits and hits[0]['score'] >= 0.9 else None,
    }


@router.post('/prelim/ask', summary='绘本文字问答（OCR 检索 + 可选 DeepSeek 润色）')
async def prelim_ask(payload: AskIn) -> dict[str, Any]:
    data = _load_ocr(payload.book)
    best: list[tuple[float, int, str]] = []
    for page in data.get('pages') or []:
        page_no = int(page.get('page') or 0)
        for line in _clean_lines(page):
            score = _score(payload.question, line['text'])
            best.append((score, page_no, line['text']))
    best.sort(key=lambda item: (-item[0], item[1]))
    evidence = [{'page': page, 'text': text} for score, page, text in best[:5] if score > 0.15]

    pages_text = _pages_text(data)
    llm = _llm_answer(payload.book, payload.question, pages_text, data)
    if llm:
        return {
            'book': payload.book,
            'question': payload.question,
            'answer': llm['answer'],
            'evidence': llm.get('evidence') or evidence,
            'mode': 'llm',
            'note': '答案由大模型依据绘本 OCR 原文生成，evidence 为引用的页码原文',
        }

    # 汇成一句可读答案：取最相关的两三行原文
    answer = ''
    if evidence:
        pieces: list[str] = []
        for item in evidence[:3]:
            if item['text'] not in pieces:
                pieces.append(item['text'])
        answer = '；'.join(pieces)
    return {
        'book': payload.book,
        'question': payload.question,
        'answer': answer,
        'evidence': evidence,
        'mode': 'ocr_retrieval',
        'note': '未调用大模型：答案来自绘本原文的 OCR 检索，可复现；需要更自然的口吻可开启云模型润色',
    }


def _pages_text(data: dict[str, Any]) -> str:
    """把每页 OCR 文字拼成“第 N 页：...”的上下文，供大模型阅读。"""
    chunks: list[str] = []
    for page in data.get('pages') or []:
        page_no = int(page.get('page') or 0)
        texts = [line['text'] for line in _clean_lines(page)]
        if texts:
            chunks.append(f'第{page_no}页：' + ' '.join(texts))
    return '\n'.join(chunks)[:12000]


def _llm_answer(
    book: str, question: str, pages_text: str, data: dict[str, Any]
) -> dict[str, Any] | None:
    """用 DeepSeek 依据绘本原文作答；没配 Key 或调用失败就返回 None（退回检索）。"""
    import os

    pages_map: dict[int, list[str]] = {}
    for page in data.get('pages') or []:
        page_no = int(page.get('page') or 0)
        pages_map[page_no] = [line['text'] for line in _clean_lines(page)]

    api_key = ''
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass
    api_key = os.getenv('DEEPSEEK_API_KEY', '').strip()
    if not api_key or not pages_text:
        return None
    model = os.getenv('DEEPSEEK_MODEL', 'deepseek-chat').strip() or 'deepseek-chat'
    import requests

    system_prompt = (
        '你是儿童绘本阅读助手。只依据给出的绘本文字回答，不要编造。'
        '用提问所用的语言回答，一句话，不超过 40 字；同时给出依据页码。'
        '严格输出 JSON：{"answer": "...", "pages": [页码...]}'
    )
    user_prompt = f'绘本《{book}》的文字：\n{pages_text}\n\n问题：{question}'
    try:
        response = requests.post(
            'https://api.deepseek.com/chat/completions',
            headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
            json={
                'model': model,
                'temperature': 0.2,
                'max_tokens': 200,
                'response_format': {'type': 'json_object'},
                'messages': [
                    {'role': 'system', 'content': system_prompt},
                    {'role': 'user', 'content': user_prompt},
                ],
            },
            timeout=25,
        )
        response.raise_for_status()
        content = response.json()['choices'][0]['message']['content']
        parsed = json.loads(content)
        answer = str(parsed.get('answer') or '').strip()
        if not answer:
            return None
        pages = [int(item) for item in (parsed.get('pages') or []) if str(item).isdigit()]
        evidence = []
        for page_no in pages[:3]:
            for page in pages_map.get(page_no, [])[:2]:
                evidence.append({'page': page_no, 'text': page})
        return {'answer': answer, 'evidence': evidence, 'pages': pages}
    except Exception:
        return None