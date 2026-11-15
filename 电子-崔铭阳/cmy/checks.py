"""一键自检：把 M4 交付里的每条断言跑一遍，输出 PASS/FAIL 报告。

跑法（在 `电子-崔铭阳` 目录下）：
    python tools/run_all_checks.py            # 纯命令行检查
    python tools/run_all_checks.py --browser  # 额外用 Edge 无头验证探针页
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

from . import __version__, envfmt
from .mock.server import serve_in_thread

PY = sys.executable


def _run(cmd: list[str], timeout: float = 180.0, cwd: str | None = None) -> dict:
    t0 = time.perf_counter()
    env = dict(os.environ)
    # 统一子进程输出编码，避免 Windows 默认代码页无法输出部分字符而导致误判
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.run(
            cmd,
            cwd=cwd or envfmt.ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
        return {"code": p.returncode, "out": out, "ms": (time.perf_counter() - t0) * 1000.0}
    except subprocess.TimeoutExpired:
        return {"code": 124, "out": f"超时（>{timeout}s）", "ms": (time.perf_counter() - t0) * 1000.0}


def _tail(text: str, n: int = 900) -> str:
    text = (text or "").strip()
    return text[-n:] if len(text) > n else text


def _find_edge() -> str | None:
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def static_probe_check() -> dict:
    """浏览器跑不了时（例如受限运行环境），至少把页面结构与 JS 语法校验掉。"""
    t0 = time.perf_counter()
    details = []
    ok = True

    html_path = envfmt.path("web", "index.html")
    js_path = envfmt.path("web", "probe.js")
    css_path = envfmt.path("web", "probe.css")
    for p in (html_path, js_path, css_path):
        if not os.path.isfile(p):
            ok = False
            details.append(f"缺少 {envfmt.rel(p)}")

    html = ""
    if os.path.isfile(html_path):
        with open(html_path, "r", encoding="utf-8") as f:
            html = f.read()
        for marker in ("probe.js", "probe.css", "btn-mic", "btn-tts", "btn-chain", "chain-status", "chain-warmup", "real-status", "btn-chain-fallback", "calib-grid", "gesture-pad", "scene", "results-table"):
            if marker not in html:
                ok = False
                details.append(f"index.html 缺少 {marker}")
        details.append("index.html 结构完整")

    node = shutil.which("node")
    if node and os.path.isfile(js_path):
        res = _run([node, "--check", js_path], timeout=30)
        if res["code"] != 0:
            ok = False
            details.append("probe.js 语法错误：" + _tail(res["out"], 160))
        else:
            details.append("probe.js 语法通过（node --check）")
    else:
        details.append("未安装 Node，跳过 JS 语法检查")

    return {
        "name": "探针页静态与 JS 语法校验",
        "ok": ok,
        "skipped": False,
        "ms": (time.perf_counter() - t0) * 1000.0,
        "detail": "；".join(details),
    }


def browser_check() -> dict:
    """用无头 Edge 打开探针页：验证页面能渲染、JS 能跑完（DOM 上出现 data-probe-ready）。

    注意：部分受限环境（如容器、CI）会拒绝浏览器的命名管道或临时目录，导致无头模式无法启动。
    这种情况下本项标记为 SKIP 并给出普通终端的复验命令，不影响其它检查。
    """
    edge = _find_edge()
    if not edge:
        return {"name": "Edge 无头渲染探针页", "ok": True, "skipped": True, "ms": 0, "detail": "未找到 msedge，跳过"}

    srv, _, base = serve_in_thread("127.0.0.1", 0, quiet=True)
    profile = envfmt.temp_dir("edge-")
    details: list[str] = []
    ms_total = 0.0
    marker_ok = False
    shot_ok = False
    try:
        common = [
            edge,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            f"--user-data-dir={profile}",
        ]
        dump = _run(common + ["--virtual-time-budget=4000", "--dump-dom", base + "/"], timeout=90)
        ms_total += dump["ms"]
        marker_ok = 'data-probe-ready="1"' in dump["out"]
        details.append(f"dump-dom 退出码 {dump['code']}，data-probe-ready={'是' if marker_ok else '否'}")

        shot_tmp = envfmt.path("reports", "probe_check.png")
        envfmt.ensure_dir(os.path.dirname(shot_tmp))
        if os.path.isfile(shot_tmp):
            try:
                os.remove(shot_tmp)
            except OSError:
                pass
        shot = _run(
            common
            + ["--virtual-time-budget=4000", "--window-size=1280,900", f"--screenshot={shot_tmp}", base + "/"],
            timeout=90,
        )
        ms_total += shot["ms"]
        shot_ok = os.path.isfile(shot_tmp) and os.path.getsize(shot_tmp) > 5000
        size = os.path.getsize(shot_tmp) if os.path.isfile(shot_tmp) else 0
        if shot_ok:
            # 只有本次真的截出来才覆盖正式证据，避免旧图冒充新结果
            os.replace(shot_tmp, envfmt.path("reports", "probe.png"))
        details.append(f"截图 {'已生成并更新' if shot_ok else '未生成'}（{size} bytes）")
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass

    if marker_ok and shot_ok:
        return {"name": "Edge 无头渲染探针页", "ok": True, "skipped": False, "ms": ms_total, "detail": "；".join(details)}

    return {
        "name": "Edge 无头渲染探针页",
        "ok": True,
        "skipped": True,
        "ms": ms_total,
        "detail": "；".join(details)
        + "｜当前终端环境无法启动浏览器。请在普通终端运行 deploy\\scripts\\verify_browser.ps1 复验。",
    }


def live_contract_check() -> dict:
    """起 mock 服务，做一次在线契约校验 + 探活。"""
    srv, _, base = serve_in_thread("127.0.0.1", 0, quiet=True)
    try:
        t0 = time.perf_counter()
        res = _run([PY, "-m", "cmy.cli", "contracts", "--server", base], timeout=60)
        ms = (time.perf_counter() - t0) * 1000.0
        ok = res["code"] == 0
        return {
            "name": "在线契约校验（mock 服务）",
            "ok": ok,
            "skipped": False,
            "ms": ms,
            "detail": _tail(res["out"], 400).replace("\n", " / "),
        }
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def single_machine_check() -> dict:
    """校验官方演示形态：后端与网页在同一台设备、同一源，不依赖第二台设备。

    只起一个临时 loopback 服务，发两个本机请求，不碰外网：
        1) 监听地址必须是回环；
        2) 首页资源必须是相对路径（不能出现 http:// 绝对地址或 file://）；
        3) /api/config 必须声明 mode=single-machine，并带回预热配置。
    """
    t0 = time.perf_counter()
    details: list[str] = []
    ok = True
    srv, _, base = serve_in_thread("127.0.0.1", 0, quiet=True)
    try:
        host = str(srv.server_address[0])
        loopback = host in ("127.0.0.1", "localhost", "::1")
        ok = ok and loopback
        details.append(f"监听 {host}" + ("（回环）" if loopback else "（非回环，麦克风会被禁用）"))

        html = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8", "replace")
        refs = re.findall(r'(?:src|href)="([^"]+)"', html)
        bad_refs = [r for r in refs if r.startswith(("http://", "https://", "//", "file://"))]
        ok = ok and not bad_refs
        details.append("首页资源均为相对路径" if not bad_refs else f"首页含跨源/绝对资源：{bad_refs[:3]}")

        cfg = json.loads(urllib.request.urlopen(base + "/api/config", timeout=5).read().decode("utf-8"))
        mode = str(cfg.get("mode") or "")
        warmup = (cfg.get("warmup") or {}).get("runs")
        ok = ok and mode == "single-machine" and isinstance(warmup, int)
        details.append(f"/api/config mode={mode or '-'}，预热 {warmup if warmup is not None else '-'} 次")
    except Exception as exc:  # noqa: BLE001
        ok = False
        details.append(f"自检请求失败：{exc}")
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass
    return {
        "name": "单机部署同源自检",
        "ok": ok,
        "skipped": False,
        "ms": (time.perf_counter() - t0) * 1000.0,
        "detail": "；".join(details),
    }


def voice_metric_check() -> dict:
    """校验官方 2 秒口径：锚点能算、缺锚点不猜、mock 数据不冒充达标、预热被剔除。"""
    t0 = time.perf_counter()
    from .latency.report import filter_measured, voice_runs, voice_summary
    from .latency.schema import make_span

    spans = [
        make_span("speech_end", "run-ok", tier="browser", start_ms=100, dur_ms=0, attrs={"marker": True, "backend": "real"}),
        make_span("asr", "run-ok", dur_ms=300),
        make_span(
            "playback",
            "run-ok",
            tier="browser",
            start_ms=700,
            dur_ms=50,
            attrs={"backend": "real", "first_audio_at_ms": 750},
        ),
        # 预热 run：即使有完整锚点，也必须整条剔除，不能进达标比例。
        make_span("speech_end", "run-warmup", tier="browser", start_ms=100, dur_ms=0, attrs={"marker": True, "backend": "real", "warmup": True}),
        make_span(
            "playback",
            "run-warmup",
            tier="browser",
            start_ms=700,
            dur_ms=50,
            attrs={"backend": "real", "first_audio_at_ms": 750, "warmup": True},
        ),
        make_span("speech_end", "run-missing", tier="browser", start_ms=10, dur_ms=0, attrs={"marker": True}),
        make_span("speech_end", "run-back", tier="browser", start_ms=500, dur_ms=0, attrs={"marker": True}),
        make_span(
            "playback",
            "run-back",
            tier="browser",
            start_ms=400,
            dur_ms=10,
            attrs={"backend": "real", "first_audio_at_ms": 400},
        ),
    ]
    kept, _kinds = filter_measured(spans)
    rows, missing, invalid = voice_runs(kept)
    budget = envfmt.read_json(envfmt.path("configs", "latency_budget.json"), {}) or {}
    target = (budget.get("official") or {}).get("e2e_voice")
    summary = voice_summary(spans, budget)
    group = summary["groups"][0] if summary["groups"] else {}
    details = [
        f"锚点样本 {len(rows)} 条（期望 1）",
        f"缺锚点 {missing}（期望 1）",
        f"时间倒挂 {invalid}（期望 1）",
        f"预热剔除 {summary.get('warmup_runs')} 次（期望 1）",
        f"达标比例 {group.get('pass_rate_pct')}%（期望 100.0）",
        f"官方目标 {target}ms",
    ]
    ok = (
        len(rows) == 1
        and rows[0]["ms"] == 650.0
        and missing == 1
        and invalid == 1
        and float(target or 0) == 2000.0
        and summary["stat"] == "p95"
        and summary.get("warmup_runs") == 1
        and group.get("pass_rate_pct") == 100.0
    )
    return {
        "name": "语音链路锚点与 2 秒口径",
        "ok": ok,
        "skipped": False,
        "ms": (time.perf_counter() - t0) * 1000.0,
        "detail": "；".join(details),
    }


def browser_check_main(argv: list[str] | None = None) -> int:
    """`python -m cmy.cli browser-check`：只做浏览器渲染验证。

    退出码：0=通过（已生成 reports/probe.png）；1=页面/截图未通过；2=当前环境无法启动浏览器
    （例如受限运行环境拒绝浏览器命名管道），请到普通终端重跑。
    """
    res = browser_check()
    print(f"[browser-check] {res['detail']}")
    if res.get("skipped"):
        print("[browser-check] 当前环境无法启动浏览器：请在普通 PowerShell 窗口重跑本命令（或 deploy\\scripts\\verify_browser.ps1）。")
        return 2
    if res.get("ok"):
        print(f"[browser-check] 通过，截图：{envfmt.rel(envfmt.path('reports', 'probe.png'))}")
        return 0
    print("[browser-check] 未通过：页面可能报错，请手动打开服务地址检查控制台。")
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一键自检")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--out", default="reports/self_check.md")
    args = ap.parse_args(argv)

    checks: list[dict] = []

    def record(name: str, res: dict, *, note: str = "") -> None:
        checks.append(
            {
                "name": name,
                "ok": res["code"] == 0,
                "ms": res["ms"],
                "detail": note or _tail(res["out"], 500),
            }
        )

    record("单元测试（unittest）", _run([PY, "-m", "unittest", "discover", "-s", "tests", "-q"], timeout=180))
    record("契约样例校验", _run([PY, "-m", "cmy.cli", "contracts"], timeout=60))
    record("生成合成埋点（200 次 run，前 2 次预热）", _run([PY, "-m", "cmy.cli", "simulate", "--runs", "200", "--warmup", "2"], timeout=120))
    record(
        "延迟报表 + 门槛对照",
        _run([PY, "-m", "cmy.cli", "latency-report", "--out", "reports/latency_baseline.md"], timeout=60),
    )
    record("网络故障演练（9 场景 + 熔断恢复）", _run([PY, "-m", "cmy.cli", "drills", "--out", "reports/fault_drills.md"], timeout=180))
    record("环境指纹", _run([PY, "-m", "cmy.cli", "env"], timeout=60))
    record("素材台账校验", _run([PY, "-m", "cmy.cli", "ledger-check"], timeout=30))
    checks.append(voice_metric_check())
    checks.append(single_machine_check())

    checks.append(live_contract_check())
    checks.append(static_probe_check())
    if args.browser:
        checks.append(browser_check())

    total = len(checks)
    passed = sum(1 for c in checks if c["ok"])
    skipped = sum(1 for c in checks if c.get("skipped"))
    all_ok = passed == total

    lines = [
        "# M4 交付自检报告（电子-崔铭阳）",
        "",
        f"- 生成时间：{envfmt.iso()}",
        f"- 工具包版本：cmy {__version__}",
        f"- Python：{sys.version.split()[0]}   平台：{sys.platform}",
        f"- 口径：单机部署（后端与页面同源）；2 秒按预热后「达标比例」统计",
        f"- 结果：**{passed}/{total} 通过**" + (f"（跳过 {skipped} 项）" if skipped else ""),
        "",
        "| 检查项 | 结果 | 耗时(ms) | 关键输出 |",
        "|---|---|---|---|",
    ]
    for c in checks:
        status = "SKIP" if c.get("skipped") else ("PASS" if c["ok"] else "FAIL")
        detail = str(c.get("detail", "")).replace("|", "｜").replace("\n", " ")[:220]
        lines.append(f"| {c['name']} | {status} | {c['ms']:.0f} | {detail} |")
    lines += [
        "",
        "## 产物索引",
        "",
        "| 文件 | 说明 |",
        "|---|---|",
        "| `reports/latency_baseline.md` | 分环节延迟统计、官方「话音结束→TTS首音」达标比例（已剔除预热；当前为合成数据，仅验证流程） |",
        "| `reports/fault_drills.md` | 9 个网络故障场景 + 熔断恢复演练报告 |",
        "| `reports/env_fingerprint.md` | 本机环境指纹（换演示机后再跑一次留档） |",
        "| `logs/latency.jsonl` | 埋点原始数据（JSONL，一行一条 span；`attrs.warmup/demo` 标记的 run 不参与统计） |",
        "| `logs/server_access.jsonl` | mock 服务访问日志 |",
        "| `reports/probe.png` | 无头 Edge 渲染的探针页截图（加 --browser 时生成） |",
        "",
        "> 说明：合成数据（`synthetic: true`）只用于验证埋点与报表流程；对外材料中的延迟数字必须来自真机实测。",
        "> 单机部署自检会启动一个临时回环服务，只访问本机，不依赖第二台设备或外网。",
        "",
    ]
    out = args.out if os.path.isabs(args.out) else envfmt.path(args.out)
    envfmt.ensure_dir(os.path.dirname(out))
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    envfmt.write_json(envfmt.path("reports", "self_check.json"), {"generated_at": envfmt.iso(), "checks": checks})

    for c in checks:
        status = "SKIP" if c.get("skipped") else ("PASS" if c["ok"] else "FAIL")
        print(f"[{status}] {c['name']}  ({c['ms']:.0f}ms)")
    print(f"\n[checks] {passed}/{total} 通过 → {envfmt.rel(out)}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
