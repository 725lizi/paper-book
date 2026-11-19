from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


def summarize(path: Path) -> dict:
    state = json.loads(path.read_text(encoding='utf-8'))
    vlm = state.get('provenance', {}).get('vlm', {})
    pages = state.get('pages', [])
    confidences = [
        float(page.get('visual_content', {}).get('confidence') or 0.0)
        for page in pages
    ]
    return {
        'book': state.get('book', {}).get('title'),
        'pages': len(pages),
        'vlm_provider': vlm.get('provider'),
        'vlm_model': vlm.get('model'),
        'failure_count': vlm.get('failure_count', len(vlm.get('failures', []))),
        'latency_ms': {
            'mean': vlm.get('latency_ms', {}).get('mean'),
            'max': vlm.get('latency_ms', {}).get('max'),
        },
        'summary_present': sum(bool(page.get('visual_content', {}).get('summary')) for page in pages),
        'scene_present': sum(bool(page.get('scene')) for page in pages),
        'characters_present': sum(bool(page.get('characters')) for page in pages),
        'confidence_mean': round(statistics.fmean(confidences), 4) if confidences else 0.0,
        'review_pages': state.get('quality', {}).get('review_pages', []),
        'quality_status': state.get('quality', {}).get('status'),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='Summarize live VLM quality for official books')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    official = args.package_root.resolve() / 'artifacts' / 'official' / 'real_vlm_reviewed'
    report = {
        language: summarize(official / language / 'm1_book_state.json')
        for language in ('zh', 'en')
    }
    target = args.output or (args.package_root / 'artifacts' / 'official' / 'real_vlm_quality.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
