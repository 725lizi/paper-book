from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path


CASES = {
    'official_zh': [(1, 505, 647), (9, 220, 397), (10, 265, 280)],
    'official_en': [(13, 490, 1150), (24, 680, 545), (28, 850, 750)],
}


def main() -> None:
    parser = argparse.ArgumentParser(description='Official picture-book object-catalog touch regression')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    root = args.package_root.resolve()
    sys.path.insert(0, str(root / 'src'))
    from ai_book_engine.m4.service import M4DemoService

    service = M4DemoService(root)
    rows = []
    for book_id, cases in CASES.items():
        for index, (page_no, x, y) in enumerate(cases, start=1):
            result = service.touch(f'touch-bench-{book_id}-{index}', page_no, x, y, book_id)
            rows.append({
                'book_id': book_id,
                'page_no': page_no,
                'x': x,
                'y': y,
                'target_name': result.get('target_name'),
                'contains_click': result['selected']['contains_click'],
                'selected_bbox': result['selected']['bbox'],
                'score': result['selected']['score'],
                'source': result.get('source', 'saliency'),
                'latency_ms': result['timing_ms']['total'],
            })
    report = {
        'scope': 'six curated official picture-book object clicks; not a hidden-set detection score',
        'cases': len(rows),
        'target_correct': sum(row['target_name'] is not None for row in rows),
        'contains_click_rate': round(sum(row['contains_click'] for row in rows) / len(rows), 4),
        'mean_latency_ms': round(statistics.fmean(row['latency_ms'] for row in rows), 2),
        'results': rows,
    }
    target = args.output or (root / 'artifacts' / 'official' / 'official_touch_benchmark.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'results'}, ensure_ascii=False, indent=2))
    print(target)


if __name__ == '__main__':
    main()
