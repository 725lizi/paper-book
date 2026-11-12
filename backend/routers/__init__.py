"""路由包：聚合各业务域的 APIRouter，便于 main.py 统一挂载。"""
from .chat import router as chat_router
from .health import router as health_router
from .pipeline import router as pipeline_router

__all__ = ["chat_router", "health_router", "pipeline_router"]
