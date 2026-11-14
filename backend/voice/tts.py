"""文字转语音（TTS）：用 edge-tts 把回答的文字合成成声音。

大白话：系统想好怎么回答孩子后，这一模块把文字"念出来"，生成一段 MP3。
edge-tts 用的是微软的在线语音，免费、不用自己买 API Key，声音自然、像真人，
而且能选温柔的女声、调整语速，适合给小朋友讲故事。

注意：它需要联网（把文字发到微软的服务换回声音），但不调用任何大语言模型，
也不按 token 收费。
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

#: 默认声音：晓晓，温柔女声，适合儿童伴读
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
#: 默认语速稍慢一点，孩子更容易听清
DEFAULT_RATE = "-5%"

_TTS_CACHE: "OrderedDict[tuple[str, str, str], bytes]" = OrderedDict()
_TTS_CACHE_LOCK = threading.Lock()
_TTS_CACHE_MAX_ITEMS = 64


class TTSUnavailable(RuntimeError):
    """edge-tts 没安装或联网失败时抛出。"""


def _run_coro(coro: Any) -> Any:
    """在同步代码里跑协程，兼容"已经处在事件循环里"的情况。

    大白话：脚本里直接跑时，没有事件循环，用 asyncio.run 就行；但 FastAPI
    的接口本身就跑在一个事件循环里，不能再嵌套 asyncio.run。这时把协程
    放到一个独立的新线程、用它自己的循环去跑，跑完再把结果拿回来，
    这样同一套同步代码在两种环境下都能用。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # 原样抛回调用方
            box["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


async def _collect_mp3(
    text: str, voice: str, rate: str
) -> tuple[bytes, float]:
    """调用 edge-tts，拼出完整 MP3，并记录第一个声音块多久到达。

    大白话：edge-tts 是一小段一小段把声音"流"回来的。这里一边把所有小段
    拼成完整 MP3，一边盯住第一个有声音的小段，记下它到达的时间——这就是
    "TTS 首音"，比等整段合成完更能反映孩子多快能听到第一个字。
    """
    try:
        import edge_tts
    except ImportError as exc:
        raise TTSUnavailable("未安装 edge-tts，请先 pip install edge-tts。") from exc

    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    chunks: list[bytes] = []
    first_ms = 0.0
    started = time.perf_counter()
    try:
        async for piece in communicate.stream():
            if piece.get("type") == "audio":
                if not chunks:
                    first_ms = round((time.perf_counter() - started) * 1000, 2)
                chunks.append(piece["data"])
    except Exception as exc:
        raise TTSUnavailable(f"语音合成失败：{type(exc).__name__}") from exc
    return b"".join(chunks), first_ms


def synthesize(
    text: str,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
) -> dict[str, Any]:
    if not text or not text.strip():
        raise ValueError('\u8981\u5408\u6210\u7684\u6587\u5b57\u4e0d\u80fd\u4e3a\u7a7a\u3002')

    key = (text.strip(), voice, rate)
    with _TTS_CACHE_LOCK:
        cached = _TTS_CACHE.get(key)
        if cached is not None:
            _TTS_CACHE.move_to_end(key)
    if cached is not None:
        return {
            'engine': 'edge-tts-cache',
            'voice': voice,
            'rate': rate,
            'audio_mp3': cached,
            'bytes': len(cached),
            'first_audio_ms': 0.0,
            'synthesize_ms': 0.0,
            'cache_hit': True,
        }

    started = time.perf_counter()
    audio, first_ms = _run_coro(_collect_mp3(text, voice, rate))
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    if not audio:
        raise TTSUnavailable('\u6ca1\u6709\u5408\u6210\u51fa\u4efb\u4f55\u58f0\u97f3\u3002')
    with _TTS_CACHE_LOCK:
        _TTS_CACHE[key] = audio
        _TTS_CACHE.move_to_end(key)
        while len(_TTS_CACHE) > _TTS_CACHE_MAX_ITEMS:
            _TTS_CACHE.popitem(last=False)
    return {
        'engine': 'edge-tts',
        'voice': voice,
        'rate': rate,
        'audio_mp3': audio,
        'bytes': len(audio),
        'first_audio_ms': first_ms,
        'synthesize_ms': elapsed_ms,
        'cache_hit': False,
    }

def synthesize_to_file(
    text: str,
    output_path: str,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
) -> dict[str, Any]:
    """合成并直接写成 MP3 文件，返回不含音频字节的信息。"""
    result = synthesize(text, voice=voice, rate=rate)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(result.pop("audio_mp3"))
    result["path"] = str(path.resolve())
    return result
