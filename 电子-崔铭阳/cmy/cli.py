"""cmy 命令行入口：所有能力一个 `python -m cmy.cli <子命令>`。"""

from __future__ import annotations

import argparse
import sys

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m cmy.cli",
        description="纸书智伴 M0 · 崔铭阳 工具包（离线可跑，零第三方依赖）",
    )
    p.add_argument("--version", action="version", version=f"cmy {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="子命令")

    s = sub.add_parser("serve", help="启动本地 mock 服务 + 设备探针页")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--quiet", action="store_true")
    s.add_argument("--log-dir", default=None, help="把 stdout/stderr 重定向到该目录")

    sub.add_parser("env", help="采集本机环境指纹，写 reports/env_fingerprint.md")

    s = sub.add_parser("simulate", help="生成合成链路埋点数据（标注 synthetic）")
    s.add_argument("--runs", type=int, default=200)
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--warmup", type=int, default=0, help="前 N 条 run 标为预热（报表不计入统计）")
    s.add_argument("--out", default=None)
    s.add_argument("--append", action="store_true")

    s = sub.add_parser("latency-report", help="统计 p50/p95 等指标并对门槛")
    s.add_argument("path", nargs="?", default="logs/latency.jsonl")
    s.add_argument("--budget", default="configs/latency_budget.json")
    s.add_argument("--out", default=None)
    s.add_argument("--backend", default=None, help="只看 mock / real / synthetic 中的一类")
    s.add_argument("--include-warmup", action="store_true", help="把预热 run 也算进来（排障用）")

    s = sub.add_parser("drills", help="跑网络主备/超时/熔断/降级故障演练")
    s.add_argument("--out", default="reports/fault_drills.md")
    s.add_argument("--verbose", action="store_true")

    s = sub.add_parser("contracts", help="校验 ASR/TTS/触控接口契约（本地样本 + 可选在线）")
    s.add_argument("--server", default=None, help="对运行中的 mock 服务做在线校验，例如 http://127.0.0.1:8765")

    s = sub.add_parser("health", help="探活 mock 服务")
    s.add_argument("--url", default="http://127.0.0.1:8765")

    s = sub.add_parser("ledger-check", help="校验素材台账 6 本 × 50 条完整性")
    s.add_argument("--csv", default="assets_ledger.csv")
    s.add_argument("--strict", action="store_true")

    s = sub.add_parser("checks", help="一键全量自检，写 reports/self_check.md")
    s.add_argument("--browser", action="store_true", help="额外做 Edge 无头渲染检查")
    s.add_argument("--out", default="reports/self_check.md")

    sub.add_parser("browser-check", help="只做浏览器渲染验证（生成 reports/probe.png）")

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.cmd == "serve":
        from .mock.server import run

        return run(host=args.host, port=args.port, quiet=args.quiet, log_dir=args.log_dir)

    if args.cmd == "env":
        from .envreport.env_report import main as env_main

        return env_main([])

    if args.cmd == "simulate":
        from .latency.simulate import main as sim_main

        argv = ["--runs", str(args.runs), "--seed", str(args.seed), "--warmup", str(args.warmup)]
        if args.out:
            argv += ["--out", args.out]
        if args.append:
            argv += ["--append"]
        return sim_main(argv)

    if args.cmd == "latency-report":
        from .latency.report import main as rep_main

        argv = [args.path, "--budget", args.budget]
        if args.out:
            argv += ["--out", args.out]
        if args.backend:
            argv += ["--backend", args.backend]
        if args.include_warmup:
            argv += ["--include-warmup"]
        return rep_main(argv)

    if args.cmd == "drills":
        from .net.drills import main as drill_main

        argv = ["--out", args.out]
        if args.verbose:
            argv += ["--verbose"]
        return drill_main(argv)

    if args.cmd == "contracts":
        from .contracts.validate import main as contract_main

        argv = ["--server", args.server] if args.server else []
        return contract_main(argv)

    if args.cmd == "health":
        from .mock.server import healthcheck

        return healthcheck(args.url)

    if args.cmd == "ledger-check":
        from .ledger import main as ledger_main

        argv = ["--csv", args.csv]
        if args.strict:
            argv += ["--strict"]
        return ledger_main(argv)

    if args.cmd == "checks":
        from .checks import main as checks_main

        argv = ["--out", args.out]
        if args.browser:
            argv += ["--browser"]
        return checks_main(argv)

    if args.cmd == "browser-check":
        from .checks import browser_check_main

        return browser_check_main([])

    return 2


if __name__ == "__main__":
    sys.exit(main())
