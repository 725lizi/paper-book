"""网络韧性演练：把 configs/faults.json 里的故障剧本真跑一遍（本机回环，不依赖外网）。

每个场景都启动真实 HTTP 故障服务，用真实 socket 超时/拒绝/5xx 去打路由，
再从四个维度断言：不抛异常、降级与否符合预期、走了哪条路、耗时是否在上限内。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import envfmt
from ..latency.recorder import Recorder
from ..mock.faults import FaultState, simulate
from .breaker import CLOSED, HALF_OPEN, OPEN
from .fallback import AnswerCache
from .providers import HttpProvider
from .retry import RetryPolicy
from .router import Router

PROBE_QUESTION = "小兔子为什么把大萝卜分给森林里的朋友？"


class _FaultHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "cmy-fault/0.1"

    def log_message(self, fmt, *args):  # 静音，避免刷屏
        pass

    def do_POST(self):  # noqa: N802
        # 先读完请求体再响应：否则服务端带着未读数据关闭连接，
        # 客户端可能收到 WinError 10053（连接被中止）而不是正常响应。
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(length)
        except (ValueError, OSError):
            pass
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        mode = (qs.get("mode") or ["default"])[0]
        if mode == "default":
            mode = getattr(self.server, "default_mode", "ok")
        state = getattr(self.server, "fault_state", FaultState())
        if mode == "refuse":
            # 模拟"服务不可达/网络被切断"：直接关闭连接，客户端立刻收到连接被重置
            try:
                self.close_connection = True
                self.connection.close()
            except OSError:
                pass
            return
        outcome = simulate(mode, state)
        delay = float(outcome.get("delay_s") or 0.0)
        if delay:
            time.sleep(delay)
        if "raw" in outcome:
            body = str(outcome["raw"]).encode("utf-8")
            ctype = outcome.get("content_type", "text/html; charset=utf-8")
        else:
            body = json.dumps(outcome.get("body", {}), ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        try:
            self.send_response(int(outcome.get("status", 200)))
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    do_GET = do_POST


def start_fault_server(default_mode: str = "ok") -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FaultHandler)
    srv.daemon_threads = True
    srv.block_on_close = False  # type: ignore[attr-defined]
    srv.default_mode = default_mode  # type: ignore[attr-defined]
    srv.fault_state = FaultState()  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def closed_port() -> int:
    """占一个端口再立刻松开：得到一个当前无人监听的端口（备用）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _provider(name: str, port: int, mode: str = "default", timeout_s: float = 0.5) -> HttpProvider:
    return HttpProvider(
        name,
        f"http://127.0.0.1:{port}/api/mock-llm?mode={mode}",
        chat_path="",
        timeout_s=timeout_s,
        model="fault-sim",
    )


def _policy() -> RetryPolicy:
    return RetryPolicy(attempts=3, base_delay_s=0.05, factor=2.0, jitter=0.0, max_delay_s=0.2)


def _empty_cache() -> AnswerCache:
    return AnswerCache(os.path.join(envfmt.temp_dir("drill-"), "answer_cache.json"))


def _brief_attempts(attempts: list[dict]) -> str:
    parts = []
    for a in attempts:
        if a.get("skipped"):
            parts.append(f"{a['provider']}:熔断跳过")
        elif a.get("ok"):
            parts.append(f"{a['provider']}:第{a['attempt']}次成功")
        else:
            parts.append(f"{a['provider']}:第{a['attempt']}次失败")
    return "；".join(parts) or "-"


