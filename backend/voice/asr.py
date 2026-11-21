"""语音转文字（ASR）：用 Vosk 把孩子说的话识别成文字。

大白话：孩子对着麦克风说话，这一模块把声音"听写"成文字，后面系统才能
根据文字去绘本里找答案。Vosk 是离线方案——模型下载到本机后，识别过程
不用联网、不用 API Key、不花钱，也保护隐私，而且结果稳定、可复现。

两个工程上的坑这里都处理了：
1. Vosk 的底层加载器读不懂含中文的路径，所以遇到中文路径会先复制到一个
   纯英文的临时目录再加载；
2. 模型加载比较慢，加载一次后会缓存复用，不会每次问答都重新读一遍。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np

from . import audio as audio_tools

#: 项目根目录（backend/voice 往上两级）
PROJECT_ROOT = Path(__file__).resolve().parents[2]
#: 默认使用的中文小模型目录名
DEFAULT_MODEL_NAME = "vosk-model-small-cn-0.22"


class ASRUnavailable(RuntimeError):
    """Vosk 没安装或模型找不到时抛出。"""


def _candidate_model_paths() -> list[Path]:
    """按优先级列出可能放模型的位置，第一个存在的就用它。"""
    candidates: list[Path] = []
    env_path = Path().cwd()  # 占位，环境变量单独处理
    import os

    env_value = os.environ.get("VOSK_MODEL_PATH")
    if env_value:
        candidates.append(Path(env_value))
    candidates.extend(
        [
            PROJECT_ROOT / "人工智能-冯硕腾" / "models" / DEFAULT_MODEL_NAME,
            PROJECT_ROOT / "models" / DEFAULT_MODEL_NAME,
            PROJECT_ROOT / "backend" / "voice" / "models" / DEFAULT_MODEL_NAME,
        ]
    )
    return candidates


def resolve_model_path(model_path: Optional[str] = None) -> Path:
    """找到实际存在的模型目录；找不到就报明确的错并给出下载提示。"""
    if model_path:
        path = Path(model_path)
        if not path.exists():
            raise ASRUnavailable(f"指定的 Vosk 模型不存在：{path}")
        return path

    for candidate in _candidate_model_paths():
        if candidate.exists():
            return candidate

    raise ASRUnavailable(
        "找不到 Vosk 中文模型，请先运行 人工智能-冯硕腾/models/download_models.py，"
        "或用环境变量 VOSK_MODEL_PATH 指定模型目录。"
    )


def model_available(model_path: Optional[str] = None) -> bool:
    """模型在不在（只看文件，不加载）。

    给演示页和自检脚本用：不在时把“语音不可用”提前显示出来，而不是等
    用户说完话才 503。
    """
    try:
        resolve_model_path(model_path)
        return True
    except ASRUnavailable:
        return False


def _ascii_safe(path: Path) -> Path:
    """路径含中文时，复制到纯英文临时目录，让 Vosk 的 C++ 加载器能读。"""
    resolved = path.resolve()
    if all(ord(char) < 128 for char in str(resolved)):
        return resolved
    digest = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:8]
    target = Path(tempfile.gettempdir()) / f"lingxi_vosk_{digest}"
    if not target.exists():
        shutil.copytree(resolved, target)
    return target


#: 已加载模型的缓存：键是原始模型路径，值是 Vosk Model 实例
_MODEL_CACHE: dict[str, Any] = {}


def get_model(model_path: Optional[str] = None) -> Any:
    """加载并缓存 Vosk 模型，重复调用复用同一个实例。"""
    original = resolve_model_path(model_path)
    key = str(original.resolve())
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]

    try:
        from vosk import Model, SetLogLevel
    except ImportError as exc:
        raise ASRUnavailable("未安装 vosk，请先 pip install vosk。") from exc

    SetLogLevel(-1)
    safe_path = _ascii_safe(original)
    _MODEL_CACHE[key] = Model(str(safe_path))
    return _MODEL_CACHE[key]


def recognize_pcm(
    pcm: np.ndarray,
    sample_rate: int = audio_tools.TARGET_RATE,
    model_path: Optional[str] = None,
) -> dict[str, Any]:
    """把 int16 的 PCM 数组识别成文字，返回文字和原始识别结果。"""
    from vosk import KaldiRecognizer

    pcm = np.asarray(pcm, dtype=np.int16)
    model = get_model(model_path)
    recognizer = KaldiRecognizer(model, sample_rate)
    recognizer.SetWords(True)

    # 按 4000 帧一段喂给识别器，收集每段结果
    chunk = 4000
    pieces: list[dict[str, Any]] = []
    for start in range(0, len(pcm), chunk):
        data = pcm[start : start + chunk].tobytes()
        if recognizer.AcceptWaveform(data):
            pieces.append(json.loads(recognizer.Result()))
    pieces.append(json.loads(recognizer.FinalResult()))

    # Vosk 中文结果字之间带空格，去掉空格拼成正常句子
    text = "".join(piece.get("text", "") for piece in pieces).replace(" ", "")
    return {"engine": "vosk-small-cn", "text": text, "raw": pieces}


def recognize_wav_bytes(
    wav_data: bytes,
    model_path: Optional[str] = None,
) -> dict[str, Any]:
    """识别一段 WAV 字节（已做格式校验），返回文字。"""
    pcm, rate = audio_tools.decode_wav_bytes(wav_data)
    return recognize_pcm(pcm, rate, model_path)


def recognize_wav_file(path: str, model_path: Optional[str] = None) -> dict[str, Any]:
    """识别一个 WAV 文件，返回文字。"""
    pcm, rate = audio_tools.read_wav(path)
    return recognize_pcm(pcm, rate, model_path)


def warm_up(model_path: Optional[str] = None) -> float:
    """提前把模型加载好，避免第一次问答时把时间花在加载上；返回加载耗时。"""
    started = time.perf_counter()
    get_model(model_path)
    return round((time.perf_counter() - started) * 1000, 2)
