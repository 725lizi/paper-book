"""统一 span 格式（浏览器 / 服务端共用一条时间线）。

一条 span 就是"某一次请求里，某个环节花了多久"的记录。跨端（浏览器录音、服务端 ASR、
服务端大模型、浏览器播放）用同一个 run_id 串起来，才能在报表里算出端到端延迟。

字段定义（v1）：
    v            格式版本，固定 1
    run_id       一次完整交互的 ID，跨端一致
    span_id      本条记录 ID
    parent_id    父 span（没有则为 null）
    name         环节名，取 STAGES 之一
    tier         browser / server / device
    start_ms     相对本次 run 起点的偏移（毫秒）
    dur_ms       本环节耗时（毫秒）
    status       ok / error / timeout / degraded
    attempt      第几次尝试（重试从 2 开始）
    ts_wall      墙钟时间（带时区），用于和日志/录屏对时
    attrs        附加信息：provider、model、合成标记 synthetic 等

    统计口径（2026-11-12 官方 FAQ 起）：
    - attrs.warmup=true 表示该 run 属于"预热"（提前加载模型/首次建连），整条 run
      不计入达标比例；报表按 run 过滤，同一个 run 里只要有一条 span 带标记即整条预热。
    - attrs.demo=true 表示该 run 是故障演示/自检（例如页面上的“模拟一次网络故障”），
      同样不计入统计，避免故意降级的样本污染真实比例。
    - 旧数据没有这两个字段时，全部按有效样本处理，保持向后兼容。

计时口径（2026-11-11 起，官方定义为「话音结束 → TTS 首音」）：
    整条 run 的主时钟是浏览器 performance.now()，因此 **start_ms 必须是从 run 起点
    算起的真实偏移**。早期探针页把所有 start_ms 写成 0，这类数据只能做单环节统计，
    不会参与 e2e_voice 计算（见 report.voice_latencies）。

    两个锚点：
    - speech_end：话音结束。按住说话=松开按钮的瞬间；自动 VAD=检测到静音结束。
      dur_ms 固定 0，attrs.marker=true。它本身不计入任何环节耗时。
    - playback 的 attrs.first_audio_at_ms：真正出声的时刻（start() + outputLatency）。
      报表用 first_audio_at_ms - speech_end.start_ms 得到 e2e_voice。

    之所以把"出声时刻"放在 attrs 而不是 playback.start_ms：playback.start_ms 仍表示
    "发起 TTS/播放请求"的偏移，dur_ms 表示"请求→出声"的耗时，这样分环节表依然可读，
    锚点也只有一个来源，避免同一字段两种语义。
"""

from __future__ import annotations

import re

from ..envfmt import iso, new_id, perf_ms

VERSION = 1

#: 固定环节名（顺序即典型链路顺序）。新增环节须同步 02_延迟埋点规范.md
STAGES = (
    "capture",        # 浏览器：开始采集到检测到人声
    "speech_end",     # 浏览器：话音结束（锚点，dur=0，不计入环节统计）
    "asr",            # 服务端：语音转文字
    "normalize",      # 服务端：口误/近音词归一化
    "retrieve",       # 服务端：视频内检索 / 知识检索
    "llm",            # 服务端：大模型生成
    "tts_first_byte", # 服务端：TTS 首包
    "tts_done",       # 服务端：TTS 合成完成
    "playback",       # 浏览器：发起播放 → 真正出声
    "render",         # 浏览器：画面更新
)

#: 只做时间标记、本身不耗时的环节（报表不按普通环节统计 p95）
MARKER_STAGES = ("speech_end",)

TIERS = ("browser", "server", "device")
STATUSES = ("ok", "error", "timeout", "degraded")

_NAME_RE = re.compile(r"^[a-z][a-z0-9_.]*$")
_REQUIRED = ("v", "run_id", "span_id", "name", "tier", "start_ms", "dur_ms", "status", "attempt")


def new_run_id() -> str:
    return new_id("run")


def new_span_id() -> str:
    return new_id("sp")


