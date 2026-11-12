"""生成流水线路由：上传绘本启动整条 Agent 链路，并查询任务进度。

大白话：前端把绘本 PDF 发到这里，后端立刻返回一个任务编号并在后台
让编排器带着各 Agent 干活；前端再拿这个编号随时来问"跑到哪一步了、
花了多久、有没有报错"，不用一直卡在一个请求上干等。
"""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile, status

from backend.agents import Orchestrator, PipelineState

router = APIRouter(tags=["pipeline"])

# 所有流水线任务的产物根目录（项目根/artifacts/pipeline_jobs）
PROJECT_ROOT = Path(__file__).resolve().parents[2]
JOBS_ROOT = PROJECT_ROOT / "artifacts" / "pipeline_jobs"


class JobStore:
    """内存任务表：job_id -> 状态对象。后台线程写、查询接口读，加锁保护。"""

    def __init__(self) -> None:
        self._jobs: dict[str, PipelineState] = {}
        self._lock = threading.Lock()

    def add(self, state: PipelineState) -> None:
        with self._lock:
            self._jobs[state.job_id] = state

    def get(self, job_id: str) -> PipelineState | None:
        with self._lock:
            return self._jobs.get(job_id)


store = JobStore()


def _run_in_background(state: PipelineState) -> None:
    """后台线程执行编排；异常已在编排器内写进状态，这里只需兜底不使线程崩。"""
    try:
        Orchestrator.default().run(state)
    except Exception:  # noqa: BLE001 - 失败信息已落到 state.error
        pass


@router.post("/pipeline/run", summary="上传绘本启动生成流水线")
async def run_pipeline(file: UploadFile = File(..., description="绘本 PDF")) -> dict:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持 PDF 绘本输入",
        )

    # 用 job_id 隔离每个任务的产物目录，先建目录再保存 PDF
    job_id = f"job_{uuid.uuid4().hex[:12]}"
    job_dir = JOBS_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    pdf_path = job_dir / file.filename
    pdf_path.write_bytes(await file.read())

    state = PipelineState(source_path=str(pdf_path), work_dir=str(job_dir), job_id=job_id)
    store.add(state)

    thread = threading.Thread(target=_run_in_background, args=(state,), daemon=True)
    thread.start()

    return {
        "job_id": state.job_id,
        "status": state.status,
        "query_url": f"/api/pipeline/jobs/{state.job_id}",
    }


@router.get("/pipeline/jobs/{job_id}", summary="查询任务状态与埋点")
async def get_job(job_id: str) -> dict:
    state = store.get(job_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"找不到任务：{job_id}",
        )
    return state.to_dict()
