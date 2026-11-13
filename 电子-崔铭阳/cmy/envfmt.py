"""通用小工具：路径、时间、JSONL 读写。全项目只依赖标准库。"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PKG_DIR)  # 电子-崔铭阳

#: 允许写入的运行期目录
LOGS = os.path.join(ROOT, "logs")
REPORTS = os.path.join(ROOT, "reports")
CONFIGS = os.path.join(ROOT, "configs")
WEB = os.path.join(ROOT, "web")


def path(*parts: str) -> str:
    """相对交付根目录拼路径。"""
    return os.path.join(ROOT, *parts)


def ensure_dir(p: str) -> str:
    os.makedirs(p, exist_ok=True)
    return p


def temp_dir(prefix: str = "cmy-") -> str:
    """工作区内的临时目录（logs/tmp）。

    刻意不用 tempfile.mkdtemp / 系统临时目录：受限运行环境（如容器、CI）下，
    mkdtemp 生成的目录可能不可写，而交付目录内的 logs/ 一定可写且已被忽略。
    """
    base = ensure_dir(os.path.join(LOGS, "tmp"))
    name = f"{prefix}{now_local().strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}"
    p = os.path.join(base, name)
    os.makedirs(p, exist_ok=True)
    return p


def rel(p: str) -> str:
    """转成相对交付根目录的短路径（用于报表展示）。"""
    try:
        return os.path.relpath(os.path.abspath(p), ROOT).replace("\\", "/")
    except ValueError:  # 不同盘符
        return p


def now_local() -> datetime:
    return datetime.now().astimezone()


def iso(dt: datetime | None = None) -> str:
    """带时区的 ISO 时间串，毫秒精度。"""
    dt = dt or now_local()
    return dt.isoformat(timespec="milliseconds")


def new_id(prefix: str = "") -> str:
    """短随机 ID，便于在日志里肉眼对照。"""
    raw = uuid.uuid4().hex[:12]
    return f"{prefix}-{raw}" if prefix else raw


def read_json(p: str, default=None):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def write_json(p: str, data) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(p)))
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)


def read_jsonl(p: str) -> tuple[list[dict], int]:
    """读取 JSONL；返回 (记录列表, 坏行数)。坏行不抛异常，交给报表标注。"""
    rows: list[dict] = []
    bad = 0
    if not os.path.exists(p):
        return rows, bad
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                bad += 1
    return rows, bad


class JsonlWriter:
    """线程安全的追加写；进程崩溃最多丢最后一行（读取侧会跳过坏行）。"""

    def __init__(self, p: str):
        self.path = p
        ensure_dir(os.path.dirname(os.path.abspath(p)))
        self._lock = None
        import threading  # 延迟导入，避免无谓开销

        self._lock = threading.Lock()

    def append(self, obj: dict) -> None:
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()

    def reset(self) -> None:
        with self._lock:
            with open(self.path, "w", encoding="utf-8"):
                pass


def human_ms(ms: float) -> str:
    """毫秒转人话：<1000 显示 ms，否则显示 s。"""
    if ms is None:
        return "-"
    if ms < 1000:
        return f"{ms:.1f} ms"
    return f"{ms / 1000:.2f} s"


def perf_ms() -> float:
    """高精度计时（单调时钟），用于耗时测量。"""
    return time.perf_counter() * 1000.0
