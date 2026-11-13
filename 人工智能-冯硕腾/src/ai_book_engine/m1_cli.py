from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .io_utils import write_json
from .m1.contracts import json_schema
from .m1.model_gateway import DeepSeekFlashModel
from .m1.pipeline import build_m1_from_manifest, build_m1_from_source
from .m4.benchmark import run_benchmark, write_report
from .m2.generator import build_story_package
from .sample_book import generate_english_sample_book, generate_sample_book


PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = PACKAGE_ROOT / 'artifacts' / 'samples' / 'manifest.json'
DEFAULT_M1_OUTPUT = PACKAGE_ROOT / 'artifacts' / 'm1'


def summary(result: dict) -> dict:
    return {
        'book_id': result['book']['book_id'],
        'pages': len(result['pages']),
        'characters': len(result['story']['characters']),
        'events': len(result['story']['events']),
        'quality': result['quality'],
        'vlm': result['provenance']['vlm'],
        'reasoning': result['provenance']['reasoning'],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='M1 OCR/VLM内容理解流水线')
    sub = parser.add_subparsers(dest='command', required=True)
    sample = sub.add_parser('sample', help='运行公开样图固定验证')
    sample.add_argument('--manifest', type=Path, default=DEFAULT_MANIFEST)
    sample.add_argument('--output', type=Path, default=DEFAULT_M1_OUTPUT / 'sample_book.json')
    ingest = sub.add_parser('ingest', help='处理真实PDF或图片目录')
    ingest.add_argument('--input', type=Path, required=True)
    ingest.add_argument('--output-dir', type=Path, default=DEFAULT_M1_OUTPUT)
    ingest.add_argument('--dpi', type=int, default=200)
    ingest.add_argument('--vlm-provider')
    ingest.add_argument('--vlm-model')
    schema = sub.add_parser('schema', help='导出M1 JSON Schema')
    schema.add_argument('--output', type=Path, default=DEFAULT_M1_OUTPUT / 'm1.schema.json')
    sub.add_parser('smoke-deepseek', help='验证DeepSeek-V4.1 Flash工厂配置')
    sub.add_parser('evaluation-status', help='显示评测接口准备状态')
    story = sub.add_parser('m2-build', help='生成儿童故事和分镜交接包')
    story.add_argument('--input-m1', type=Path, default=DEFAULT_M1_OUTPUT / 'sample_book.json')
    story.add_argument('--output-dir', type=Path, default=PACKAGE_ROOT / 'artifacts' / 'm2')
    story.add_argument('--no-deepseek', action='store_true')
    benchmark = sub.add_parser('m4-benchmark', help='运行M5基线评测')
    benchmark.add_argument(
        '--audio-wav',
        type=Path,
        default=PACKAGE_ROOT / 'artifacts' / 'm4' / 'm5_query_16k.wav',
    )
    benchmark.add_argument(
        '--audio-wav-en',
        type=Path,
        default=PACKAGE_ROOT / 'artifacts' / 'm4' / 'm5_query_en_16k.wav',
    )
    benchmark.add_argument('--output-dir', type=Path, default=DEFAULT_M1_OUTPUT)
    bilingual = sub.add_parser('bilingual-sample', help='生成并验证中英文公开样书')
    bilingual.add_argument('--output-dir', type=Path, default=PACKAGE_ROOT / 'artifacts' / 'bilingual')
    args = parser.parse_args()
    if args.command == 'sample':
        result = build_m1_from_manifest(args.manifest.resolve(), args.output.resolve())
        print(json.dumps(summary(result), ensure_ascii=False, indent=2))
        return
    if args.command == 'ingest':
        result = build_m1_from_source(
            args.input.resolve(), args.output_dir.resolve(), args.dpi,
            args.vlm_provider, args.vlm_model,
        )
        print(json.dumps(summary(result), ensure_ascii=False, indent=2))
        return
    if args.command == 'schema':
        write_json(args.output.resolve(), json_schema())
        print(args.output.resolve())
        return
    if args.command == 'm2-build':
        state = json.loads(args.input_m1.read_text(encoding='utf-8'))
        package = build_story_package(state, args.output_dir.resolve(), use_deepseek=not args.no_deepseek)
        print(json.dumps({
            'title': package['story']['title'],
            'shots': len(package['story']['shots']),
            'generator': package['generator'],
            'quality': package['quality'],
            'output_dir': str(args.output_dir.resolve()),
        }, ensure_ascii=False, indent=2))
        return
    if args.command == 'smoke-deepseek':
        try:
            model = DeepSeekFlashModel()
        except Exception as exc:
            print(json.dumps({
                'status': 'not_configured',
                'detail': f'{type(exc).__name__}: {exc}',
                'required_env': 'DEEPSEEK_API_KEY',
            }, ensure_ascii=False, indent=2))
            raise SystemExit(2)
        try:
            print(json.dumps(model.smoke(), ensure_ascii=False, indent=2))
        finally:
            model.close()
        return
    if args.command == 'm4-benchmark':
        report = run_benchmark(PACKAGE_ROOT, args.audio_wav.resolve(), args.audio_wav_en.resolve())
        json_path, md_path = write_report(report, args.output_dir.resolve())
        print(json.dumps({
            'json': str(json_path),
            'markdown': str(md_path),
            'answer_accuracy': report['qa']['answer_accuracy'],
            'touch_correct': all(item['correct'] for item in report['touch'].values()),
            'voices': report['voices'],
        }, ensure_ascii=False, indent=2))
        return
    if args.command == 'bilingual-sample':
        root = args.output_dir.resolve()
        zh_dir = root / 'zh'
        en_dir = root / 'en'
        zh_manifest = zh_dir / 'manifest.json'
        en_manifest = en_dir / 'manifest.json'
        generate_sample_book(zh_dir)
        generate_english_sample_book(en_dir)
        zh_result = build_m1_from_manifest(zh_manifest, root / 'zh_m1.json')
        en_result = build_m1_from_manifest(en_manifest, root / 'en_m1.json')
        print(json.dumps({
            'zh': {'pages': len(zh_result['pages']), 'chars': sum(len(p['text']['normalized']) for p in zh_result['pages'])},
            'en': {'pages': len(en_result['pages']), 'chars': sum(len(p['text']['normalized']) for p in en_result['pages'])},
            'output_dir': str(root),
        }, ensure_ascii=False, indent=2))
        return
    print(json.dumps({
        'status': 'pending',
        'endpoint_configured': bool(os.getenv('M1_EVALUATION_ENDPOINT')),
        'required_env': ['M1_EVALUATION_ENDPOINT', 'M1_EVALUATION_TOKEN'],
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

