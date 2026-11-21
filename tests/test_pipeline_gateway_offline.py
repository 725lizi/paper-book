"""pipeline 网关离线测试：用 TestClient 实发请求，验证 run/job/ask/tap。

大白话：不真的去跑需要视觉模型的完整链路，而是把“后台干活”替换成一个
立刻放入样例绘本数据的假执行，这样能离线、确定地验证每个 HTTP 接口：
上传、查进度、问答、触控，以及各种报错（不是 PDF、找不到任务、还没就绪）。

运行：pytest tests/test_pipeline_gateway_offline.py 或直接 python tests/test_pipeline_gateway_offline.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run_checks() -> list[str]:
    from fastapi.testclient import TestClient  # noqa: E402

    from backend.agents import InteractionAgent, PipelineState  # noqa: E402
    from backend.main import app  # noqa: E402
    from backend.routers import pipeline as pl  # noqa: E402

    def fake_book_state() -> dict:
        return {
            "schema_version": "m1.0",
            "pages": [
                {
                    "page_no": 1,
                    "text": {"raw": "下雨了"},
                    "visual_content": {
                        "summary": "小兔进森林",
                        "objects": ["红雨伞", "小蘑菇"],
                        "emotion": "好奇",
                    },
                    "scene": {"name": "雨天森林入口"},
                    "characters": [{"name": "小兔朵朵", "bbox": [1, 2, 3, 4]}],
                },
                {
                    "page_no": 2,
                    "text": {"raw": "一起躲雨"},
                    "visual_content": {
                        "summary": "分享雨伞",
                        "objects": ["大树"],
                        "emotion": "温暖",
                    },
                    "scene": {"name": "大树下"},
                    "characters": [{"name": "小松鼠", "bbox": [5, 6, 7, 8]}],
                },
            ],
        }

    def fake_background(state) -> None:
        state.book_state = fake_book_state()
        agent = InteractionAgent()
        agent.run(state)
        pl.store.bind_interaction(state.job_id, agent)

    # 替换后台执行，避免依赖真实视觉链路
    _orig_run_in_background = pl._run_in_background
    pl._run_in_background = fake_background

    client = TestClient(app)
    results: list[bool] = []
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        results.append(ok)
        if not ok:
            failures.append(name)
        print(("PASS" if ok else "FAIL") + " - " + name)

    try:
        # 非 PDF 应被拒绝
        r = client.post("/api/pipeline/run", files={"file": ("a.txt", b"x", "text/plain")})
        check("非 PDF 返回 400", r.status_code == 400)

        # 上传 PDF 启动
        r = client.post(
            "/api/pipeline/run",
            files={"file": ("book.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        check("上传 PDF 返回 200", r.status_code == 200)
        job_id = r.json().get("job_id")
        check("返回 job_id", bool(job_id))

        # 轮询直到就绪
        deadline = time.time() + 5
        state = None
        while time.time() < deadline:
            state = pl.store.get(job_id)
            if state and state.book_state:
                break
            time.sleep(0.05)
        check("后台任务就绪", bool(state and state.book_state))

        # 查 job 状态
        r = client.get(f"/api/pipeline/jobs/{job_id}")
        check("查询状态 200", r.status_code == 200 and r.json().get("job_id") == job_id)

        # 问答
        r = client.post(f"/api/pipeline/jobs/{job_id}/ask", json={"query": "小松鼠在做什么？"})
        check("ask 返回 200", r.status_code == 200)
        check("ask 命中证据页", 2 in r.json().get("evidence_pages", []))

        # 触控
        r = client.post(
            f"/api/pipeline/jobs/{job_id}/tap",
            json={"target": "小蘑菇", "page_no": 1},
        )
        check("tap 返回 200", r.status_code == 200 and r.json().get("kind") == "object")

        # 未知任务
        r = client.get("/api/pipeline/jobs/job_notexist")
        check("未知任务 404", r.status_code == 404)
        r = client.post("/api/pipeline/jobs/job_notexist/ask", json={"query": "x"})
        check("未知任务 ask 404", r.status_code == 404)

        # 未就绪任务 409
        not_ready = PipelineState(source_path="/tmp/x.pdf", work_dir="/tmp/job_nr",
                                  job_id="job_notready")
        pl.store.add(not_ready)
        r = client.post("/api/pipeline/jobs/job_notready/ask", json={"query": "x"})
        check("未就绪 ask 409", r.status_code == 409)
    finally:
        # 还原全局替换，避免影响同一进程里的其它测试
        pl._run_in_background = _orig_run_in_background

    return failures


def test_pipeline_gateway_offline():
    failures = run_checks()
    assert not failures, "未通过的检查：" + "；".join(failures)


if __name__ == "__main__":
    _failures = run_checks()
    print(("全部通过" if not _failures else f"{len(_failures)} 项失败：{_failures}"))
    raise SystemExit(1 if _failures else 0)
