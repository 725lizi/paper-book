"""语音基准测试：把“冷启动 / 缓存未命中 / 缓存命中 / 连续整段”分开统计。

为什么必须分开：
    服务端 TTS 命中本地缓存时首音接近 0ms，命中率不同会算出完全不同的“达标成绩”。
    把 cache-hit 的 619ms 当冷启动成绩，是自欺欺人，也是说明书最容易被打回的地方。

协议（与算法侧约定的口径一致）：
    1. 清缓存（TTS 缓存 + 流式会话）后，**冷启动 1 次**；
    2. 用**不同问题（不同答案）**跑 3 次，得到“缓存未命中”成绩；
    3. 用**同一个问题（同答案）**先预热 1 次，再跑 3 次，得到“缓存命中”成绩；
    4. 再连续跑 N 次（默认 10 次）整段链路，作为现场稳定性样本。

每次记录：ASR 原文、normalize 后文本、是否缓存命中、首音耗时、是否达标。

两种被测链路（自动识别）：
    full   —— `POST /api/m4/ask-voice-full`（服务端 ASR + edge-tts，含缓存标记，推荐）
    stream —— `POST /api/m4/asr-chunk` + `POST /api/m4/ask`（主链路，浏览器负责 TTS，
              脚本只能测到“话音结束 → 有答案”，首音/缓存标记记为 n/a）

用法：
    python scripts/probe_voice_baseline.py --wav a.wav --wav b.wav --wav c.wav
    python scripts/probe_voice_baseline.py --wav-dir data/test_voice/zh --book official_zh
    python scripts/probe_voice_baseline.py --stream-only --wav a.wav

退出码：0 = 协议跑完（不代表全部达标）；2 = 环境/参数问题。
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
DEFAULT_BASE = "http://127.0.0.1:8010"
DEFAULT_SAMPLE = ROOT / "人工智能-冯硕腾" / "artifacts" / "m4" / "m5_query_16k.wav"
TARGET_MS = 2000.0


def http_json(url: str, payload: dict[str, Any] | None = None, timeout: float = 120) -> tuple[Any, int]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}"), response.status
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except OSError:
            body = ""
        try:
            return json.loads(body), exc.code
        except json.JSONDecodeError:
            return {"detail": body}, exc.code
    except OSError as exc:  # 连接被重置/超时：不要抛出，交给调用方按“不可用”处理
        return {"detail": f"{type(exc).__name__}: {exc}"}, 0


def endpoint_exists(base: str, path: str) -> bool:
    """先用 openapi.json 判断接口在不在，避免往不存在的路由 POST 大文件（会 RST）。"""
    spec, status = http_json(f"{base}/openapi.json", timeout=10)
    if status != 200 or not isinstance(spec, dict):
        return False
    return path in (spec.get("paths") or {})


def read_wav(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError(f"{path.name} 必须是 16-bit 单声道")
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


def stream_round(base: str, wav: Path, question: str = "") -> dict[str, Any]:
    """主链路：按真实语速分片上传 → 收尾 → 文字问答；返回可记录的一行。"""
    pcm, rate = read_wav(wav)
    step = int(rate * 2 * 0.3)
    chunks = [pcm[index : index + step] for index in range(0, len(pcm), step)]
    run_id = f"base_{int(time.time() * 1000)}"
    started = time.perf_counter()
    for index, chunk in enumerate(chunks):
        wait = (index + 1) * 0.3 - (time.perf_counter() - started)
        if wait > 0:
            time.sleep(wait)
        http_json(
            f"{base}/api/m4/asr-chunk",
            {
                "run_id": run_id,
                "pcm_base64": base64.b64encode(chunk).decode("ascii"),
                "final": False,
            },
            timeout=30,
        )
    speech_end = time.perf_counter()
    final, status = http_json(
        f"{base}/api/m4/asr-chunk",
        {"run_id": run_id, "pcm_base64": base64.b64encode(bytes(3200)).decode("ascii"), "final": True},
        timeout=60,
    )
    finalize_ms = round((time.perf_counter() - speech_end) * 1000, 1)
    asr_text = str(final.get("text") or "").strip()
    row: dict[str, Any] = {
        "asr_raw": asr_text,
        "normalized": "",
        "cache_hit": None,
        "first_audio_ms": None,
        "finalize_ms": finalize_ms,
        "meets": None,
        "extra": f"HTTP {status}",
    }
    ask_question = question.strip() or asr_text
    if ask_question:
        ask, ask_status = http_json(
            f"{base}/api/m4/ask",
            {"session_id": "baseline", "question": ask_question},
            timeout=60,
        )
        row["normalized"] = str(ask.get("normalized_query") or ask.get("original_question") or ask_question)
        row["answer_ms"] = round((time.perf_counter() - speech_end) * 1000, 1)
        row["extra"] = f"HTTP {status}/{ask_status}，含问答"
        row["answer"] = str(ask.get("answer") or "")[:40]
    return row


def full_round(base: str, wav: Path, book_id: str) -> dict[str, Any] | None:
    """服务端整段链路（含 edge-tts 缓存）；接口不存在时返回 None。"""
    if not endpoint_exists(base, "/api/m4/ask-voice-full"):
        return None
    raw = wav.read_bytes()
    body, status = http_json(
        f"{base}/api/m4/ask-voice-full",
        {
            "session_id": "baseline-full",
            "book_id": book_id,
            "audio_base64": base64.b64encode(raw).decode("ascii"),
        },
        timeout=180,
    )
    if status == 404:
        return None
    timing = body.get("timing_ms") or {}
    qa = body.get("qa_detail") or {}
    tts = body.get("tts") or {}
    first_audio = timing.get("speech_end_to_first_audio")
    return {
        "asr_raw": str(body.get("original_question") or ""),
        "normalized": str(qa.get("normalized_query") or ""),
        "cache_hit": tts.get("cache_hit"),
        "first_audio_ms": first_audio,
        "finalize_ms": timing.get("asr"),
        "meets": body.get("meets_2s_target"),
        "answer": str(body.get("answer") or "")[:40],
        "extra": f"HTTP {status}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="语音基准测试（冷启动/缓存未命中/缓存命中/连续整段）")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--wav", action="append", default=[], help="样音，可多次指定；用于不同答案")
    parser.add_argument("--wav-dir", default="", help="从目录自动取前几个 wav")
    parser.add_argument("--book", default="official_zh", help="full 链路使用的书籍 ID")
    parser.add_argument("--miss", type=int, default=3, help="缓存未命中样本数")
    parser.add_argument("--hit", type=int, default=3, help="缓存命中样本数")
    parser.add_argument("--runs", type=int, default=10, help="连续整段次数")
    parser.add_argument("--stream-only", action="store_true", help="只测主链路（不测服务端 TTS 缓存）")
    parser.add_argument("--no-reset", action="store_true", help="不清缓存（不推荐）")
    parser.add_argument("--json", default="", help="结果 JSON 路径")
    parser.add_argument("--md", default="", help="结果 Markdown 路径")
    args = parser.parse_args(argv)

    wavs = [Path(item) for item in args.wav]
    if args.wav_dir:
        wavs += sorted(Path(args.wav_dir).glob("*.wav"))[: max(args.miss + 1, 4)]
    if not wavs:
        wavs = [DEFAULT_SAMPLE]
    missing = [str(path) for path in wavs if not path.exists()]
    if missing:
        print(f"[FAIL] 样音不存在：{missing}", file=sys.stderr)
        return 2

    health, status = http_json(f"{args.base}/health", timeout=10)
    if status != 200:
        print(f"[FAIL] 服务不可用（HTTP {status}），先运行 scripts/start_demo.ps1", file=sys.stderr)
        return 2

    # 1) 清缓存
    if not args.no_reset:
        reset, reset_status = http_json(f"{args.base}/api/m4/cache/reset", {})
        print(f"[reset] HTTP {reset_status}：{json.dumps(reset, ensure_ascii=False)}")
    else:
        print("[reset] 已跳过（--no-reset）")

    mode = "stream"
    rows: list[dict[str, Any]] = []
    if not args.stream_only:
        probe = full_round(args.base, wavs[0], args.book)
        if probe is None:
            print("[info] 服务端没有 /api/m4/ask-voice-full（算法侧分支未合并），改用主链路 stream 模式")
        else:
            mode = "full"
            rows.append({"category": "cold", "index": 1, "wav": wavs[0].name, **probe})
            print("[cold] 冷启动 1 次（服务端整段链路）完成")

    def record(category: str, index: int, wav: Path) -> None:
        if mode == "full":
            row = full_round(args.base, wav, args.book) or {}
        else:
            row = stream_round(args.base, wav)
        row.update({"category": category, "index": index, "wav": wav.name})
        rows.append(row)
        first_audio = row.get("first_audio_ms")
        print(
            f"[{category}] #{index} asr={row.get('asr_raw')!r} "
            f"normalize={row.get('normalized')!r} cache_hit={row.get('cache_hit')} "
            f"first_audio={first_audio} meets={row.get('meets')}"
        )

    # 2) 冷启动（full 模式上面已经记过一条；stream 模式在这里补记）
    if mode == "stream":
        record("cold", 1, wavs[0])

    # 3) 缓存未命中：不同样音（不同答案）
    for index in range(1, args.miss + 1):
        wav = wavs[min(index, len(wavs) - 1)]
        record("cache-miss", index, wav)

    # 3) 缓存命中：同一问题，先预热 1 次不计入，再跑 N 次
    if mode == "full":
        full_round(args.base, wavs[0], args.book)
    for index in range(1, args.hit + 1):
        record("cache-hit", index, wavs[0])

    # 4) 连续整段
    for index in range(1, args.runs + 1):
        record("runs", index, wavs[(index - 1) % len(wavs)])

    # 汇总
    summary: dict[str, Any] = {}
    for category in ("cold", "cache-miss", "cache-hit", "runs"):
        group = [row for row in rows if row.get("category") == category]
        values = [row["first_audio_ms"] for row in group if isinstance(row.get("first_audio_ms"), (int, float))]
        finalizes = [row["finalize_ms"] for row in group if isinstance(row.get("finalize_ms"), (int, float))]
        answers = [row["answer_ms"] for row in group if isinstance(row.get("answer_ms"), (int, float))]
        meets = [row for row in group if row.get("meets") is True]
        summary[category] = {
            "n": len(group),
            "measured": len(values),
            "pass": len(meets),
            "pass_rate": round(len(meets) / len(group), 4) if group else None,
            "p50_ms": round(percentile(values, 0.5), 1) if values else None,
            "p95_ms": round(percentile(values, 0.95), 1) if values else None,
            "finalize_p50_ms": round(percentile(finalizes, 0.5), 1) if finalizes else None,
            "answer_p50_ms": round(percentile(answers, 0.5), 1) if answers else None,
            "cache_hit_rate": (
                round(
                    sum(1 for row in group if row.get("cache_hit") is True)
                    / sum(1 for row in group if row.get("cache_hit") is not None),
                    4,
                )
                if any(row.get("cache_hit") is not None for row in group)
                else None
            ),
        }

    print("\n=== 汇总 ===")
    for category, item in summary.items():
        print(f"  {category}: {json.dumps(item, ensure_ascii=False)}")

    if args.md:
        target = Path(args.md)
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# 语音基准测试（冷启动 / 缓存未命中 / 缓存命中 / 连续整段）",
            "",
            f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"- 服务：{args.base}",
            f"- 链路：{'服务端整段（ASR+edge-tts，含缓存）' if mode == 'full' else '主链路流式（浏览器 TTS，首音脚本测不到）'}",
            "",
            "| 类别 | # | ASR 原文 | normalize 后 | 缓存命中 | 首音 ms | 收尾 ms | 达标 | 备注 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for row in rows:
            first_audio = row.get("first_audio_ms")
            lines.append(
                f"| {row.get('category')} | {row.get('index')} | {row.get('asr_raw') or ''} | "
                f"{row.get('normalized') or ''} | {row.get('cache_hit')} | "
                f"{'n/a' if first_audio is None else first_audio} | "
                f"{row.get('finalize_ms') if row.get('finalize_ms') is not None else ''} | "
                f"{'n/a' if row.get('meets') is None else row.get('meets')} | {row.get('extra') or ''} |"
            )
        lines += ["", "## 汇总", "", "| 类别 | 次数 | 实测首音 | 达标 | 达标率 | p50 | p95 | 收尾p50 | 有答案p50 | 缓存命中率 |", "|---|---|---|---|---|---|---|---|---|---|"]
        for category, item in summary.items():
            lines.append(
                f"| {category} | {item['n']} | {item['measured']} | {item['pass']} | "
                f"{item['pass_rate']} | {item['p50_ms']} | {item['p95_ms']} | "
                f"{item['finalize_p50_ms']} | {item['answer_p50_ms']} | {item['cache_hit_rate']} |"
            )
        lines.append("")
        lines.append("> 说明：cache-hit 的首音接近 0ms 是**缓存**带来的，不能当冷启动成绩；")
        lines.append("> 冷启动必须清缓存后单独统计。主链路（stream）的首音由浏览器播报，脚本侧记为 n/a。")
        target.write_text("\n".join(lines), encoding="utf-8")
        print(f"报告已写入：{target}")

    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"mode": mode, "summary": summary, "rows": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"JSON 已写入：{target}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())