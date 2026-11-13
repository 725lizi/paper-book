from __future__ import annotations

import base64
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..io_utils import write_json
from .service import M4DemoService


QA_CASES = [
    {'id': 'q01', 'question': '小兔朵朵带了什么？', 'pages': [1], 'terms': ['红雨伞']},
    {'id': 'q02', 'question': '谁在雨里发抖？', 'pages': [1], 'terms': ['小松鼠']},
    {'id': 'q03', 'question': '朵朵为什么把雨伞分给小松鼠？', 'pages': [1, 2], 'terms': ['发抖']},
    {'id': 'q04', 'question': '两个好朋友在哪里躲雨？', 'pages': [2], 'terms': ['大树下']},
    {'id': 'q05', 'question': '小松鼠送给朵朵什么礼物？', 'pages': [3], 'terms': ['松果']},
    {'id': 'q06', 'question': '雨停以后发生了什么？', 'pages': [3], 'terms': ['松果']},
    {'id': 'q07', 'question': '朵朵为什么笑了？', 'pages': [3], 'terms': ['松果']},
    {'id': 'q08', 'question': '故事一开始是什么天气？', 'pages': [1], 'terms': ['下雨']},
    {'id': 'q09', 'question': '雨伞是什么颜色？', 'pages': [1], 'terms': ['红雨伞']},
    {'id': 'q10', 'question': '小兔朵朵和小松鼠是什么关系？', 'pages': [2], 'terms': ['好朋友']},
]


def percentile(values: list[float], value: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(value * len(ordered)) - 1))
    return ordered[index]


def run_benchmark(package_root: Path, audio_wav: Path | None = None) -> dict[str, Any]:
    service = M4DemoService(package_root)
    text_latencies = []
    results = []
    for case in QA_CASES:
        result = service.ask_text('bench-' + case['id'], case['question'])
        answer = result.get('answer', '')
        evidence_ok = any(page in result.get('evidence_pages', []) for page in case['pages'])
        terms_ok = all(term in answer for term in case['terms'])
        text_latencies.append(result['timing_ms']['total'])
        results.append({
            'id': case['id'],
            'question': case['question'],
            'expected_pages': case['pages'],
            'expected_terms': case['terms'],
            'answer': answer,
            'evidence_pages': result.get('evidence_pages', []),
            'evidence_correct': evidence_ok,
            'answer_terms_correct': terms_ok,
            'correct': bool(evidence_ok and terms_ok),
            'latency_ms': result['timing_ms']['total'],
        })
    touch = service.touch('bench-touch', 1, 858, 574)
    voice_result = None
    if audio_wav and audio_wav.exists() and service.vosk_model.exists():
        audio_base64 = base64.b64encode(audio_wav.read_bytes()).decode('ascii')
        voice = service.ask_audio('bench-voice', audio_base64)
        voice_result = {
            'transcript': voice.get('original_question', ''),
            'answer': voice.get('answer', ''),
            'evidence_pages': voice.get('evidence_pages', []),
            'timing_ms': voice.get('timing_ms', {}),
        }
    correct_count = sum(row['correct'] for row in results)
    return {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'scope': '原创三页公开样图，非官方绘本最终成绩',
        'qa': {
            'cases': len(results),
            'correct': correct_count,
            'answer_accuracy': round(correct_count / len(results), 4),
            'evidence_accuracy': round(sum(row['evidence_correct'] for row in results) / len(results), 4),
            'latency_ms': {
                'mean': round(statistics.mean(text_latencies), 2),
                'p50': round(percentile(text_latencies, 0.50), 2),
                'p95': round(percentile(text_latencies, 0.95), 2),
            },
            'results': results,
        },
        'touch': {
            'target_name': touch.get('target_name'),
            'correct': touch.get('target_name') == '小蘑菇',
            'latency_ms': touch['timing_ms']['total'],
            'selected_bbox': touch['selected']['bbox'],
            'ambiguous': touch['ambiguous'],
        },
        'voice': voice_result or {
            'status': 'skipped',
            'reason': '音频样张或Vosk模型不存在',
        },
        'targets': {
            'answer_accuracy': 0.60,
            'speech_to_first_audio_seconds': 2.0,
        },
    }


def write_report(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    json_path = output_dir / 'm5_baseline.json'
    md_path = output_dir / 'm5_baseline.md'
    write_json(json_path, report)
    voice = report['voice']
    voice_ms = voice.get('timing_ms', {}).get('speech_total') if isinstance(voice, dict) else None
    qa = report['qa']
    touch = report['touch']
    scope = report['scope']
    correct = qa['correct']
    cases = qa['cases']
    p50 = qa['latency_ms']['p50']
    p95 = qa['latency_ms']['p95']
    touch_name = touch['target_name']
    touch_ms = touch['latency_ms']
    touch_correct = touch['correct']
    voice_display = str(voice_ms) if voice_ms is not None else '未运行'
    accuracy = qa['answer_accuracy'] * 100
    evidence_accuracy = qa['evidence_accuracy'] * 100
    lines = [
        '# M5基线评测',
        '',
        f'- 范围：{scope}',
        f'- 问答正确率：{accuracy:.1f}%（{correct}/{cases}）',
        f'- 证据命中率：{evidence_accuracy:.1f}%',
        f'- 文字问答延迟：P50 {p50} ms，P95 {p95} ms',
        f'- 触控：{touch_name}，{touch_ms} ms，正确={touch_correct}',
        f'- 语音链路：{voice_display} ms',
        '',
        '> 语音延迟是服务器收到音频到返回答案的时间；浏览器TTS在答案返回后立即开始，未计入本机音频设备起播延迟。',
    ]
    md_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return json_path, md_path



