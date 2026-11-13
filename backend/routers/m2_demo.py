'''M2故事与分镜演示路由。'''
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query


router = APIRouter(tags=['m2-demo'])
REPO_ROOT = Path(__file__).resolve().parents[2]
STORY_PATH = REPO_ROOT / '人工智能-冯硕腾' / 'artifacts' / 'm2' / 'story_package.json'
EN_STORY_PATH = REPO_ROOT / '人工智能-冯硕腾' / 'artifacts' / 'bilingual' / 'en_m2' / 'story_package.json'


@router.get('/m2/demo', summary='M2故事与分镜演示数据')
async def m2_demo(book_id: str = Query('zh', pattern='^(zh|en)$')) -> dict[str, Any]:
    path = STORY_PATH if book_id == 'zh' else EN_STORY_PATH
    if not path.exists():
        raise HTTPException(status_code=503, detail='M2故事分镜产物不存在')
    return json.loads(path.read_text(encoding='utf-8'))
