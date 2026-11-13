"""接口级性能测试：对本机 mock 服务做多轮请求，统计 p50/p95。

用法（在 `电子-崔铭阳` 目录下）：
    python tools/api_bench.py
    python tools/api_bench.py --rounds 30 --out reports/api_bench.md

说明：测的是本机回环下的接口耗时，用于发现"哪一环慢"，不代表真实模型/现场网络。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cmy import envfmt  # noqa: E402
from cmy.mock.server import serve_in_thread  # noqa: E402


def _post(url: str, payload: dict) -> tuple[float, int, bytes, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read()
        headers = dict(resp.headers.items())
        return (time.perf_counter() - t0) * 1000.0, resp.status, body, headers


def _get(url: str) -> tuple[float, int, bytes]:
    t0 = time.perf_counter()
    with urllib.request.urlopen(url, timeout=10) as resp:
        return (time.perf_counter() - t0) * 1000.0, resp.status, resp.read()


def _stats(values: list[float]) -> dict:
    vals = sorted(values)
    n = len(vals)

    def pct(q: float) -> float:
        idx = max(0, min(n - 1, int(-(-q * n // 1)) - 1))
        return vals[idx]

    return {
        "n": n,
        "p50": round(pct(0.50), 1),
        "p95": round(pct(0.95), 1),
        "max": round(vals[-1], 1),
        "mean": round(statistics.fmean(vals), 1),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="接口级性能测试")
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--out", default="reports/api_bench.md")
    args = ap.parse_args(argv)

    srv, _, base = serve_in_thread("127.0.0.1", 0, quiet=True)
    rows: list[dict] = []
    try:
        # 预热，避免首次连接开销污染统计
        _get(base + "/health")
        _post(base + "/api/tts", {"text": "预热", "voice_id": "xiaomei"})

        samples: dict[str, list[float]] = {
            "health": [],
            "asr": [],
            "tts_first_byte": [],
            "tts_total": [],
            "touch": [],
            "spans": [],
        }
        status_ok = True
        span = {
            "v": 1,
            "run_id": "bench-run",
            "span_id": "bench-span",
            "parent_id": None,
            "name": "llm",
            "tier": "server",
            "start_ms": 0,
            "dur_ms": 1,
            "status": "ok",
            "attempt": 1,
            "ts_wall": envfmt.iso(),
            "attrs": {"source": "api_bench"},
        }

        for _ in range(args.rounds):
            ms, status, _ = _get(base + "/health")
            samples["health"].append(ms)
            status_ok = status_ok and status == 200

            ms, status, raw, _ = _post(base + "/api/asr", {"format": "wav", "sample_rate": 16000, "language": "zh"})
            samples["asr"].append(ms)
            status_ok = status_ok and status == 200

            ms, status, raw, headers = _post(base + "/api/tts", {"text": "小兔子把大萝卜分给了朋友们。", "voice_id": "xiaomei"})
            samples["tts_total"].append(ms)
            samples["tts_first_byte"].append(float(headers.get("X-TTS-First-Byte-Ms", "0").strip() or 0))
            status_ok = status_ok and status == 200 and raw[:4] == b"RIFF"

            ms, status, _, _ = _post(
                base + "/api/touch-detect",
                {
                    "x": 300,
                    "y": 500,
                    "viewport": {"w": 1240, "h": 930, "dpr": 1},
                    "image_size": {"w": 1240, "h": 930},
                },
            )
            samples["touch"].append(ms)
            status_ok = status_ok and status == 200

            ms, status, _, _ = _post(base + "/api/spans", {"spans": [span]})
            samples["spans"].append(ms)
            status_ok = status_ok and status == 200

        labels = {
            "health": "GET /health（探活）",
            "asr": "POST /api/asr（模拟识别）",
            "tts_first_byte": "POST /api/tts（服务端首包）",
            "tts_total": "POST /api/tts（请求到收完）",
            "touch": "POST /api/touch-detect（坐标命中）",
            "spans": "POST /api/spans（埋点写入）",
        }
        for key, label in labels.items():
            st = _stats(samples[key])
            rows.append({"name": label, **st})

        lines = [
            "# 接口级性能测试",
            "",
            f"- 时间：{envfmt.iso()}",
            f"- 方式：本机回环，{args.rounds} 轮/接口，已预热",
            f"- 状态：{'全部返回预期结果' if status_ok else '存在非预期响应，请检查'}",
            "",
            "| 接口 | 次数 | p50(ms) | p95(ms) | 均值(ms) | 最大(ms) |",
            "|---|---|---|---|---|---|",
        ]
        for r in rows:
            lines.append(f"| {r['name']} | {r['n']} | {r['p50']} | {r['p95']} | {r['mean']} | {r['max']} |")
        lines += [
            "",
            "> 说明：数值为本机回环下的接口耗时，用于定位瓶颈；不含真实模型推理与现场网络，不代表最终交互延迟。",
            "",
        ]
        md = "\n".join(lines)
        print(md)
        out = args.out if os.path.isabs(args.out) else envfmt.path(args.out)
        envfmt.ensure_dir(os.path.dirname(out))
        with open(out, "w", encoding="utf-8") as f:
            f.write(md + "\n")
        print(f"[api-bench] 已写入 {envfmt.rel(out)}")
        return 0 if status_ok else 1
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    sys.exit(main())
