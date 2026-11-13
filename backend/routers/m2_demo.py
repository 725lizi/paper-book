'''M2故事与分镜演示路由。'''
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException


router = APIRouter(tags=['m2-demo'])
REPO_ROOT = Path(__file__).resolve().parents[2]
STORY_PATH = REPO_ROOT / '人工智能-冯硕腾' / 'artifacts' / 'm2' / 'story_package.json'


@router.get('/m2/demo', summary='M2故事与分镜演示数据')
async def m2_demo() -> dict[str, Any]:
    if not STORY_PATH.exists():
        raise HTTPException(status_code=503, detail='M2故事分镜产物不存在')
    return json.loads(STORY_PATH.read_text(encoding='utf-8'))
