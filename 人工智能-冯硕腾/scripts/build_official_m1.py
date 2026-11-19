from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description='Build M1 states from OCR plus reviewed page annotations')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--ocr-report', type=Path)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--live-vlm', action='store_true')
    parser.add_argument('--vlm-provider')
    parser.add_argument('--vlm-model')
    args = parser.parse_args()
    package_root = args.package_root.resolve()
    sys.path.insert(0, str(package_root / 'src'))
    from ai_book_engine.m1.pipeline import build_m1_from_ocr_report

    official = package_root / 'artifacts' / 'official'
    output_root = (args.output_dir or official).resolve()
    ocr_report = args.ocr_report or (official / 'official_ocr.json')
    for language in ('zh', 'en'):
        manifest = official / language / 'visual_manifest.json'
        output = output_root / language / 'm1_book_state.json'
        result = build_m1_from_ocr_report(
            manifest,
            ocr_report,
            output,
            live_vlm=args.live_vlm,
            vlm_provider=args.vlm_provider,
            vlm_model=args.vlm_model,
        )
        print(json.dumps({
            'language': language,
            'title': result['book']['title'],
            'pages': len(result['pages']),
            'characters': len(result['story']['characters']),
            'quality': result['quality']['status'],
        }, ensure_ascii=False))


if __name__ == '__main__':
    main()
