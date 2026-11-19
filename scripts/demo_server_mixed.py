"""校赛演示后端（混合方案）：中文用重新 ingest 的新产物，英文用旧产物。

为什么这样配：
- 中文新产物角色名正确（小满/花花/黄米团），演示 6 问已验证全部命中；
- 英文新产物的开场问 Which film 会误选到影院场景页（已知 Q05，校赛后再修），
  所以英文继续用旧产物，完整 36 问在当前代码下仍是 36/36，保证现场零失误。

和原 demo_server.py 一样：不改动主链路代码，复用 backend.main 的完整 app，
启动时把两本书预注册成固定 job_id（demo_zh / demo_en），跳过现场视觉模型。
原 demo_server.py 保留，需要回退时直接运行它即可。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from backend.agents.context import PipelineState  # noqa: E402
from backend.agents.interaction import InteractionAgent  # noqa: E402
from backend.main import app  # noqa: E402
from backend.routers.pipeline import store  # noqa: E402

# (job_id, book_state 路径, 对应 PDF)
BOOKS = [
    (
        "demo_zh",
        ROOT / "artifacts/m1_reingest/book_296d7b2327/m1_book_state.json",
        ROOT / "data/selected_books/一起搭积木吧.pdf",
    ),
    (
        "demo_en",
        ROOT / "artifacts/m1_two_books/book_f5099e8eec/m1_book_state.json",
        ROOT / "data/selected_books/Going to the Cinema.pdf",
    ),
]


def preload() -> None:
    for job_id, state_file, pdf in BOOKS:
        book_state = json.loads(state_file.read_text(encoding="utf-8"))
        work_dir = ROOT / "artifacts" / "live_demo" / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        state = PipelineState(
            source_path=str(pdf),
            work_dir=str(work_dir),
            job_id=job_id,
            book_state=book_state,
            status="success",
        )
        agent = InteractionAgent()
        agent.run(state)
        store.add(state)
        store.bind_interaction(job_id, agent)
        print(f"[demo-mixed] 预加载 {job_id}：{len(book_state.get('pages', []))} 页，可直接问答")


if __name__ == "__main__":
    preload()
    uvicorn.run(app, host="127.0.0.1", port=8010, log_level="info")
