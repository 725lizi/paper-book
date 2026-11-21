"""语音链路自检：起服务后一条命令验证“边说边识别 → 文字问答 → 首音”整条链路。

它解决什么问题：
    换机器、换模型、改完代码后，靠人点页面说话验证既慢又不可复现。
    这个脚本不需要麦克风：把一段 16k 单声道样音按真实语速切片，喂给
    ``/api/m4/asr-chunk``，量“话音结束 → 最终文本”的收尾耗时，再顺手量一次
    文字问答耗时，最后逐项断言、给出 PASS/FAIL 和退出码，可直接接进 CI 或
    赛前自检清单。

口径（与 docs/25日交付_单机启动与延迟口径.md 一致）：
    - 起点 = 最后一片真实语音发完的时刻（对应页面上“停止并识别”）；
    - 终点 = 服务端返回最终文本的时刻；
    - 收尾耗时只算这一小段，不含浏览器 TTS 起播（那部分约 150~300ms）。

用法：
    python scripts/probe_voice_chain.py
    python scripts/probe_voice_chain.py --wav 某个16k单声道.wav --chunk 0.3 --repeat 3
    python scripts/probe_voice_chain.py --json reports/voice_chain.json --strict

退出码：0 = 全部通过；1 = 有断言失败；2 = 环境/参数问题。
"""
from __future__ import annotations

import argparse
import base64
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLE = ROOT / "人工智能-冯硕腾" / "artifacts" / "m4" / "m5_query_16k.wav"
DEFAULT_BASE = "http://127.0.0.1:8010"

#: 收尾耗时门槛（ms）：实测 48~62ms，留足余量，超过基本说明流式没生效或模型没热
DEFAULT_MAX_FINALIZE_MS = 400.0
#: 文字问答门槛（ms）：检索是毫秒级，超过基本是模型在联网，现场要提前发现
DEFAULT_MAX_ANSWER_MS = 1200.0


def http_json(url: str, payload: dict[str, Any] | None = None, timeout: float = 60) -> Any:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "")
    if "application/json" not in content_type:
        return {"_raw": body[:200].decode("utf-8", "replace"), "_content_type": content_type}
    return json.loads(body)


