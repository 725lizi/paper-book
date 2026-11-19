from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path


CASES = {
    'official_zh': [
        ('\u82b1\u82b1\u548c\u5c0f\u6ee1\u4e3a\u4ec0\u4e48\u5435\u67b6\uff1f', [6], ['\u8d23\u602a', '\u751f\u6c14']),
        ('\u57ce\u5821\u4e3a\u4ec0\u4e48\u4f1a\u5012\uff1f', [5], ['\u55b7\u568f', '\u5012\u4e0b']),
        ('\u82b1\u82b1\u751f\u65e5\u65f6\u4e3a\u4ec0\u4e48\u96be\u8fc7\uff1f', [8], ['\u4e0d\u5f00\u5fc3', '\u5c0f\u6ee1']),
        ('\u8c01\u628a\u751f\u65e5\u5361\u7247\u9001\u7ed9\u82b1\u82b1\uff1f', [9, 10], ['\u5361\u7247', '\u9ec4\u7c73\u56e2']),
        ('\u4e24\u4e2a\u4eba\u6700\u540e\u548c\u597d\u4e86\u5417\uff1f', [11, 12], ['\u597d\u670b\u53cb', '\u9053\u6b49']),
    ],
    'official_en': [
        ('Why is Kuan afraid of films?', [7], ['kuan', 'scary']),
        ('Who goes to the cinema?', [7, 20], ['kuan', 'dad']),
        ('What snack does the narrator like?', [13], ['snack']),
        ('What happens in the film?', [24, 25], ['karate', 'car']),
        ('Why does Dad not talk about the film at dinner?', [28], ['dad', 'asleep']),
    ],
}


def main() -> None:
    parser = argparse.ArgumentParser(description='官方绘本跨页问答基线')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--cases', type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.package_root / 'src'))
    from ai_book_engine.m4.service import M4DemoService

    service = M4DemoService(args.package_root)
    cases_path = args.cases or (args.output_dir / 'official_qa_cases.json')
    if cases_path.exists():
        payload = json.loads(cases_path.read_text(encoding='utf-8'))
        case_rows = [row for rows in payload['books'].values() for row in rows]
    else:
        case_rows = [
            {'query_id': f'{book_id}-{index:02d}', 'book_id': book_id, 'question': question, 'expected_pages': pages, 'must_contain': keywords}
            for book_id, cases in CASES.items()
            for index, (question, pages, keywords) in enumerate(cases, start=1)
        ]
    rows = []
    for index, case in enumerate(case_rows, start=1):
        book_id = case['book_id']
        question = case['question']
        expected_pages = case['expected_pages']
        expected_keywords = case['must_contain']
        started = time.perf_counter()
        result = service.ask_text(f'official-bench-{book_id}-{case.get("query_id", index)}', question, book_id)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        combined_answer = str(result.get('answer', '')).lower()
        rows.append({
            'query_id': case.get('query_id'),
            'book_id': book_id,
            'question': question,
            'expected_pages': expected_pages,
            'evidence_pages': result.get('evidence_pages', []),
            'answer': result.get('answer'),
            'answer_correct': all(keyword.lower() in combined_answer for keyword in expected_keywords),
            'evidence_correct': bool(set(expected_pages) & set(result.get('evidence_pages', []))),
            'latency_ms': latency_ms,
        })
    language_metrics = {}
    for book_id in sorted({row['book_id'] for row in rows}):
        book_rows = [row for row in rows if row['book_id'] == book_id]
        correct = sum(row['answer_correct'] for row in book_rows)
        evidence = sum(row['evidence_correct'] for row in book_rows)
        language_metrics[book_id] = {
            'cases': len(book_rows),
            'answer_correct': correct,
            'answer_accuracy': round(correct / len(book_rows), 4),
            'evidence_correct': evidence,
            'evidence_accuracy': round(evidence / len(book_rows), 4),
        }
    answer_correct = sum(row['answer_correct'] for row in rows)
    evidence_correct = sum(row['evidence_correct'] for row in rows)
    report = {
        'scope': 'official competition picture books: Building Blocks (zh) and Going to the Cinema (en)',
        'cases_file': str(cases_path.resolve()) if cases_path.exists() else None,
        'languages': language_metrics,
        'cases': len(rows),
        'answer_correct': answer_correct,
        'evidence_correct': evidence_correct,
        'answer_accuracy': round(answer_correct / len(rows), 4),
        'evidence_accuracy': round(evidence_correct / len(rows), 4),
        'latency_ms': {
            'mean': round(statistics.fmean(row['latency_ms'] for row in rows), 2),
            'p95': round(sorted(row['latency_ms'] for row in rows)[max(0, math.ceil(len(rows) * 0.95) - 1)], 2),
        },
        'results': rows,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / 'official_qa_benchmark.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    lines = [
        '# Official picture-book QA baseline',
        '',
        f'- Cases: {len(rows)}',
        f"- Answer accuracy: {report['answer_accuracy'] * 100:.1f}%",
        f"- Evidence page hit rate: {report['evidence_accuracy'] * 100:.1f}%",
        f"- Mean latency: {report['latency_ms']['mean']} ms",
        f"- P95 latency: {report['latency_ms']['p95']} ms",
    ]
    (args.output_dir / 'official_qa_benchmark.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
