'''校赛演示路由：只读取M1公开样图的预计算结果，不依赖外部模型密钥。'''
from __future__ import annotations

import json
import re
import difflib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse


router = APIRouter(tags=['m1-demo'])
REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = REPO_ROOT / '人工智能-冯硕腾'
ARTIFACTS = PACKAGE_ROOT / 'artifacts'
ASSETS = {
    'page-1': ARTIFACTS / 'samples' / 'page_01.png',
    'page-2': ARTIFACTS / 'samples' / 'page_02.png',
    'page-3': ARTIFACTS / 'samples' / 'page_03.png',
    'touch-overlay': ARTIFACTS / 'grounding' / 'click_result.png',
    'sample-pdf': ARTIFACTS / 'm1' / 'sample_book.pdf',
    'book-en-page-1': ARTIFACTS / 'bilingual' / 'en' / 'page_01.png',
    'book-en-page-2': ARTIFACTS / 'bilingual' / 'en' / 'page_02.png',
    'book-en-page-3': ARTIFACTS / 'bilingual' / 'en' / 'page_03.png',
}


def _read_json(path: Path) -> dict[str, Any] | list[Any]:
    if not path.exists():
        raise HTTPException(status_code=503, detail=f'演示产物不存在：{path.name}')
    return json.loads(path.read_text(encoding='utf-8'))


@router.get('/m1/demo', summary='M1绘本内容理解演示数据')
async def m1_demo(book_id: str = Query('zh', pattern='^(zh|en|official_zh|official_en)$')) -> dict[str, Any]:
    state_paths = {
        'zh': ARTIFACTS / 'm1' / 'sample_book.json',
        'en': ARTIFACTS / 'bilingual' / 'en_m1.json',
        'official_zh': ARTIFACTS / 'official' / 'zh' / 'm1_book_state.json',
        'official_en': ARTIFACTS / 'official' / 'en' / 'm1_book_state.json',
    }
    state_path = state_paths[book_id]
    state = _read_json(state_path)
    is_official = book_id.startswith('official_')
    if is_official:
        language = book_id.removeprefix('official_')
        qa = []
        accuracy = sum(float(page['text']['confidence_avg']) for page in state['pages']) / len(state['pages'])
        qa_evidence = None
        asr_report = _read_json(ARTIFACTS / 'official' / 'official_asr_benchmark.json')
        asr_similarity = asr_report['books'][language]['mean_character_similarity']
    else:
        qa = _read_json(ARTIFACTS / 'qa' / 'qa_results.json') if book_id == 'zh' else []
        if book_id == 'en':
            manifest = _read_json(ARTIFACTS / 'bilingual' / 'en' / 'manifest.json')
            accuracy = sum(
                difflib.SequenceMatcher(
                    None,
                    manifest['pages'][index]['text'],
                    page['text']['normalized'],
                ).ratio()
                for index, page in enumerate(state['pages'])
            ) / len(state['pages'])
            qa_evidence = None
            asr_similarity = None
        else:
            summary = _read_json(ARTIFACTS / 'reports' / 'acceptance_summary.json')
            accuracy = summary.get('ocr_char_accuracy')
            qa_evidence = summary.get('qa_evidence_hit_rate')
            asr_similarity = summary.get('asr_char_similarity')
    touch = _read_json(ARTIFACTS / 'grounding' / 'click_result.json')
    speech = _read_json(ARTIFACTS / 'audio' / 'speech_validation.json')
    pages = []
    for page in state['pages']:
        page_no = page['page_no']
        if is_official:
            image_url = f'/api/m1/assets/official-{language}-page-{page_no}'
        elif book_id == 'zh':
            image_url = f'/api/m1/assets/page-{page_no}'
        else:
            image_url = f'/api/m1/assets/book-en-page-{page_no}'
        pages.append({
            'page_no': page_no,
            'image_url': image_url,
            'text': page['text']['normalized'],
            'confidence_avg': page['text']['confidence_avg'],
            'quality_flags': page['text']['quality_flags'],
            'summary': page['visual_content']['summary'],
            'scene': page['scene'],
            'characters': page['characters'],
            'narrative_order': page['narrative_order'],
            'hotspots': page.get('hotspots', []),
        })
    return {
        'mode': f'official-book-{language}' if is_official else f'public-sample-{book_id}',
        'book_id': book_id,
        'notice': '官方绘本已通过OCR、角色统一和页级结构化；视觉模型离线标注结果需在配置API后实机复核',
        'book': state['book'],
        'metrics': {
            'page_count': len(pages),
            'character_count': len(state['story']['characters']),
            'event_count': len(state['story']['events']),
            'ocr_char_accuracy': accuracy,
            'qa_evidence_hit_rate': qa_evidence,
            'asr_char_similarity': asr_similarity,
        },
        'pages': pages,
        'sequence': state['story']['sequence'],
        'events': state['story']['events'],
        'qa': qa[:2] if isinstance(qa, list) else [],
        'touch': {
            'page_no': 1,
            'target': touch.get('ground_truth', {}).get('target', '画面目标'),
            'bbox': touch['selected']['bbox'],
            'confidence': touch['selected']['score'],
            'iou': touch.get('ground_truth_iou'),
            'overlay_url': '/api/m1/assets/touch-overlay',
        },
        'speech': {
            'tts_status': speech.get('tts', {}).get('engine'),
            'asr_status': speech.get('asr', {}).get('status'),
            'similarity': speech.get('asr', {}).get('char_similarity'),
        },
        'provenance': state['provenance']['vlm'],
    }


@router.get('/m1/assets/{asset_name}', summary='M1固定演示资产')
async def m1_asset(asset_name: str) -> FileResponse:
    path = ASSETS.get(asset_name)
    if path is None and asset_name.startswith('official-'):
        match = re.fullmatch(r'official-(zh|en)-page-([0-9]+)', asset_name)
        if match:
            language, page_no = match.groups()
            path = ARTIFACTS / 'official' / language / 'pages' / f'page_{int(page_no):04d}.jpg'
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail='演示资产不存在')
    return FileResponse(path)

