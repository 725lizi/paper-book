"""集成测试：用 M1 manifest 真值跑完整四 Agent 链路。

M1 合并进主仓库后，无需任何环境变量即可自动运行；合并前可通过环境变量
指向 M1 源码与样例 manifest 来跑：
  M1_SRC_PATH=<m1 src> M1_MANIFEST_PATH=<manifest.json> python tests/test_pipeline_integration_manifest.py
若 M1 不可用且未配置环境变量，则整体跳过（不计失败）。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_m1() -> bool:
    try:
        import ai_book_engine.m1  # noqa: F401
        return True
    except ImportError:
        src = os.environ.get("M1_SRC_PATH")
        if src and Path(src).exists():
            sys.path.insert(0, src)
            try:
                import ai_book_engine.m1  # noqa: F401
                return True
            except ImportError:
                return False
        return False


def main() -> int:
    if not _ensure_m1():
        print("SKIP - M1 不可用（设置 M1_SRC_PATH/M1_MANIFEST_PATH 后可跑）")
        return 0
    manifest = os.environ.get("M1_MANIFEST_PATH")
    if not manifest or not Path(manifest).exists():
        print("SKIP - 未配置有效的 M1_MANIFEST_PATH")
        return 0

    # M1 的 model_gateway 会把它自己的仓库根插到 sys.path 最前；在“M1 worktree +
    # 独立编排工作区”联调时，这会让旧 backend 抢先被解析。这里把正确的仓库根重新
    # 提到最前。M1 合并进同一仓库后两个根重合，此处理仍然安全。
    sys.path.insert(0, str(REPO_ROOT))
    from backend.agents import (  # noqa: E402
        InteractionAgent,
        Orchestrator,
        StoryAgent,
        UnderstandAgent,
        VideoAgent,
        new_state,
    )

    work = Path(tempfile.mkdtemp(prefix="m1-integration-"))
    state = new_state(work / "book.pdf", work / "job")
    agents = [
        UnderstandAgent(manifest_path=manifest),
        StoryAgent(use_llm=False),
        VideoAgent(use_real=False),
        InteractionAgent(),
    ]
    Orchestrator(agents).run(state)

    results: list[bool] = []

    def check(name: str, ok: bool) -> None:
        results.append(ok)
        print(("PASS" if ok else "FAIL") + " - " + name)

    check("理解产出 m1.0", state.book_state.get("schema_version") == "m1.0")
    check("理解无校验错误", state.book_state["quality"]["validation_errors"] == [])
    check("分镜数=页数", len(state.shots) == len(state.book_state["pages"]))
    check("视频桩资产数=分镜数",
          sum(1 for a in state.assets if a["kind"] == "video_clip") == len(state.shots))
    check("交互服务就绪",
          any(a.get("kind") == "service" and a.get("status") == "ready" for a in state.assets))
    check("四环节全成功", all(r.status == "success" for r in state.timeline))
    check("整体 success", state.status == "success")
    first_object = state.book_state["pages"][0]["visual_content"]["objects"][0]
    tap = agents[3].tap(state, first_object, page_no=1)
    check("物品触控可用", tap["kind"] == "object")

    # 真实 M1 数据上的端到端问答
    qa = agents[3].ask(state, "松果")
    check("真实数据问答命中证据页", len(qa["evidence_pages"]) > 0 and qa["confidence"] > 0)
    qa_miss = agents[3].ask(state, "毫无关系的外星话题qq")
    check("真实数据无关问题不硬答", qa_miss["evidence_pages"] == [])

    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
