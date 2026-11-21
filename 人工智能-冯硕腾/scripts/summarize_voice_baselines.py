from __future__ import annotations

import argparse
import json
from pathlib import Path


def _metrics(rows: list[dict]) -> dict:
    measured = [row for row in rows if not row.get('warmup')]
    cache_hits = [row for row in measured if row.get('tts_cache_hit')]
    cache_misses = [row for row in measured if not row.get('tts_cache_hit')]
    all_cache_misses = [row for row in rows if not row.get('tts_cache_hit')]
    cold_start = all_cache_misses[0] if all_cache_misses else None

    def rate(items: list[dict]) -> float:
        return round(len(items) / len(measured), 4) if measured else 0.0

    def mean(items: list[dict], key: str) -> float | None:
        values = [float(row.get(key, 0) or 0) for row in items]
        return round(sum(values) / len(values), 2) if values else None

    return {
        'all_runs': len(rows),
        'measured_runs': len(measured),
        'warmup_runs': len(rows) - len(measured),
        'measured_meets_2s': sum(bool(row.get('meets_2s_target')) for row in measured),
        'measured_meets_2s_rate': round(
            sum(bool(row.get('meets_2s_target')) for row in measured) / len(measured), 4
        ) if measured else 0.0,
        'cache_hit_runs': len(cache_hits),
        'cache_hit_rate': rate(cache_hits),
        'cache_hit_mean_first_audio_ms': mean(cache_hits, 'speech_end_to_first_audio_ms'),
        'cache_miss_runs': len(cache_misses),
        'cache_miss_rate': rate(cache_misses),
        'cache_miss_mean_first_audio_ms': mean(cache_misses, 'speech_end_to_first_audio_ms'),
        'all_cache_miss_runs': len(all_cache_misses),
        'cold_start': cold_start,
        'all_measured_mean_first_audio_ms': mean(measured, 'speech_end_to_first_audio_ms'),
    }


def _normalize_rows(payload: dict) -> list[dict]:
    rows = []
    for row in payload.get('runs', []):
        timing = row.get('timing_ms') or {}
        tts = row.get('tts') or {}
        rows.append({
            'run': row.get('run'),
            'warmup': bool(row.get('warmup')),
            'asr_text': row.get('asr_text'),
            'normalized_query': row.get('normalized_query'),
            'tts_cache_hit': bool(row.get('tts_cache_hit', tts.get('cache_hit'))),
            'speech_end_to_first_audio_ms': row.get(
                'first_audio_ms',
                timing.get('speech_end_to_first_audio', row.get('wall_ms')),
            ),
            'meets_2s_target': bool(row.get('meets_2s_target')),
        })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description='Split voice baselines by cold/cache status')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--pipeline', type=Path)
    parser.add_argument('--http', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    root = args.package_root.resolve()
    official = root / 'artifacts' / 'official'
    pipeline_path = args.pipeline or (official / 'real_voice_pipeline_baseline.json')
    http_path = args.http or (official / 'real_voice_http_baseline.json')
    pipeline = json.loads(pipeline_path.read_text(encoding='utf-8'))
    http = json.loads(http_path.read_text(encoding='utf-8'))
    report = {
        'scope': 'Historical voice baselines reclassified; cache hits are not cold-start results',
        'pipeline': _metrics(_normalize_rows(pipeline)),
        'http': _metrics(_normalize_rows(http)),
        'policy': {
            'cold_start': 'Any first run or cache miss; report separately.',
            'warm_cache_hit': 'Repeated answer with TTS cache hit; not a hidden-set/general latency result.',
            'target': 'Report measured cache-hit rate, cache-miss rate and all measured runs.',
        },
    }
    target = args.output or (official / 'voice_baseline_by_cache.json')
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
