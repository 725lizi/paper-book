from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description='Run official M4 interaction command baseline')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--cases', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    root = args.package_root.resolve()
    sys.path.insert(0, str(root / 'src'))
    from ai_book_engine.m4.service import M4DemoService

    service = M4DemoService(root)
    cases_path = args.cases or (root / 'artifacts' / 'official' / 'interactive_command_cases.json')
    cases = json.loads(cases_path.read_text(encoding='utf-8'))['cases']
    rows = []
    for case in cases:
        started = time.perf_counter()
        result = service.ask_text(
            f"command-bench-{case['id']}",
            case['query'],
            case['book_id'],
        )
        action = result.get('action') or {}
        pages = action.get('pages') or result.get('evidence_pages') or []
        expected_page = case.get('expected_page')
        page_ok = expected_page is None or expected_page in pages
        rows.append({
            **case,
            'actual_action': action.get('type'),
            'actual_pages': pages,
            'action_ok': action.get('type') == case['expected_action'],
            'page_ok': page_ok,
            'correct': action.get('type') == case['expected_action'] and page_ok,
            'latency_ms': round((time.perf_counter() - started) * 1000, 2),
        })
    target = args.output or (root / 'artifacts' / 'official' / 'interactive_command_benchmark.json')
    report = {
        'scope': 'official M4 interaction commands; curated baseline, not hidden set',
        'cases': len(rows),
        'correct': sum(row['correct'] for row in rows),
        'accuracy': round(sum(row['correct'] for row in rows) / len(rows), 4),
        'mean_latency_ms': round(statistics.fmean(row['latency_ms'] for row in rows), 2),
        'results': rows,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('cases', 'correct', 'accuracy', 'mean_latency_ms')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
