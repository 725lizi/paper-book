from __future__ import annotations

import base64
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..io_utils import write_json
from .service import M4DemoService


ZH_QA_CASES = [
    {'id': 'zh01', 'question': '小兔朵朵带了什么？', 'pages': [1], 'terms': ['红雨伞']},
    {'id': 'zh02', 'question': '谁在雨里发抖？', 'pages': [1], 'terms': ['小松鼠']},
    {'id': 'zh03', 'question': '朵朵为什么把雨伞分给小松鼠？', 'pages': [1, 2], 'terms': ['发抖']},
    {'id': 'zh04', 'question': '两个好朋友在哪里躲雨？', 'pages': [2], 'terms': ['大树下']},
    {'id': 'zh05', 'question': '小松鼠送给朵朵什么礼物？', 'pages': [3], 'terms': ['松果']},
    {'id': 'zh06', 'question': '雨停以后发生了什么？', 'pages': [3], 'terms': ['松果']},
    {'id': 'zh07', 'question': '朵朵为什么笑了？', 'pages': [3], 'terms': ['松果']},
    {'id': 'zh08', 'question': '故事一开始是什么天气？', 'pages': [1], 'terms': ['下雨']},
    {'id': 'zh09', 'question': '雨伞是什么颜色？', 'pages': [1], 'terms': ['红雨伞']},
    {'id': 'zh10', 'question': '小兔朵朵和小松鼠是什么关系？', 'pages': [2], 'terms': ['好朋友']},
]

EN_QA_CASES = [
    {'id': 'en01', 'question': 'What did Duoduo bring?', 'pages': [1], 'terms': ['umbrella']},
    {'id': 'en02', 'question': 'Who was shivering in the rain?', 'pages': [1], 'terms': ['squirrel']},
    {'id': 'en03', 'question': 'Why did Duoduo share the umbrella?', 'pages': [1, 2], 'terms': ['share']},
    {'id': 'en04', 'question': 'Where did the friends shelter?', 'pages': [2], 'terms': ['big tree']},
    {'id': 'en05', 'question': 'What gift did Little Squirrel give Duoduo?', 'pages': [3], 'terms': ['acorn']},
    {'id': 'en06', 'question': 'What happened after the rain stopped?', 'pages': [3], 'terms': ['acorn']},
    {'id': 'en07', 'question': 'Why did Duoduo smile?', 'pages': [3], 'terms': ['acorn']},
    {'id': 'en08', 'question': 'What was the weather at the beginning?', 'pages': [1], 'terms': ['rain']},
    {'id': 'en09', 'question': 'What color was the umbrella?', 'pages': [1], 'terms': ['red']},
    {'id': 'en10', 'question': 'What is the relationship between Duoduo and Little Squirrel?', 'pages': [2], 'terms': ['friend']},
]


def percentile(values: list[float], value: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(value * len(ordered)) - 1))
    return ordered[index]


def _evaluate_language(service: M4DemoService, book_id: str, cases: list[dict[str, Any]]) -> dict[str, Any]:
    results = []
    latencies = []
    for case in cases:
        result = service.ask_text('bench-' + case['id'], case['question'], book_id)
        answer = result.get('answer', '')
        evidence_ok = any(page in result.get('evidence_pages', []) for page in case['pages'])
        terms_ok = all(term.lower() in answer.lower() for term in case['terms'])
        latencies.append(result['timing_ms']['total'])
        results.append({
            **case,
            'answer': answer,
            'evidence_pages': result.get('evidence_pages', []),
            'evidence_correct': evidence_ok,
            'answer_terms_correct': terms_ok,
            'correct': bool(evidence_ok and terms_ok),
            'latency_ms': result['timing_ms']['total'],
        })
    correct = sum(row['correct'] for row in results)
    return {
        'cases': len(results),
        'correct': correct,
        'answer_accuracy': round(correct / len(results), 4),
        'evidence_accuracy': round(sum(row['evidence_correct'] for row in results) / len(results), 4),
        'latency_ms': {
            'mean': round(statistics.mean(latencies), 2),
            'p50': round(percentile(latencies, 0.50), 2),
            'p95': round(percentile(latencies, 0.95), 2),
        },
        'results': results,
    }


