"""mock ASR：返回带词级时间戳的中文假转写。

词级时间戳是给后续「视频内检索 / 指着画面回答」用的：真 ASR 接进来之后，
这两个字段（words[].start_ms/end_ms）必须保留，否则定位能力会断。
"""

from __future__ import annotations

CANNED = [
    "这一页讲的是小兔子在森林里找到了一个大萝卜。",
    "为什么大萝卜比小兔子的身子还大呀？",
    "太阳出来了，森林里的小动物都醒了。",
    "小兔子最后把萝卜分给了哪些朋友呢？",
    "大树下面藏着谁，你能指给我看吗？",
    "这一页的颜色为什么比上一页暗一些？",
]


def _split_words(text: str, step_ms: int = 180) -> list[dict]:
    words = []
    t = 0
    i = 0
    while i < len(text):
        size = 2 if (i // 2) % 2 == 0 else 3
        piece = text[i : i + size]
        words.append({"w": piece, "start_ms": t, "end_ms": t + step_ms})
        t += step_ms
        i += size
    return words


def recognize(payload: dict | None = None) -> dict:
    payload = payload or {}
    seed = int(payload.get("duration_ms") or 0) + len(str(payload.get("audio") or ""))
    text = CANNED[seed % len(CANNED)]
    return {
        "success": True,
        "text": text,
        "confidence": round(0.88 + (seed % 9) / 100.0, 2),
        "words": _split_words(text),
        "model": "mock-asr-v0",
        "took_ms": round(120.0 + (seed % 90), 1),
    }
