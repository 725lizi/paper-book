from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient


def main() -> None:
    parser = argparse.ArgumentParser(description='Verify the configured real LLM through /api/chat')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not os.getenv('DEEPSEEK_API_KEY'):
        raise SystemExit('DEEPSEEK_API_KEY is not configured')
    from backend.main import app

    client = TestClient(app)
    rows = []
    for index in range(args.runs):
        started = time.perf_counter()
        response = client.post(
            '/api/chat',
            json={'messages': [{'role': 'user', 'content': 'Reply with exactly: MODEL_OK'}]},
        )
        rows.append({
            'run': index + 1,
            'status': response.status_code,
            'latency_ms': round((time.perf_counter() - started) * 1000, 2),
            'content': response.json().get('content') if response.status_code == 200 else None,
            'detail': response.json().get('detail') if response.status_code != 200 else None,
        })
    report = {'api': 'POST /api/chat', 'provider': 'deepseek', 'runs': rows}
    target = args.output or (args.package_root / 'artifacts' / 'official' / 'real_llm_smoke.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
