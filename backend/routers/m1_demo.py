'''校赛演示路由：只读取M1公开样图的预计算结果，不依赖外部模型密钥。'''
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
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
}


def _read_json(path: Path) -> dict[str, Any] | list[Any]:
    if not path.exists():
        raise HTTPException(status_code=503, detail=f'演示产物不存在：{path.name}')
    return json.loads(path.read_text(encoding='utf-8'))


@router.get('/m1/demo', summary='M1公开样图演示数据')
async def m1_demo() -> dict[str, Any]:
    state = _read_json(ARTIFACTS / 'm1' / 'sample_book.json')
    qa = _read_json(ARTIFACTS / 'qa' / 'qa_results.json')
    touch = _read_json(ARTIFACTS / 'grounding' / 'click_result.json')
    speech = _read_json(ARTIFACTS / 'audio' / 'speech_validation.json')
    summary = _read_json(ARTIFACTS / 'reports' / 'acceptance_summary.json')
    pages = []
    for page in state['pages']:
        page_no = page['page_no']
        pages.append({
            'page_no': page_no,
            'image_url': f'/api/m1/assets/page-{page_no}',
            'text': page['text']['normalized'],
            'confidence_avg': page['text']['confidence_avg'],
            'quality_flags': page['text']['quality_flags'],
            'summary': page['visual_content']['summary'],
            'scene': page['scene'],
            'characters': page['characters'],
            'narrative_order': page['narrative_order'],
        })
    return {
        'mode': 'public-sample',
        'notice': '公开样图预计算结果；真实绘本与真实VLM待11-12说明会后接入',
        'book': state['book'],
        'metrics': {
            'page_count': len(pages),
            'character_count': len(state['story']['characters']),
            'event_count': len(state['story']['events']),
            'ocr_char_accuracy': summary.get('ocr_char_accuracy'),
            'qa_evidence_hit_rate': summary.get('qa_evidence_hit_rate'),
            'asr_char_similarity': summary.get('asr_char_similarity'),
        },
        'pages': pages,
        'sequence': state['story']['sequence'],
        'events': state['story']['events'],
        'qa': qa[:2],
        'touch': {
            'page_no': 1,
            'target': touch.get('ground_truth', {}).get('target', '小目标'),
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
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail='演示资产不存在')
    return FileResponse(path)