def run_scenario(sc: dict, recorder: Recorder | None = None) -> dict:
    servers: list[ThreadingHTTPServer] = []
    try:
        client_timeout = float(sc.get("timeout_s", 0.5))

        def make(name: str, mode: str) -> HttpProvider:
            srv, port = start_fault_server(mode)
            servers.append(srv)
            return _provider(name, port, timeout_s=client_timeout)

        providers = [make("primary", sc.get("primary", "ok")), make("backup", sc.get("backup", "ok"))]
        router = Router(
            providers,
            policy=_policy(),
            breaker_kwargs={"failure_threshold": 2, "cooldown_s": 0.3, "half_open_max": 1},
            cache=_empty_cache(),
            recorder=recorder,
        )
        expect = sc.get("expect") or {}
        t0 = time.perf_counter()
        res = router.complete(PROBE_QUESTION)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        checks: list[dict] = []

        def check(label: str, ok: bool, detail: str = "") -> None:
            checks.append({"label": label, "ok": bool(ok), "detail": detail})

        check("不抛异常、返回响应信封", isinstance(res, dict) and "text" in res)
        check(
            "降级状态符合预期",
            bool(res.get("degraded")) == bool(expect.get("degraded", False)),
            f"期望 degraded={bool(expect.get('degraded', False))}，实际 {bool(res.get('degraded'))}",
        )
        if "provider" in expect:
            check("实际走通的线路", res.get("provider") == expect["provider"], f"期望 {expect['provider']}，实际 {res.get('provider')}")
        if "fallback" in expect:
            check("兜底来源", res.get("fallback") == expect["fallback"], f"期望 {expect['fallback']}，实际 {res.get('fallback')}")
        max_ms = float(expect.get("max_ms", 3000))
        check("耗时在演练上限内", elapsed_ms <= max_ms, f"{elapsed_ms:.0f}ms ≤ {max_ms:.0f}ms")
        check("回答文本非空", bool((res.get("text") or "").strip()))
        if res.get("degraded"):
            check("降级时给出友好提示（不白屏）", bool((res.get("message") or "").strip()), res.get("message", ""))
        else:
            check("正常返回时不弹错误提示", not (res.get("message") or "").strip())

        verdict = all(c["ok"] for c in checks)
        return {
            "id": sc.get("id", "?"),
            "name": sc.get("name", ""),
            "why": sc.get("why", ""),
            "primary": sc.get("primary", "ok"),
            "backup": sc.get("backup", "ok"),
            "expect_degraded": bool(expect.get("degraded", False)),
            "exp_provider": expect.get("provider"),
            "exp_fallback": expect.get("fallback"),
            "actual": {
                "degraded": bool(res.get("degraded")),
                "provider": res.get("provider"),
                "fallback": res.get("fallback"),
                "text_head": (res.get("text") or "")[:30],
                "message": res.get("message", ""),
                "trace_id": res.get("trace_id", ""),
            },
            "elapsed_ms": round(elapsed_ms, 1),
            "attempts": res.get("attempts", []),
            "errors": res.get("errors", []),
            "checks": checks,
            "verdict": "PASS" if verdict else "FAIL",
        }
    finally:
        for srv in servers:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass


