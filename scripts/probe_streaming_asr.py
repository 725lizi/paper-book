"""没有麦克风时验证流式识别：按真实语速把样音分片喂给服务，量“话音结束→最终文本”。

用途：
    现场/答辩前想确认“流式识别是不是真的把识别耗时挪到了说话过程中”，
    或者换机器后验证 ASR 是否正常，都可以跑这个脚本。它模拟页面按 0.3 秒
    一片上传的节奏（真实语速），最后量出收尾耗时和问答耗时。

用法：
    python scripts/probe_streaming_asr.py
    python scripts/probe_streaming_asr.py --wav 某个16k单声道.wav --chunk 0.3
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLE = ROOT / "人工智能-冯硕腾" / "artifacts" / "m4" / "m5_query_16k.wav"
DEFAULT_BASE = "http://127.0.0.1:8010"


def post(base: str, path: str, payload: dict, timeout: float = 60) -> dict:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        return json.loads(urllib.request.urlopen(request, timeout=timeout).read())
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8')[:300]}", file=sys.stderr)
        raise


def read_pcm(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as handle:
        return handle.readframes(handle.getnframes()), handle.getframerate()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="流式识别收尾耗时实测")
    parser.add_argument("--wav", default=str(DEFAULT_SAMPLE))
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--chunk", type=float, default=0.3, help="分片时长（秒），与页面默认一致")
    parser.add_argument("--question", default="", help="指定问答问题；默认用识别结果")
    args = parser.parse_args(argv)

    pcm, rate = read_pcm(Path(args.wav))
    if rate != 16000:
        print(f"样音采样率 {rate} 不是 16k，请先转成 16kHz 单声道", file=sys.stderr)
        return 2
    seconds = len(pcm) / (rate * 2)
    step = int(rate * 2 * args.chunk)
    chunks = [pcm[i : i + step] for i in range(0, len(pcm), step)]

    run_id = f"probe_{int(time.time())}"
    print(f"样音 {seconds:.2f}s，共 {len(chunks)} 片，每片 {args.chunk}s")

    started = time.perf_counter()
    for index, chunk in enumerate(chunks):
        target = (index + 1) * args.chunk
        wait = target - (time.perf_counter() - started)
        if wait > 0:
            time.sleep(wait)
        post(
            args.base,
            "/api/m4/asr-chunk",
            {"run_id": run_id, "pcm_base64": base64.b64encode(chunk).decode("ascii"), "final": False},
            timeout=30,
        )

    speech_end = time.perf_counter()
    tail = base64.b64encode(bytes(3200)).decode("ascii")  # 100ms 静音补尾
    result = post(args.base, "/api/m4/asr-chunk", {"run_id": run_id, "pcm_base64": tail, "final": True})
    finalize_ms = (time.perf_counter() - speech_end) * 1000
    print(f"识别结果：{result.get('text', '')!r}")
    print(f"收尾（话音结束 → 最终文本）= {finalize_ms:.0f}ms，服务端 elapsed={result.get('elapsed_ms')}ms")

    question = args.question or str(result.get("text", "")).strip()
    if question:
        started = time.perf_counter()
        answer = post(args.base, "/api/m4/ask", {"session_id": "probe_voice", "question": question})
        ask_ms = (time.perf_counter() - started) * 1000
        print(f"文字问答 = {ask_ms:.0f}ms，答案：{str(answer.get('answer', ''))[:40]}…")
        print(f"合计（话音结束 → 有答案）= {finalize_ms + ask_ms:.0f}ms；再加浏览器 TTS 起播约 150~300ms 就是 e2e")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())