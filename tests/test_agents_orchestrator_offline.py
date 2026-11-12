"""编排骨架离线验证：不发真实网络、不依赖 M1，用假 Agent 验证全链路逻辑。

运行：python -m tests.test_agents_orchestrator_offline 或直接 python tests/test_agents_orchestrator_offline.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

# 把项目根目录加入 sys.path，便于直接运行
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agents import (  # noqa: E402
    BaseAgent,
    Orchestrator,
    PipelineState,
    UnderstandAgent,
    new_state,
)

failures = []


def check(label, cond):
    print(("PASS" if cond else "FAIL") + " - " + label)
    if not cond:
        failures.append(label)


WORK = Path(tempfile.mkdtemp(prefix="agents-test-"))


class OkAgent(BaseAgent):
    name = "ok"

    def run(self, state):
        with state.stage("ok"):
            state.book_state = {"schema_version": "m1.0"}
        return state


class BoomAgent(BaseAgent):
    name = "boom"

    def run(self, state):
        with state.stage("boom"):
            raise ValueError("模拟失败")
        return state


# 1. 状态对象创建与序列化
state = new_state(WORK / "book.pdf", WORK / "job1")
check("状态初始为 pending", state.status == "pending")
d = state.to_dict()
check("to_dict 含关键字段", all(k in d for k in ("job_id", "timeline", "book_state", "work_dir")))

# 2. 成功埋点：状态、耗时
with state.stage("probe"):
    pass
rec = state.timeline[-1]
check("成功埋点 status=success", rec.status == "success")
check("成功埋点记录耗时", rec.elapsed_seconds is not None and rec.elapsed_seconds >= 0)

# 3. 失败埋点：异常继续抛出且标记 failed
try:
    with state.stage("bad"):
        raise RuntimeError("x")
except RuntimeError:
    pass
check("失败埋点 status=failed", state.timeline[-1].status == "failed")
check("失败埋点记录错误", "RuntimeError" in state.timeline[-1].error)

# 4. 编排器成功驱动 + 进度回调
state2 = new_state(WORK / "book.pdf", WORK / "job2")
progress = []
result = Orchestrator([OkAgent()]).run(state2, on_progress=lambda x: progress.append(x["status"]))
check("编排成功 status=success", result.status == "success")
check("成功后 book_state 已写入", result.book_state.get("schema_version") == "m1.0")
check("进度回调含最终 success", progress[-1] == "success")

# 5. 编排器失败兜底：标记 failed、记录错误、异常上抛
state3 = new_state(WORK / "book.pdf", WORK / "job3")
raised = False
try:
    Orchestrator([BoomAgent()]).run(state3)
except ValueError:
    raised = True
check("失败时异常向上抛出", raised)
check("失败状态 status=failed", state3.status == "failed")
check("失败信息写入 state.error", "模拟失败" in (state3.error or ""))
check("失败环节埋点 failed", state3.timeline[0].status == "failed")

# 6. 空 Agent 列表应报错
try:
    Orchestrator([])
    check("空 Agent 列表报错", False)
except ValueError:
    check("空 Agent 列表报错", True)

# 7. M1 未合并时 UnderstandAgent 给友好提示
state4 = new_state(WORK / "book.pdf", WORK / "job4")
try:
    UnderstandAgent().run(state4)
    check("M1 缺失时友好报错", False)
except RuntimeError as e:
    check("M1 缺失时友好报错", "合并" in str(e))

# 清理临时目录
shutil.rmtree(WORK, ignore_errors=True)

print("\n" + ("全部通过" if not failures else f"{len(failures)} 项失败：{failures}"))
sys.exit(1 if failures else 0)
