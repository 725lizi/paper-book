"""FastAPI 应用入口：创建应用、配置 CORS、挂载健康检查与聊天路由。"""
from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routers import chat_router, health_router, pipeline_router
from .routers.latency import router as latency_router
from .routers.m1_demo import router as m1_demo_router
from .routers.m4_demo import router as m4_demo_router
from .routers.m2_demo import router as m2_demo_router
from .routers.prelim import router as prelim_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# 本地联调常用端口：Vite(5173/5174)、CRA(3000)、Vite Preview(4173)、
# 后端自身(8010)、常见代理/静态服务(8080)。新增前端端口时在此追加即可。
ALLOWED_ORIGINS = [
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1")
    for port in (3000, 4173, 5173, 5174, 8010, 8080)
]

app = FastAPI(
    title="纸书智伴 API",
    description="纸质绘本多模态智能伴读系统后端（脚手架）",
    version="0.1.0",
)

# allow_credentials=True 时不能使用通配符 "*"，因此显式列出本地来源。
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 健康检查保持在根路径 /health（容器探针、负载均衡的通用约定），
# 业务接口统一挂到 /api 前缀下，后续新增路由只需在 routers/ 里加文件。
app.include_router(health_router)
app.include_router(m1_demo_router, prefix='/api')
app.include_router(m4_demo_router, prefix='/api')
app.include_router(m2_demo_router, prefix='/api')
app.include_router(prelim_router, prefix='/api')
app.include_router(latency_router, prefix='/api')
app.include_router(chat_router, prefix="/api")
app.include_router(pipeline_router, prefix="/api")

logger.info(
    "FastAPI 应用已创建：health=/health，chat=/api/chat，stream=/api/chat/stream，"
    "latency=/api/latency/spans|summary，pipeline=/api/pipeline"
)


if __name__ == "__main__":
    # 方便在项目根目录直接执行 `python -m backend.main` 启动。
    import uvicorn

    uvicorn.run("backend.main:app", host="0.0.0.0", port=8010, reload=False)