def make_span(
    name: str,
    run_id: str,
    *,
    tier: str = "server",
    start_ms: float = 0.0,
    dur_ms: float = 0.0,
    status: str = "ok",
    parent_id: str | None = None,
    attempt: int = 1,
    attrs: dict | None = None,
    span_id: str | None = None,
) -> dict:
    return {
        "v": VERSION,
        "run_id": run_id,
        "span_id": span_id or new_span_id(),
        "parent_id": parent_id,
        "name": name,
        "tier": tier,
        "start_ms": round(float(start_ms), 3),
        "dur_ms": round(float(dur_ms), 3),
        "status": status,
        "attempt": int(attempt),
        "ts_wall": iso(),
        "attrs": attrs or {},
    }


def validate_span(s: dict) -> list[str]:
    """返回错误列表；空列表表示合法。"""
    errors: list[str] = []
    if not isinstance(s, dict):
        return ["span 必须是 JSON 对象"]
    for k in _REQUIRED:
        if k not in s:
            errors.append(f"缺少字段 {k}")
    if errors:
        return errors

    if s.get("v") != VERSION:
        errors.append(f"v 必须是 {VERSION}")
    for k in ("run_id", "span_id"):
        if not isinstance(s[k], str) or not s[k].strip():
            errors.append(f"{k} 必须是非空字符串")
    name = s.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        errors.append("name 必须是形如 llm / tts_first_byte 的小写字母名")
    if s.get("tier") not in TIERS:
        errors.append(f"tier 必须是 {'/'.join(TIERS)}")
    if s.get("status") not in STATUSES:
        errors.append(f"status 必须是 {'/'.join(STATUSES)}")
    for k in ("start_ms", "dur_ms"):
        if not isinstance(s[k], (int, float)) or isinstance(s[k], bool):
            errors.append(f"{k} 必须是数字")
        elif s[k] < 0:
            errors.append(f"{k} 不能为负")
    if not isinstance(s.get("attempt"), int) or isinstance(s.get("attempt"), bool) or s["attempt"] < 1:
        errors.append("attempt 必须是 ≥1 的整数")
    if s.get("parent_id") is not None and not isinstance(s["parent_id"], str):
        errors.append("parent_id 必须是字符串或 null")
    if not isinstance(s.get("attrs", {}), dict):
        errors.append("attrs 必须是对象")
    return errors


def is_synthetic(spans: list[dict]) -> bool:
    return any(bool((s.get("attrs") or {}).get("synthetic")) for s in spans)


def is_warmup(span: dict) -> bool:
    """该 span 属于预热 run（提前加载模型/首次建连），整条 run 不计入统计。"""
    return bool((span.get("attrs") or {}).get("warmup"))


def is_demo(span: dict) -> bool:
    """该 span 属于故障演示/自检 run，不计入统计，避免故意降级的样本污染比例。"""
    return bool((span.get("attrs") or {}).get("demo"))



def is_marker(span: dict) -> bool:
    """标记型 span：只提供一个时间点，本身没有耗时（dur_ms 应为 0）。

    判据用环节名或显式的 attrs.marker，避免前端漏写 attrs 时把 speech_end
    当成 0ms 的普通环节混进 p95。
    """
    return span.get("name") in MARKER_STAGES or bool((span.get("attrs") or {}).get("marker"))


def first_audio_at_ms(span: dict) -> float | None:
    """从 playback span 里取"真正出声"的时刻（相对 run 起点的毫秒偏移）。

    优先读 attrs.first_audio_at_ms（链路实测写入）；兼容旧数据里
    attrs.phase == "first_audio" 且 start_ms 就是出声时刻的写法。
    取不到返回 None，由报表计入"锚点缺失"，绝不猜一个数字。
    """
    attrs = span.get("attrs") or {}
    val = attrs.get("first_audio_at_ms")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if attrs.get("phase") == "first_audio":
        val = span.get("start_ms")
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
    return None


def now_offset_ms(t0_perf: float) -> float:
    """相对 run 起点的偏移（毫秒）。"""
    return perf_ms() - t0_perf
