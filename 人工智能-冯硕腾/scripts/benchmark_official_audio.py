from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path


def normalized(text: str) -> str:
    text = unicodedata.normalize('NFKC', text).casefold()
    return ''.join(char for char in text if char.isalnum())


def load_script(path: Path) -> dict[str, str]:
    rows = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        match = re.match(r'^\s*(\d{2})\.\s*(.+?)\s*$', line)
        if match:
            rows[match.group(1)] = match.group(2)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description='用官方Query音频评测离线ASR')
    parser.add_argument('--audio-root', type=Path, required=True)
    parser.add_argument('--script-root', type=Path, required=True)
    parser.add_argument('--models-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from ai_book_engine.speech import recognize_vosk

    book_map = {
        '中文绘本01': ('zh', 'vosk-model-small-cn-0.22'),
        '英文绘本01': ('en', 'vosk-model-small-en-us-0.15'),
    }
    report = {'engine': 'vosk-small', 'books': {}}
    for book_name, (language, model_name) in book_map.items():
        script = load_script(args.script_root / f'{book_name}.txt')
        records = []
        for wav_path in sorted((args.audio_root / book_name).glob('*.wav')):
            ground_truth = script.get(wav_path.stem, '')
            result = recognize_vosk(wav_path, args.models_root / model_name)
            hypothesis = result['text']
            expected = normalized(ground_truth)
            actual = normalized(hypothesis)
            similarity = SequenceMatcher(None, expected, actual).ratio() if expected else 0.0
            records.append({
                'query_id': wav_path.stem,
                'ground_truth': ground_truth,
                'transcript': hypothesis,
                'similarity': round(similarity, 4),
                'exact_match': expected == actual,
            })
            print(f'{book_name} {wav_path.stem}: {hypothesis}', flush=True)
        report['books'][language] = {
            'book': book_name,
            'cases': len(records),
            'exact_match_rate': round(sum(row['exact_match'] for row in records) / len(records), 4),
            'mean_character_similarity': round(statistics.fmean(row['similarity'] for row in records), 4),
            'records': records,
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(args.output)


if __name__ == '__main__':
    main()