def _voice_metric(service: M4DemoService, book_id: str, audio_path: Path | None) -> dict[str, Any]:
    model = service.vosk_models.get(book_id)
    if not audio_path or not audio_path.exists() or not model or not model.exists():
        return {'status': 'skipped', 'reason': 'audio sample or language ASR model missing'}
    audio_base64 = base64.b64encode(audio_path.read_bytes()).decode('ascii')
    voice = service.ask_audio('bench-voice-' + book_id, audio_base64, book_id)
    return {
        'status': 'ok',
        'transcript': voice.get('original_question', ''),
        'answer': voice.get('answer', ''),
        'evidence_pages': voice.get('evidence_pages', []),
        'timing_ms': voice.get('timing_ms', {}),
    }


def run_benchmark(
    package_root: Path,
    audio_wav: Path | None = None,
    en_audio_wav: Path | None = None,
) -> dict[str, Any]:
    service = M4DemoService(package_root)
    languages = {'zh': _evaluate_language(service, 'zh', ZH_QA_CASES)}
    if 'en' in service.books:
        languages['en'] = _evaluate_language(service, 'en', EN_QA_CASES)
    all_results = [row for metric in languages.values() for row in metric['results']]
    correct_count = sum(row['correct'] for row in all_results)
    combined = {
        'cases': len(all_results),
        'correct': correct_count,
        'answer_accuracy': round(correct_count / len(all_results), 4),
        'evidence_accuracy': round(sum(row['evidence_correct'] for row in all_results) / len(all_results), 4),
        'latency_ms': {
            'mean': round(statistics.mean(row['latency_ms'] for row in all_results), 2),
            'p50': round(percentile([row['latency_ms'] for row in all_results], 0.50), 2),
            'p95': round(percentile([row['latency_ms'] for row in all_results], 0.95), 2),
        },
        'results': all_results,
    }
    zh_touch = service.touch('bench-touch-zh', 1, 858, 574, 'zh')
    touches = {'zh': {
        'target_name': zh_touch.get('target_name'),
        'correct': zh_touch.get('target_name') == '小蘑菇',
        'latency_ms': zh_touch['timing_ms']['total'],
        'selected_bbox': zh_touch['selected']['bbox'],
    }}
    if 'en' in service.books:
        en_touch = service.touch('bench-touch-en', 1, 858, 574, 'en')
        touches['en'] = {
            'target_name': en_touch.get('target_name'),
            'correct': en_touch.get('target_name') == 'little mushroom',
            'latency_ms': en_touch['timing_ms']['total'],
            'selected_bbox': en_touch['selected']['bbox'],
        }
    voices = {
        'zh': _voice_metric(service, 'zh', audio_wav),
        'en': _voice_metric(service, 'en', en_audio_wav),
    }
    return {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'scope': '原创中英文三页样书，不是官方绘本或隐藏测试集成绩',
        'qa': combined,
        'languages': languages,
        'touch': touches,
        'voices': voices,
        'voice': voices['zh'],
        'targets': {
            'answer_accuracy': 0.60,
            'speech_to_first_audio_seconds': 2.0,
        },
    }


def write_report(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    json_path = output_dir / 'm5_baseline.json'
    md_path = output_dir / 'm5_baseline.md'
    write_json(json_path, report)
    qa = report['qa']
    lines = [
        '# M5中英文基线评测',
        '',
        f'- 范围：{report["scope"]}',
        f'- 总问答正确率：{qa["answer_accuracy"] * 100:.1f}%（{qa["correct"]}/{qa["cases"]}）',
        f'- 总证据命中率：{qa["evidence_accuracy"] * 100:.1f}%',
        f'- 文字问答延迟：P50 {qa["latency_ms"]["p50"]} ms，P95 {qa["latency_ms"]["p95"]} ms',
    ]
    for code, metric in report['languages'].items():
        lines.append(f'- {code} 正确率：{metric["answer_accuracy"] * 100:.1f}%（{metric["correct"]}/{metric["cases"]}）')
    for code, touch in report['touch'].items():
        lines.append(f'- {code} 触控：{touch["target_name"]}，{touch["latency_ms"]} ms，正确={touch["correct"]}')
    for code, voice in report['voices'].items():
        value = voice.get('timing_ms', {}).get('speech_total') if voice.get('status') == 'ok' else None
        lines.append(f'- {code} 语音链路：{value if value is not None else "未运行"} ms')
    lines.extend([
        '',
        '> 语音延迟是服务器收到音频到返回答案的时间；浏览器TTS首音设备延迟仍需在最终设备上实测。',
    ])
    md_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return json_path, md_path

