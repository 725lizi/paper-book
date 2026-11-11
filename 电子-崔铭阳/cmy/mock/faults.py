"""故障模拟器：把上游各种坏行为做成可复现的开关。

被两处使用：
- 本地 mock 服务的 `/api/mock-llm?mode=...`，方便手动验证前端降级提示；
- `python -m cmy.cli drills` 的故障演练服务器。

模式（MODES）：
    ok        正常返回
    slow      延迟 0.6s 后正常返回（测"慢但成功不该误判降级"）
    timeout   延迟 5s（客户端会先超时，测超时路径）
    http429   限流
    http401   Key 错误（不可重试，要快速换路）
    http500   上游崩溃
    flaky     前 2 次 500，第 3 次正常（测重试吸收抖动）
    malformed 返回非 JSON（测解析失败降级）
"""

from __future__ import annotations

MODES = ("ok", "slow", "timeout", "http429", "http401", "http500", "flaky", "malformed")

OK_TEXT = "（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开心。"


class FaultState:
    """按提供方实例各自计数，flaky 模式据此决定第几次调用成功。"""

    def __init__(self) -> None:
        self.calls = 0

    def tick(self) -> int:
        self.calls += 1
        return self.calls


def simulate(mode: str, state: FaultState | None = None, *, ok_text: str = OK_TEXT) -> dict:
    """返回 {status, delay_s, body|raw, content_type}。"""
    state = state or FaultState()
    n = state.tick()
    mode = mode or "ok"

    if mode == "ok":
        return {"status": 200, "delay_s": 0.0, "body": {"text": ok_text}}
    if mode == "slow":
        return {"status": 200, "delay_s": 0.6, "body": {"text": ok_text}}
    if mode == "timeout":
        return {"status": 200, "delay_s": 5.0, "body": {"text": ok_text}}
    if mode == "http429":
        return {"status": 429, "delay_s": 0.0, "body": {"error": {"message": "rate limit exceeded"}}}
    if mode == "http401":
        return {"status": 401, "delay_s": 0.0, "body": {"error": {"message": "invalid api key"}}}
    if mode == "http500":
        return {"status": 500, "delay_s": 0.0, "body": {"error": {"message": "internal error"}}}
    if mode == "flaky":
        if n <= 2:
            return {"status": 500, "delay_s": 0.0, "body": {"error": {"message": f"flaky failure #{n}"}}}
        return {"status": 200, "delay_s": 0.0, "body": {"text": ok_text}}
    if mode == "malformed":
        return {"status": 200, "delay_s": 0.0, "raw": "<html>gateway error</html>", "content_type": "text/html"}
    raise ValueError(f"未知故障模式：{mode}（可选：{', '.join(MODES)}）")
