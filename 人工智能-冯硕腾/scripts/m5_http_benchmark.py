from __future__ import annotations

import argparse
import base64
import json
import math
import statistics
import sys
import threading
import time
from pathlib import Path

import requests
import uvicorn


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(PACKAGE_ROOT / 'src'))


def pct(values: list[float], value: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(value * len(ordered)) - 1))
    return round(ordered[index], 2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--iterations', type=int, default=20)
    parser.add_argument('--voice-iterations', type=int, default=2)
    parser.add_argument(
        '--audio-wav',
        type=Path,
        default=PACKAGE_ROOT / 'artifacts' / 'm4' / 'm5_query_16k.wav',
    )
    parser.add_argument(
        '--en-audio-wav',
        type=Path,
        default=PACKAGE_ROOT / 'artifacts' / 'm4' / 'm5_query_en_16k.wav',
    )
    parser.add_argument(
        '--output',
        type=Path,
        default=PACKAGE_ROOT / 'artifacts' / 'm1' / 'm5_http_latency.json',
    )
    args = parser.parse_args()
    from backend.main import app
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=args.port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f'http://127.0.0.1:{args.port}'
    for _ in range(60):
        try:
            if requests.get(base_url + '/health', timeout=0.5).status_code == 200:
                break
        except requests.ConnectionError:
            time.sleep(0.1)
    text = []
    touch = []
    voice = []
    text_en = []
    for index in range(args.iterations):
        started = time.perf_counter()
        response = requests.post(
            base_url + '/api/m4/ask',
            json={'session_id': f'http-{index}', 'question': '小松鼠送给朵朵什么礼物？'},
            timeout=10,
        )
        response.raise_for_status()
        text.append((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        response = requests.post(
            base_url + '/api/m4/touch',
            json={'session_id': f'touch-{index}', 'page_no': 1, 'x': 858, 'y': 574},
            timeout=10,
        )
        response.raise_for_status()
        touch.append((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        response = requests.post(
            base_url + '/api/m4/ask',
            json={'session_id': f'http-en-{index}', 'question': 'What gift did Little Squirrel give Duoduo?', 'book_id': 'en'},
            timeout=10,
        )
        response.raise_for_status()
        text_en.append((time.perf_counter() - started) * 1000)
    if args.audio_wav.exists():
        audio = base64.b64encode(args.audio_wav.read_bytes()).decode('ascii')
        for index in range(args.voice_iterations):
            started = time.perf_counter()
            response = requests.post(
                base_url + '/api/m4/ask-audio',
                json={'session_id': f'voice-{index}', 'audio_base64': audio},
                timeout=30,
            )
            response.raise_for_status()
            voice.append((time.perf_counter() - started) * 1000)
    voice_en = []
    if args.en_audio_wav.exists():
        audio = base64.b64encode(args.en_audio_wav.read_bytes()).decode('ascii')
        for index in range(args.voice_iterations):
            started = time.perf_counter()
            response = requests.post(
                base_url + '/api/m4/ask-audio',
                json={'session_id': f'voice-en-{index}', 'audio_base64': audio, 'book_id': 'en'},
                timeout=30,
            )
            response.raise_for_status()
            voice_en.append((time.perf_counter() - started) * 1000)
    server.should_exit = True
    thread.join(timeout=5)
    report = {
        'text_ms': {'mean': round(statistics.mean(text), 2), 'p50': pct(text, 0.5), 'p95': pct(text, 0.95)},
        'text_ms_en': {'mean': round(statistics.mean(text_en), 2), 'p50': pct(text_en, 0.5), 'p95': pct(text_en, 0.95)},
        'touch_ms': {'mean': round(statistics.mean(touch), 2), 'p50': pct(touch, 0.5), 'p95': pct(touch, 0.95)},
        'voice_ms': {'samples': [round(value, 2) for value in voice], 'mean': round(statistics.mean(voice), 2) if voice else None},
        'voice_ms_en': {'samples': [round(value, 2) for value in voice_en], 'mean': round(statistics.mean(voice_en), 2) if voice_en else None},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

