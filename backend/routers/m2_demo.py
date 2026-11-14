'''M2故事与分镜演示路由。'''
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query


router = APIRouter(tags=['m2-demo'])
REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = REPO_ROOT / '人工智能-冯硕腾'
STORY_PATHS = {
    'zh': PACKAGE_ROOT / 'artifacts' / 'm2' / 'story_package.json',
    'en': PACKAGE_ROOT / 'artifacts' / 'bilingual' / 'en_m2' / 'story_package.json',
    'official_zh': PACKAGE_ROOT / 'artifacts' / 'official' / 'zh' / 'm2' / 'story_package.json',
    'official_en': PACKAGE_ROOT / 'artifacts' / 'official' / 'en' / 'm2' / 'story_package.json',
}


@router.get('/m2/demo', summary='M2故事与分镜演示数据')
async def m2_demo(book_id: str = Query('zh', pattern='^(zh|en|official_zh|official_en)$')) -> dict[str, Any]:
    path = STORY_PATHS[book_id]
    if not path.exists():
        raise HTTPException(status_code=503, detail='M2故事分镜产物不存在')
    return json.loads(path.read_text(encoding='utf-8'))
