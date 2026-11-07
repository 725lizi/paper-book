"""健康检查路由：提供 GET /health 供本地、容器与网关探活。"""
from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health", summary="健康检查")
async def health() -> dict[str, str]:
    """返回固定的健康状态，不触发任何模型调用。"""
    return {"status": "ok"}
