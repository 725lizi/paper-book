"""校赛演示后端：一个进程、一个端口，同时提供 API 和构建好的前端页面。

和正式后端的区别：
- 正式流程要先上传 PDF、现场跑视觉模型（慢、依赖网络）；
- 这个入口启动时直接读 artifacts 里已经理解好的书，注册成固定 job_id
  （demo_zh / demo_en），前端在触控页输入编号即可问答，跳过视觉模型。

另外两件事：
1. 启动前做资产检查，缺文件时把完整路径打出来，而不是启动后才 500；
2. 如果 frontend/dist 已构建，就用同一个端口把页面托管出去（同源、无 Node 依赖）。

不改动任何主链路代码，复用 backend.main 的完整 app。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DIST = ROOT / "frontend" / "dist"
FENG_ARTIFACTS = ROOT / "人工智能-冯硕腾" / "artifacts"

#: 起服务必须存在的资产（缺了 M4 问答直接不可用）
REQUIRED_ASSETS = [
    FENG_ARTIFACTS / "structured" / "story_state.json",
    FENG_ARTIFACTS / "m1" / "sample_book.json",
    FENG_ARTIFACTS / "samples" / "manifest.json",
    FENG_ARTIFACTS / "samples" / "page_01.png",
]

#: 可选：两本真实书的预加载（缺了只是少了 demo_zh / demo_en 两个编号）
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

#: 可选：Vosk 中文模型（缺了语音输入不可用，文字问答/触控照常）
VOSK_MODEL = FENG_ARTIFACTS.parent / "models" / "vosk-model-small-cn-0.22"


def check_assets() -> list[Path]:
    """返回必需资产里缺失的路径（空列表表示齐全）。"""
    return [path for path in REQUIRED_ASSETS if not path.exists()]


def preload() -> None:
    """预加载可选的真实书；缺哪本跳过哪本，不影响样书问答。"""
    from backend.agents.context import PipelineState
    from backend.agents.interaction import InteractionAgent
    from backend.routers.pipeline import store

    for job_id, state_file, pdf in BOOKS:
        if not state_file.exists() or not pdf.exists():
            print(f"[demo] 跳过 {job_id}：缺少 {state_file.relative_to(ROOT)} 或 {pdf.relative_to(ROOT)}")
            continue
        try:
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
        except Exception as exc:  # 单本书坏了也不能拖垮整场演示
            print(f"[demo] 预加载 {job_id} 失败：{type(exc).__name__}: {exc}")


def warm_voice() -> None:
    """后台预热语音：把模型加载和识别器初始化挪到“用户说话之前”。

    不做这一步的话，每个新会话的头几片解码会花 0.4~1.8 秒，直接把
    “话音结束→首音”的 2 秒预算吃掉一大半。
    """
    if not VOSK_MODEL.exists():
        return
    try:
        from backend.voice import asr as asr_tools
        from backend.voice import asr_stream

        started = time.perf_counter()
        asr_tools.warm_up()
        recognizer_ms = asr_stream.warm_up()
        print(
            f"[demo] 语音模型预热完成：总 {round((time.perf_counter() - started) * 1000)}ms，"
            f"识别器 {recognizer_ms}ms"
        )
    except Exception as exc:  # 预热失败不影响启动，只是首句会慢
        print(f"[demo] 语音预热失败（不影响启动）：{type(exc).__name__}: {exc}", file=sys.stderr)


def mount_frontend(app) -> bool:
    """把 frontend/dist 挂到同一端口；返回是否挂载成功。"""
    index = DIST / "index.html"
    if not index.exists():
        return False

    from fastapi.responses import FileResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    assets = DIST / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="frontend-assets")

    dist_root = DIST.resolve()
    version_file = DIST / "version.json"

    @app.get("/api/version", include_in_schema=False)
    async def app_version():
        """当前托管的前端构建版本；页面用它判断自己是不是旧标签页。"""
        try:
            return JSONResponse(json.loads(version_file.read_text(encoding="utf-8")))
        except Exception:
            return JSONResponse({"version": "unknown", "built_at": None})

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        # 静态文件优先，其余路径（/read、/chat、/touch…）都回 index.html，
        # 交给 react-router 处理，避免刷新页面 404。
        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_file() and dist_root in candidate.parents:
                return FileResponse(candidate)
        # index.html 必须禁缓存：否则浏览器会拿旧页面配新后端，出现“改了代码却没生效”
        return FileResponse(index, headers={"Cache-Control": "no-store, must-revalidate"})

    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="校赛现场演示后端")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，现场保持 127.0.0.1（麦克风需要安全上下文）")
    parser.add_argument("--port", type=int, default=8010, help="监听端口，默认 8010")
    parser.add_argument("--no-preload", action="store_true", help="不预加载可选真实书")
    args = parser.parse_args()

    missing = check_assets()
    if missing:
        print("[demo] 资产检查未通过，缺少以下文件：", file=sys.stderr)
        for path in missing:
            print(f"  - {path}", file=sys.stderr)
        print("[demo] 请按 docs/25日交付_单机启动与延迟口径.md 补齐资产后再启动。", file=sys.stderr)
        return 2

    try:
        import uvicorn  # noqa: F401
        from backend.main import app
    except Exception as exc:
        print(f"[demo] 后端依赖导入失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("[demo] 请先安装依赖：pip install -r backend/requirements.txt -r 人工智能-冯硕腾/requirements.txt", file=sys.stderr)
        return 2

    if not args.no_preload:
        try:
            preload()
        except Exception as exc:
            print(f"[demo] 预加载阶段异常（继续启动）：{type(exc).__name__}: {exc}", file=sys.stderr)

    if VOSK_MODEL.exists():
        print(f"[demo] 语音识别模型就绪：{VOSK_MODEL.relative_to(ROOT)}")
        threading.Thread(target=warm_voice, name="warm-voice", daemon=True).start()
    else:
        print(f"[demo] 语音识别模型缺失（{VOSK_MODEL.relative_to(ROOT)}）：语音输入不可用，文字问答/触控照常", file=sys.stderr)

    if mount_frontend(app):
        print(f"[demo] 前端已托管：{DIST}")
    else:
        print(f"[demo] 未找到 {DIST / 'index.html'}，只提供接口；先执行 npm --prefix frontend run build")

    url = f"http://{args.host}:{args.port}"
    print(f"[demo] 启动完成：{url}（触控页任务编号填 demo_zh / demo_en）")
    print("[demo] 延迟统计：/api/latency/summary ；日志目录 logs/")

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