def breaker_drill() -> dict:
    """熔断恢复：连续失败→拉闸→冷却→半开试探→成功→合闸。"""
    srv, port = start_fault_server("http500")
    checks: list[dict] = []
    seq: list[str] = []
    try:
        provider = _provider("primary", port)
        policy = RetryPolicy(attempts=1, base_delay_s=0.0, factor=1.0, jitter=0.0, max_delay_s=0.0)
        router = Router(
            [provider],
            policy=policy,
            breaker_kwargs={"failure_threshold": 2, "cooldown_s": 0.3, "half_open_max": 2},
            cache=_empty_cache(),
        )
        br = router.breakers["primary"]
        seq.append(br.state)
        router.complete("q1")
        seq.append(br.state)
        router.complete("q2")
        seq.append(br.state)
        rejected_while_open = not br.allow()
        time.sleep(0.35)
        probe_allowed = br.allow()
        seq.append(br.state)
        srv.default_mode = "ok"  # type: ignore[attr-defined]
        res = router.complete("q3")
        seq.append(br.state)

        def check(label: str, ok: bool, detail: str = "") -> None:
            checks.append({"label": label, "ok": bool(ok), "detail": detail})

        check("两次失败后熔断打开", seq[2] == OPEN, f"状态序列 {seq}")
        check("熔断期间直接拒绝新请求", rejected_while_open)
        check("冷却后进入半开试探", probe_allowed and seq[3] == HALF_OPEN, f"状态序列 {seq}")
        check("试探成功即恢复合闸", seq[4] == CLOSED, f"状态序列 {seq}")
        check("恢复后能正常拿到答案", res.get("degraded") is False and bool(res.get("text")))
        return {
            "sequence": seq,
            "trips": br.trips,
            "checks": checks,
            "verdict": "PASS" if all(c["ok"] for c in checks) else "FAIL",
        }
    finally:
        try:
            srv.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def render_markdown(rows: list[dict], breaker: dict, meta: dict) -> str:
    total = len(rows)
    passed = sum(1 for r in rows if r["verdict"] == "PASS")
    bpass = breaker.get("verdict") == "PASS"
    lines = [
        "# 网络主备 / 超时重试 / 熔断降级 演练报告",
        "",
        f"- 生成时间：{meta.get('generated_at')}",
        f"- 运行环境：{meta.get('os')} / Python {meta.get('python')}",
        f"- 演练方式：本机回环 HTTP 故障注入（真实 socket 超时、连接拒绝、429/401/500、慢响应、抖动）",
        f"- 结论：**故障场景 {passed}/{total} 通过**；熔断恢复演练 **{'通过' if bpass else '未通过'}**",
        f"- 埋点：本次演练写入 {meta.get('spans', 0)} 条 span → `{meta.get('span_file')}`（可用 `python -m cmy.cli latency-report` 查看）",
        "",
        "> 说明：表中 `max_ms` 是本次演练自定的硬上限（含重试与退避），用于验证「最坏情况下还能不能在预算内收敛」。官方延迟目标是「话音结束→TTS首音」2 秒（见 `configs/latency_budget.json`），D9 专门锁住降级路径不能吃掉全部预算；完整体感延迟仍以浏览器语音链路实测为准。",
        "",
        "## 一、故障场景明细",
        "",
        "| 编号 | 场景 | 注入故障（主/备） | 期望 | 实际 | 耗时(ms) | 结果 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        exp = f"degraded={r['expect_degraded']}"
        if r["exp_provider"]:
            exp += f"，走 {r['exp_provider']}"
        if r["exp_fallback"]:
            exp += f"，兜底 {r['exp_fallback']}"
        act = f"degraded={r['actual']['degraded']}"
        if r["actual"]["provider"]:
            act += f"，走 {r['actual']['provider']}"
        if r["actual"]["fallback"]:
            act += f"，兜底 {r['actual']['fallback']}"
        lines.append(
            f"| {r['id']} | {r['name']} | {r['primary']} / {r['backup']} | {exp} | {act} | {r['elapsed_ms']:.0f} | {r['verdict']} |"
        )

    lines += ["", "## 二、逐条断言与证据", ""]
    for r in rows:
        lines.append(f"### {r['id']} {r['name']}（{r['verdict']}）")
        lines.append("")
        lines.append(f"- 为什么练这个：{r['why']}")
        lines.append(f"- 实际走过的路：{_brief_attempts(r['attempts'])}")
        lines.append(f"- 回答开头：{r['actual']['text_head']}…" + (f"（提示语：{r['actual']['message']}）" if r["actual"]["message"] else ""))
        if r["errors"]:
            lines.append("- 记录到的错误：" + "；".join(r["errors"])[:300])
        for c in r["checks"]:
            mark = "✅" if c["ok"] else "❌"
            lines.append(f"  - {mark} {c['label']}" + (f"（{c['detail']}）" if c["detail"] else ""))
        lines.append("")

    lines += [
        "## 三、熔断恢复演练",
        "",
        f"- 状态序列：{' → '.join(breaker.get('sequence', []))}",
        f"- 累计拉闸次数：{breaker.get('trips', 0)}",
        "",
    ]
    for c in breaker.get("checks", []):
        mark = "✅" if c["ok"] else "❌"
        lines.append(f"- {mark} {c['label']}" + (f"（{c['detail']}）" if c["detail"] else ""))
    lines += [
        "",
        "## 四、对现场演示的意义",
        "",
        "1. 断网/上游挂了时，页面显示的是「兜底话术 + 友好提示」，不是白屏或转圈——符合 M5「断网/超时/错 Key 降级不白屏」的要求。",
        "2. 429/401 这类错误不会被无意义地重试三次，会快速切到备用线路，节省现场宝贵时间。",
        "3. 每次切换都带 trace_id 与错误原因，答辩被问「你们怎么保证稳定」时可直接展示本报告。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="网络韧性演练")
    ap.add_argument("--out", default="reports/fault_drills.md")
    ap.add_argument("--config", default=None)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    cfg_path = args.config or envfmt.path("configs", "faults.json")
    cfg = envfmt.read_json(cfg_path, {}) or {}
    scenarios = cfg.get("scenarios") or []
    if not scenarios:
        print(f"[drills] 没读到演练剧本：{cfg_path}", file=sys.stderr)
        return 2

    span_file = envfmt.path("logs", "drills_latency.jsonl")
    rec = Recorder(span_file)
    rec.reset()

    rows = []
    for sc in scenarios:
        row = run_scenario(sc, recorder=rec)
        rows.append(row)
        if args.verbose:
            print(f"[drills] {row['id']} {row['name']}: {row['verdict']} ({row['elapsed_ms']:.0f}ms)")

    breaker = breaker_drill()
    spans, _ = envfmt.read_jsonl(span_file)

    meta = {
        "generated_at": envfmt.iso(),
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "spans": len(spans),
        "span_file": envfmt.rel(span_file),
    }
    md = render_markdown(rows, breaker, meta)

    out = args.out if os.path.isabs(args.out) else envfmt.path(args.out)
    envfmt.ensure_dir(os.path.dirname(out))
    with open(out, "w", encoding="utf-8") as f:
        f.write(md + "\n")

    passed = sum(1 for r in rows if r["verdict"] == "PASS")
    print(f"[drills] 故障场景 {passed}/{len(rows)} 通过；熔断恢复 {'PASS' if breaker.get('verdict') == 'PASS' else 'FAIL'}")
    print(f"[drills] 报告：{envfmt.rel(out)}")
    return 0 if passed == len(rows) and breaker.get("verdict") == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
