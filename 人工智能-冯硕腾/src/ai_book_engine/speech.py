from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import tempfile
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any


async def synthesize_edge_tts(
    text: str,
    output_path: Path,
    voice: str = "zh-CN-XiaoxiaoNeural",
) -> None:
    import edge_tts

    output_path.parent.mkdir(parents=True, exist_ok=True)
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="-5%")
    await communicate.save(str(output_path))


def synthesize(text: str, output_path: Path) -> dict[str, Any]:
    asyncio.run(synthesize_edge_tts(text, output_path))
    return {
        "engine": "edge-tts",
        "voice": "zh-CN-XiaoxiaoNeural",
        "path": str(output_path.resolve()),
        "bytes": output_path.stat().st_size,
    }


def mp3_to_vosk_wav(mp3_path: Path, wav_path: Path, target_rate: int = 16000) -> None:
    import numpy as np
    import soundfile as sf

    audio, sample_rate = sf.read(mp3_path, dtype="float32", always_2d=False)
    if getattr(audio, "ndim", 1) > 1:
        audio = audio.mean(axis=1)
    if sample_rate != target_rate:
        duration = len(audio) / sample_rate
        target_count = int(duration * target_rate)
        source_x = np.linspace(0, duration, len(audio), endpoint=False)
        target_x = np.linspace(0, duration, target_count, endpoint=False)
        audio = np.interp(target_x, source_x, audio).astype(np.float32)
        sample_rate = target_rate
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def recognize_vosk(wav_path: Path, model_dir: Path) -> dict[str, Any]:
    from vosk import KaldiRecognizer, Model, SetLogLevel

    SetLogLevel(-1)
    model = _cached_vosk_model(str(model_dir.resolve()))
    with wave.open(str(wav_path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError("Vosk需要16-bit单声道WAV")
        recognizer = KaldiRecognizer(model, handle.getframerate())
        recognizer.SetWords(True)
        pieces = []
        while True:
            data = handle.readframes(4000)
            if not data:
                break
            if recognizer.AcceptWaveform(data):
                pieces.append(json.loads(recognizer.Result()))
        pieces.append(json.loads(recognizer.FinalResult()))
    text = "".join(piece.get("text", "") for piece in pieces)
    return {"engine": "vosk-small-cn", "text": text, "raw": pieces}


@lru_cache(maxsize=4)
def _cached_vosk_model(model_dir: str) -> Any:
    from vosk import Model

    safe_dir = _ascii_safe_model_dir(Path(model_dir))
    return Model(str(safe_dir))


def _ascii_safe_model_dir(model_dir: Path) -> Path:
    """Vosk's C++ loader may fail on Windows paths containing non-ASCII text."""

    resolved = model_dir.resolve()
    if all(ord(char) < 128 for char in str(resolved)):
        return resolved
    digest = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:8]
    target = Path(tempfile.gettempdir()) / f"woodpecker_vosk_{digest}"
    if not target.exists():
        shutil.copytree(resolved, target)
    return target