def read_pcm(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        if channels != 1 or width != 2:
            raise ValueError(f"样音必须是单声道 16bit，当前 channels={channels} sampwidth={width}")
        return handle.readframes(handle.getnframes()), handle.getframerate()


def percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * ratio
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def stream_once(
    base: str,
    pcm: bytes,
    rate: int,
    chunk_seconds: float,
    run_id: str,
    allow_empty: bool,
) -> dict[str, Any]:
    """按真实语速分片上传，返回收尾耗时、识别文本等。"""
    step = int(rate * 2 * chunk_seconds)
    chunks = [pcm[index : index + step] for index in range(0, len(pcm), step)]

    started = time.perf_counter()
    for index, chunk in enumerate(chunks):
        target = (index + 1) * chunk_seconds
        wait = target - (time.perf_counter() - started)
        if wait > 0:
            time.sleep(wait)
        http_json(
            f"{base}/api/m4/asr-chunk",
            {
                "run_id": run_id,
                "pcm_base64": base64.b64encode(chunk).decode("ascii"),
                "sample_rate": rate,
                "final": False,
            },
            timeout=30,
        )

    speech_end = time.perf_counter()
    tail = base64.b64encode(bytes(int(rate * 2 * 0.1))).decode("ascii")  # 100ms 静音补尾
    result = http_json(
        f"{base}/api/m4/asr-chunk",
        {"run_id": run_id, "pcm_base64": tail, "sample_rate": rate, "final": True},
        timeout=60,
    )
    finalize_ms = round((time.perf_counter() - speech_end) * 1000, 1)
    text = str(result.get("text", "")).strip()
    return {
        "run_id": run_id,
        "chunk_seconds": chunk_seconds,
        "chunks": len(chunks),
        "finalize_ms": finalize_ms,
        "server_elapsed_ms": result.get("elapsed_ms"),
        "text": text,
        "empty": not text,
        "allow_empty": allow_empty,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="语音链路自检（无需麦克风）")
    parser.add_argument("--base", default=DEFAULT_BASE, help="服务地址")
    parser.add_argument("--wav", default=str(DEFAULT_SAMPLE), help="16k 单声道样音")
    parser.add_argument("--chunk", type=float, default=0.3, help="分片时长（秒），与页面默认 0.3 一致")
    parser.add_argument("--repeat", type=int, default=1, help="同一分片大小重复几次（预热/稳定性）")
    parser.add_argument("--question", default="", help="问答用的问题；默认用识别文本")
    parser.add_argument("--max-finalize-ms", type=float, default=DEFAULT_MAX_FINALIZE_MS)
    parser.add_argument("--max-answer-ms", type=float, default=DEFAULT_MAX_ANSWER_MS)
    parser.add_argument("--allow-empty", action="store_true", help="识别为空也算通过（模型未就绪时排障用）")
    parser.add_argument("--json", default="", help="把结果写成 JSON 报告")
    parser.add_argument("--strict", action="store_true", help="保留，语义等同于默认的断言模式")
    args = parser.parse_args(argv)

    wav_path = Path(args.wav)
    if not wav_path.exists():
        print(f"[FAIL] 样音不存在：{wav_path}", file=sys.stderr)
        return 2
    try:
        pcm, rate = read_pcm(wav_path)
    except (ValueError, wave.Error) as exc:
        print(f"[FAIL] 样音不可用：{exc}", file=sys.stderr)
        return 2
    if rate != 16000:
        print(f"[FAIL] 样音采样率是 {rate}，请先转成 16000Hz 单声道 16bit", file=sys.stderr)
        return 2

    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    # 1) 服务在不在
    try:
        health = http_json(f"{args.base}/health", timeout=10)
        check("服务健康 /health", bool(health), json.dumps(health, ensure_ascii=False)[:120])
    except Exception as exc:
        print(f"[FAIL] 连不上 {args.base}：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("       先运行 scripts/start_demo.ps1，再重跑本脚本。", file=sys.stderr)
        return 2

    # 2) 语音能力与模型
    try:
        status = http_json(f"{args.base}/api/m4/voice-status", timeout=10)
        check(
            "Vosk 模型可用",
            bool(status.get("asr_available")),
            f"active_sessions={status.get('active_sessions')} max={status.get('max_sessions')}",
        )
    except Exception as exc:
        check("Vosk 模型可用", False, f"{type(exc).__name__}: {exc}")

    # 3) 流式识别收尾耗时（重复 N 次；第一次天然带模型冷启动）
    seconds = len(pcm) / (rate * 2)
    print(f"\n样音 {seconds:.2f}s，分片 {args.chunk}s，重复 {args.repeat} 次")
    runs: list[dict[str, Any]] = []
    for index in range(max(1, args.repeat)):
        run_id = f"probe_{int(time.time() * 1000)}_{index}"
        try:
            run = stream_once(args.base, pcm, rate, args.chunk, run_id, args.allow_empty)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            check(f"流式识别第 {index + 1} 次", False, f"HTTP {exc.code}: {body}")
            continue
        except Exception as exc:
            check(f"流式识别第 {index + 1} 次", False, f"{type(exc).__name__}: {exc}")
            continue
        runs.append(run)
        print(
            f"  第 {index + 1} 次：收尾 {run['finalize_ms']}ms，"
            f"服务端 {run['server_elapsed_ms']}ms，识别 {run['text']!r}"
        )
        check(
            f"收尾耗时 ≤ {args.max_finalize_ms:.0f}ms（第 {index + 1} 次）",
            run["finalize_ms"] <= args.max_finalize_ms,
            f"{run['finalize_ms']}ms",
        )
        if not run["allow_empty"]:
            check(f"识别文本非空（第 {index + 1} 次）", not run["empty"], run["text"] or "（空）")

    if runs:
        finalizes = [run["finalize_ms"] for run in runs]
        check(
            "收尾耗时中位数达标",
            statistics.median(finalizes) <= args.max_finalize_ms,
            f"p50={statistics.median(finalizes):.1f}ms "
            f"p95={percentile(finalizes, 0.95) or 0:.1f}ms "
            f"min={min(finalizes):.1f}ms max={max(finalizes):.1f}ms",
        )

    # 3.5) 二次整段识别：同一段音频用整段解码再识别一次，结果必须一致（更准的兜底路径）
    if runs:
        last_run_id = runs[-1]["run_id"]
        started = time.perf_counter()
        try:
            redo = http_json(
                f"{args.base}/api/m4/asr-redecode",
                {"run_id": last_run_id},
                timeout=60,
            )
            redo_ms = round((time.perf_counter() - started) * 1000, 1)
            redo_text = str(redo.get("text", "")).strip()
            print(f"\n二次整段识别：{redo_ms}ms，结果 {redo_text!r}")
            check("二次识别能拿回文字", bool(redo_text), redo_text or "（空）")
            first_text = runs[-1]["text"]
            check(
                "二次识别与流式结果一致（允许标点差异）",
                bool(redo_text) and (redo_text in first_text or first_text in redo_text),
                f"流式={first_text!r} 二次={redo_text!r}",
            )
        except Exception as exc:
            check("二次识别能拿回文字", False, f"{type(exc).__name__}: {exc}")

    # 3.6) 稳定性计数：空结果率、低置信度率
    try:
        metrics = http_json(f"{args.base}/api/m4/asr-metrics", timeout=10)
        empty_rate = metrics.get("empty_rate")
        print(
            f"\n稳定性计数：收尾 {metrics.get('finalize')} 次，空结果 {metrics.get('empty')} 次"
            f"（{empty_rate if empty_rate is not None else '—'}），"
            f"低置信度 {metrics.get('low_confidence')} 次，二次识别 {metrics.get('redecode')} 次"
        )
        check(
            "空结果率 ≤ 10%",
            empty_rate is None or empty_rate <= 0.1,
            f"{empty_rate}",
        )
    except Exception as exc:
        check("稳定性计数接口可用", False, f"{type(exc).__name__}: {exc}")

    # 4) 文字问答
    question = args.question.strip() or next((run["text"] for run in runs if run["text"]), "")
    answer_payload: dict[str, Any] = {}
    if question:
        started = time.perf_counter()
        try:
            answer_payload = http_json(
                f"{args.base}/api/m4/ask",
                {"session_id": "probe_voice", "question": question},
                timeout=60,
            )
            ask_ms = round((time.perf_counter() - started) * 1000, 1)
            answer = str(answer_payload.get("answer", ""))
            print(f"\n文字问答：{ask_ms}ms，问题 {question!r}，答案 {answer[:40]!r}")
            check("问答返回非空答案", bool(answer.strip()), answer[:80] or "（空）")
            check(
                f"问答耗时 ≤ {args.max_answer_ms:.0f}ms",
                ask_ms <= args.max_answer_ms,
                f"{ask_ms}ms",
            )
            evidence = answer_payload.get("evidence_pages") or []
            clips = answer_payload.get("video_clips") or []
            print(f"  证据页 {evidence}，视频片段 {len(clips)} 个")
        except Exception as exc:
            check("问答返回非空答案", False, f"{type(exc).__name__}: {exc}")
    else:
        print("\n跳过文字问答：没有可用的识别文本，也没有传 --question。")

    # 5) 延迟统计接口（现场要看达标比例）
    try:
        summary = http_json(f"{args.base}/api/latency/summary?days=0", timeout=10)
        check(
            "延迟统计接口可用",
            "pass_rate" in summary,
            f"有效 {summary.get('valid')} 次，达标 {summary.get('pass')} 次，比例 {summary.get('pass_rate')}",
        )
    except Exception as exc:
        check("延迟统计接口可用", False, f"{type(exc).__name__}: {exc}")

    failed = [item for item in checks if not item["ok"]]
    print("\n" + "=" * 60)
    print(f"结论：{len(checks) - len(failed)}/{len(checks)} 项通过" + ("" if not failed else "，失败项："))
    for item in failed:
        print(f"  - {item['name']}：{item['detail']}")

    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                {
                    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "base": args.base,
                    "wav": str(wav_path),
                    "chunk_seconds": args.chunk,
                    "max_finalize_ms": args.max_finalize_ms,
                    "max_answer_ms": args.max_answer_ms,
                    "runs": runs,
                    "checks": checks,
                    "passed": not failed,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"报告已写入：{target}")

    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())