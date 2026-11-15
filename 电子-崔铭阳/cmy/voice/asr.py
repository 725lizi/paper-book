"""Vosk 离线中文 ASR：模型懒加载 + 进程内缓存，识别过程不联网。

模型目录默认 ``models/vosk-model-small-cn-0.22``（由 setup_real_voice.ps1 下载）。
没有安装 vosk 或模型缺失时，availability() 会给出明确原因，页面回退 mock。
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from .. import envfmt

DEFAULT_MODEL_DIR = "models/vosk-model-small-cn-0.22"
_MODEL_CACHE: dict[str, Any] = {}
_MODEL_LOCK = threading.Lock()


class ASRUnavailable(RuntimeError):
    """Vosk 未安装或模型缺失。"""


def _ascii_safe(path: Path) -> Path:
    """Vosk 的 C 加载器读不懂含中文的路径，遇到非 ASCII 路径时复制到英文目录。

    依次尝试 %LOCALAPPDATA%、系统临时目录、交付目录的上一级；跳过含中文的候选，
    避免某些启动方式把 TEMP 指到项目根（中文路径）后仍然加载失败。
    """
    try:
        str(path).encode("ascii")
        return path
    except UnicodeEncodeError:
        pass

    bases = [
        os.environ.get("LOCALAPPDATA"),
        tempfile.gettempdir(),
        str(Path(envfmt.ROOT).parent),
    ]
    errors: list[str] = []
    for raw in bases:
        if not raw:
            continue
        base = Path(raw)
        try:
            str(base).encode("ascii")
        except UnicodeEncodeError:
            continue
        cache = base / "cmy-vosk-model-small-cn-0.22"
        try:
            if not (cache / "am" / "final.mdl").exists():
                if cache.exists():
                    shutil.rmtree(cache, ignore_errors=True)
                cache.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(path, cache)
            return cache
        except Exception as exc:  # noqa: BLE001 - 换下一个候选目录
            errors.append(f"{base}: {type(exc).__name__}: {exc}")
    raise ASRUnavailable("Vosk 模型无法复制到英文路径：" + "；".join(errors))


def resolve_model_path(model_path: str | None = None) -> Path:
    raw = (model_path or os.environ.get("VOSK_MODEL_PATH") or DEFAULT_MODEL_DIR).strip()
    path = Path(raw)
    if not path.is_absolute():
        path = Path(envfmt.ROOT) / path
    return path


def availability(model_path: str | None = None) -> dict:
    """返回 {available, reason, model_path}，供 /api/config 和页面展示。"""
    path = resolve_model_path(model_path)
    if importlib.util.find_spec("vosk") is None:
        return {"available": False, "reason": "未安装 vosk（运行 deploy/scripts/setup_real_voice.ps1）", "model_path": str(path)}
    if not path.exists():
        return {"available": False, "reason": f"Vosk 模型不存在：{path}", "model_path": str(path)}
    if not (path / "am" / "final.mdl").exists() and not (path / "final.mdl").exists():
        return {"available": False, "reason": f"Vosk 模型目录不完整：{path}", "model_path": str(path)}
    return {"available": True, "reason": "", "model_path": str(path)}


def get_model(model_path: str | None = None) -> Any:
    path = resolve_model_path(model_path)
    key = str(path.resolve())
    # 预加载线程和第一次点击可能同时进来；不加锁会一边复制模型一边加载，报
    # "Failed to create a model"。这里串行化首次加载，后续直接命中缓存。
    with _MODEL_LOCK:
        if key in _MODEL_CACHE:
            return _MODEL_CACHE[key]
        try:
            import vosk  # type: ignore
        except ImportError as exc:
            raise ASRUnavailable("未安装 vosk，请先运行 deploy/scripts/setup_real_voice.ps1") from exc
        if not path.exists():
            raise ASRUnavailable(f"Vosk 模型不存在：{path}")
        vosk.SetLogLevel(-1)
        safe_path = _ascii_safe(path)
        try:
            _MODEL_CACHE[key] = vosk.Model(str(safe_path))
        except Exception as first_exc:  # noqa: BLE001
            # 中文路径会复制到临时目录；上次复制中断可能留下半个模型，删掉重试一次。
            if safe_path != path:
                shutil.rmtree(safe_path, ignore_errors=True)
                try:
                    safe_path = _ascii_safe(path)
                    _MODEL_CACHE[key] = vosk.Model(str(safe_path))
                    return _MODEL_CACHE[key]
                except Exception as second_exc:  # noqa: BLE001
                    raise ASRUnavailable(
                        f"Vosk 模型加载失败：{safe_path}。请确认模型已完整解压（am/final.mdl 存在），并重启服务；"
                        f"底层错误：{type(second_exc).__name__}: {second_exc}"
                    ) from second_exc
            raise ASRUnavailable(
                f"Vosk 模型加载失败：{safe_path}。请确认模型已完整解压（am/final.mdl 存在），并重启服务；"
                f"底层错误：{type(first_exc).__name__}: {first_exc}"
            ) from first_exc
        return _MODEL_CACHE[key]


def recognize_pcm(pcm: bytes, sample_rate: int = 16000, model_path: str | None = None) -> dict:
    """PCM 字节 -> 文本；每 4000 字节喂一次，最后取 FinalResult。"""
    rec = create_recognizer(sample_rate=sample_rate, model_path=model_path)
    for start in range(0, len(pcm), 4000):
        rec.AcceptWaveform(pcm[start:start + 4000])
    return finalize_recognizer(rec, sample_rate=sample_rate, model_path=model_path)


def create_recognizer(sample_rate: int = 16000, model_path: str | None = None) -> Any:
    """流式 ASR：页面边说边喂 PCM，每块调用 accept_chunk。"""
    model = get_model(model_path)
    import vosk  # type: ignore

    rec = vosk.KaldiRecognizer(model, int(sample_rate))
    rec.SetWords(False)
    return rec


def accept_chunk(rec: Any, pcm: bytes) -> str:
    """喂一块 PCM，返回当前 partial 文本（没有就空串）。"""
    if not pcm:
        return ""
    rec.AcceptWaveform(pcm)
    try:
        partial = json.loads(rec.PartialResult() or "{}")
    except Exception:  # noqa: BLE001
        return ""
    return "".join(str(partial.get("partial", "")).split())


def finalize_recognizer(rec: Any, sample_rate: int = 16000, model_path: str | None = None) -> dict:
    result = json.loads(rec.FinalResult() or "{}")
    text = "".join(str(result.get("text", "")).split())
    if not text:
        raise ASRUnavailable("没有识别出有效文字：请靠近麦克风、说清楚一点再试。")
    return {
        "text": text,
        "engine": "vosk-small-cn",
        "model": Path(resolve_model_path(model_path)).name,
        "sample_rate": int(sample_rate),
    }
