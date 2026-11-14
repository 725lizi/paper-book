"""校赛演示后端：启动时把已 ingest 的两本真实书预注册成现成 job。

和正式后端的区别：正式流程要先上传 PDF、现场跑视觉模型（慢、依赖网络）；
这个入口启动时直接读 artifacts/m1_two_books 里已经理解好的两本书，注册成
固定 job_id（demo_zh / demo_en），前端在触控页输入编号即可问答，跳过视觉模型。
不改动任何主链路代码，复用 backend.main 的完整 app。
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

BOOKS = [
    (
        "demo_zh",
        ROOT / "artifacts/m1_two_books/book_296d7b2327/m1_book_state.json",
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
        print(f"[demo] 预加载 {job_id}：{len(book_state.get('pages', []))} 页，可直接问答")


if __name__ == "__main__":
    preload()
    uvicorn.run(app, host="127.0.0.1", port=8010, log_level="info")
