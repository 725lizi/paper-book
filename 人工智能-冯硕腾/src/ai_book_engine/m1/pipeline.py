from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..io_utils import write_json
from ..ocr import recognize_with_rapidocr
from .analysis import CharacterRegistry, assess_text_quality
from .contracts import SCHEMA_VERSION, json_schema, validate_book_state
from .ingest import SourcePage, load_source_pages
from .model_gateway import DeepSeekFlashModel, GatewayVisionModel


class FixtureVisionModel:
    metadata = {'provider': 'fixture', 'model': 'manifest-ground-truth'}

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.pages = {int(p['page_no']): p for p in manifest['pages']}

    def understand_page(self, image_path: Path, page_no: int, ocr_text: str) -> dict[str, Any]:
        page = self.pages[page_no]
        return {
            'summary': page.get('summary', ''),
            'scene': {'name': page.get('scene', ''), 'objects': page.get('objects', [])},
            'visible_text': ocr_text,
            'characters': [
                {
                    'name': name,
                    'aliases': [],
                    'appearance': name,
                    'action': page.get('action', ''),
                    'emotion': page.get('emotion', ''),
                    'bbox': None,
                    'confidence': 0.9,
                }
                for name in page.get('characters', [])
            ],
            'objects': page.get('objects', []),
            'relations': [],
            'events': [{'summary': page.get('summary', ''), 'characters': page.get('characters', [])}],
            'confidence': 0.9,
        }

    def close(self) -> None:
        return None


def _book_id(value: str) -> str:
    digest = hashlib.sha1(value.encode('utf-8')).hexdigest()[:10]
    return f'book_{digest}'


def _clean_embedded_story(text: str) -> str:
    value = re.sub(r'\r\n?', '\n', text or '')
    for marker in ('\u6c49\u5b57\u6e90\u6d41', '\u9605\u8bfb\u6307\u5bfc'):
        if marker in value:
            value = value.split(marker, 1)[0]
    kept = []
    blocked = ('\u4ec5\u4f9b\u7b2c\u4e8c\u5c4a', '\u8d5b\u9898\u53c2\u8d5b', '\u8bf7\u52ff\u5916\u4f20', '\u4eba\u5de5\u667a\u80fd+', '\u7eb8\u4e66\u667a\u4f34')
    for line in value.splitlines():
        line = line.strip()
        if line and not any(marker in line for marker in blocked):
            kept.append(re.sub(r'\s+', ' ', line))
    return ' '.join(kept).strip()


def _coerce_visible_text(value: Any) -> str:
    """把视觉模型返回的 visible_text 统一成字符串。

    真实模型输出不稳定：可能是字符串、字符串数组（每行一条），
    也可能是带 text/content 字段的对象数组；manifest 真值则是字符串。
    """
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ('text', 'content', 'value', 'name'):
            if value.get(key):
                return _coerce_visible_text(value[key])
        return ''
    if isinstance(value, (list, tuple)):
        parts = [_coerce_visible_text(item) for item in value]
        return '\n'.join(part for part in parts if part)
    return str(value)


def _normalize_character_rows(visual: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in visual.get('characters', []) or []:
        if isinstance(item, str):
            rows.append({'name': item, 'confidence': 0.0})
        elif isinstance(item, dict):
            rows.append(item)
    return rows


def _event_rows(page_no: int, visual: dict[str, Any], characters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events = visual.get('events') or [{'summary': visual.get('summary', '')}]
    rows = []
    for index, event in enumerate(events, start=1):
        if isinstance(event, str):
            event = {'summary': event}
        rows.append(
            {
                'event_id': f'P{page_no:03d}_E{index:02d}',
                'page_no': page_no,
                'sequence': f'P{page_no:03d}-E{index:02d}',
                'summary': event.get('summary', ''),
                'characters': event.get('characters') or [c['name'] for c in characters],
                'causes': [],
            }
        )
    return rows


def _assemble_book(
    book: dict[str, Any],
    source_pages: list[SourcePage],
    ocr_results: dict[int, dict[str, Any]],
    visual_results: dict[int, dict[str, Any]],
    vlm_metadata: dict[str, Any],
    reasoning_status: dict[str, Any],
    low_average: float,
    minimum_score: float,
) -> dict[str, Any]:
    registry = CharacterRegistry()
    pages = []
    events = []
    for source in source_pages:
        page_no = source.page_no
        visual = visual_results[page_no]
        text = assess_text_quality(
            ocr_results[page_no],
            _coerce_visible_text(visual.get('visible_text')),
            low_average=low_average,
            minimum_score=minimum_score,
        )
        if vlm_metadata.get('provider') in {'fixture', 'offline_visual_annotation'}:
            text['quality_flags'].append('vlm_fixture_used')
            text['review_status'] = 'needs_model_validation'
        if visual.get('model_error'):
            text['quality_flags'].append('vlm_call_failed')
            text['review_status'] = 'needs_human_review'
        bound_characters = []
        for index, observation in enumerate(_normalize_character_rows(visual), start=1):
            bound_characters.append(registry.bind(observation, page_no, index))
        links = [
            {
                'character_id': character['character_id'],
                'name': character['name'],
                'visual_instance_id': character['visual_instance_id'],
                'bbox': character['bbox'],
                'confidence': character['confidence'],
            }
            for character in bound_characters
        ]
        scene_value = visual.get('scene') or {}
        scene = scene_value if isinstance(scene_value, dict) else {'name': str(scene_value)}
        visual_content = {
            'summary': visual.get('summary', ''),
            'action': visual.get('action', ''),
            'emotion': visual.get('emotion', ''),
            'objects': visual.get('objects', []),
            'relations': visual.get('relations', []),
            'events': visual.get('events', []),
            'confidence': float(visual.get('confidence') or 0.0),
        }
        pages.append(
            {
                'page_no': page_no,
                'image_path': str(source.image_path),
                'source_kind': source.source_kind,
                'hotspots': source.hotspots,
                'text': text,
                'visual_content': visual_content,
                'characters': bound_characters,
                'scene': scene,
                'narrative_order': f'P{page_no:03d}',
                'character_image_links': links,
            }
        )
        events.extend(_event_rows(page_no, visual, bound_characters))
    for current, previous in zip(events[1:], events[:-1]):
        current['causes'].append(previous['event_id'])
    empty_pages = [
        p['page_no'] for p in pages if 'empty_text' in p['text']['quality_flags']
    ]
    review_pages = [
        p['page_no'] for p in pages if p['text']['review_status'] != 'auto_pass'
    ]
    result = {
        'schema_version': SCHEMA_VERSION,
        'book': book,
        'pages': pages,
        'story': {
            'sequence': [p['narrative_order'] for p in pages],
            'characters': registry.records,
            'events': events,
            'narrative_arc': [p['visual_content']['summary'] for p in pages],
        },
        'quality': {
            'status': 'needs_review' if empty_pages or review_pages else 'pass',
            'empty_pages': empty_pages,
            'review_pages': review_pages,
            'page_count': len(pages),
        },
        'provenance': {
            'created_at': datetime.now(timezone.utc).isoformat(),
            'ocr': 'rapidocr_onnxruntime',
            'vlm': vlm_metadata,
            'reasoning': reasoning_status,
            'schema': json_schema(),
        },
    }
    errors = validate_book_state(result)
    result['quality']['validation_errors'] = errors
    if errors:
        result['quality']['status'] = 'invalid'
    return result


def build_m1_from_ocr_report(
    manifest_path: Path,
    ocr_report_path: Path,
    output_path: Path,
    live_vlm: bool = False,
    vlm_provider: str | None = None,
    vlm_model: str | None = None,
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    ocr_report = json.loads(ocr_report_path.read_text(encoding='utf-8'))
    source_name = manifest['book'].get('source_file', '')
    book_report = next(
        (
            item for item in ocr_report['books']
            if not source_name or Path(item['source_pdf']).stem == source_name
        ),
        None,
    )
    if book_report is None:
        raise ValueError(f'OCR report has no book matching source: {source_name}')
    ocr_by_page = {int(item['page_no']): item for item in book_report['pages']}
    sources = []
    for item in manifest['pages']:
        page_no = int(item['page_no'])
        ocr_page = ocr_by_page[page_no]
        sources.append(SourcePage(
            page_no=page_no,
            image_path=_resolve_manifest_image(manifest_path, item['image_path']),
            source_kind='official_pdf',
            width=int(ocr_page.get('width', 0)),
            height=int(ocr_page.get('height', 0)),
            embedded_text=ocr_page.get('embedded_text', ''),
            hotspots=item.get('hotspots', []),
        ))
    ocr_results = {}
    language = manifest['book'].get('language', 'zh')
    for page_no, ocr_page in ocr_by_page.items():
        row = dict(ocr_page['ocr'])
        row['raw_ocr_text'] = row.get('text', '')
        if language == 'zh':
            embedded_story = _clean_embedded_story(ocr_page.get('embedded_text', ''))
            if len(embedded_story) >= 3:
                row['text'] = embedded_story
                row['normalization_source'] = 'embedded_pdf'
        ocr_results[page_no] = row
    vlm_failures: list[dict[str, Any]] = []
    if live_vlm:
        try:
            vlm = GatewayVisionModel(vlm_provider, vlm_model)
        except Exception as exc:
            raise RuntimeError(
                f'VLM is not configured: {type(exc).__name__}: {exc}'
            ) from exc
        try:
            visual_results = {}
            vlm_latencies = []
            for page in sources:
                started = time.perf_counter()
                try:
                    visual_results[page.page_no] = vlm.understand_page(
                        page.image_path,
                        page.page_no,
                        ocr_results[page.page_no]['text'],
                    )
                except Exception as exc:
                    visual_results[page.page_no] = _fallback_visual_content(
                        page, ocr_results[page.page_no]['text'], exc
                    )
                    vlm_failures.append({
                        'page_no': page.page_no,
                        'error': f'{type(exc).__name__}: {exc}',
                    })
                vlm_latencies.append({
                    'page_no': page.page_no,
                    'elapsed_ms': round((time.perf_counter() - started) * 1000, 2),
                })
            vlm_metadata = dict(vlm.metadata)
            vlm_metadata['failures'] = vlm_failures
            vlm_metadata['failure_count'] = len(vlm_failures)
            vlm_metadata['latency_ms'] = {
                'mean': round(sum(row['elapsed_ms'] for row in vlm_latencies) / len(vlm_latencies), 2),
                'max': max(row['elapsed_ms'] for row in vlm_latencies),
                'pages': vlm_latencies,
            }
        finally:
            vlm.close()
        reasoning_status = {'status': 'deferred_live_vlm_ocr_report'}
    else:
        fixture = FixtureVisionModel(manifest)
        visual_results = {
            page.page_no: fixture.understand_page(
                page.image_path,
                page.page_no,
                ocr_results[page.page_no]['text'],
            )
            for page in sources
        }
        vlm_metadata = {
            'provider': 'offline_visual_annotation',
            'model': 'human-reviewed-page-annotations',
        }
        reasoning_status = {'status': 'deferred_until_live_model_configured'}
    book = {
        **manifest['book'],
        'book_id': manifest['book'].get('book_id') or _book_id(str(manifest_path)),
        'source': book_report['source_pdf'],
        'page_count': len(sources),
        'sample_mode': False,
    }
    result = _assemble_book(
        book,
        sources,
        ocr_results,
        visual_results,
        vlm_metadata,
        reasoning_status,
        0.72,
        0.45,
    )
    result['provenance']['ocr_report'] = str(ocr_report_path.resolve())
    write_json(output_path, result)
    write_json(output_path.with_name(output_path.stem + '.schema.json'), json_schema())
    return result


def _fallback_visual_content(source: SourcePage, ocr_text: str, error: Exception) -> dict[str, Any]:
    summary = (ocr_text or source.embedded_text or '').strip()[:300]
    if not summary:
        summary = 'Visual model failed; manual review required.'
    return {
        'summary': summary,
        'scene': {'name': 'needs_visual_review', 'objects': []},
        'visible_text': ocr_text,
        'characters': [],
        'objects': [],
        'relations': [],
        'events': [{'summary': summary, 'characters': []}],
        'confidence': 0.0,
        'model_error': f'{type(error).__name__}: {error}',
    }


def _try_reasoning(pages: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    try:
        model = DeepSeekFlashModel()
    except Exception as exc:
        return {'status': 'not_configured', 'detail': f'{type(exc).__name__}: {exc}'}, None
    try:
        normalized = model.normalize_story(pages)
        return {'status': 'ok', 'model': model.model}, normalized
    except Exception as exc:
        return {'status': 'failed', 'model': model.model, 'detail': f'{type(exc).__name__}: {exc}'}, None
    finally:
        model.close()


def _resolve_manifest_image(manifest_path: Path, raw_path: str) -> Path:
    candidate = Path(raw_path)
    if candidate.exists():
        return candidate.resolve()
    relative = manifest_path.parent / candidate
    if relative.exists():
        return relative.resolve()
    # 路径写死或换机器导致失效时，回退到 manifest 同目录按文件名找
    fallback = manifest_path.parent / candidate.name
    if fallback.exists():
        return fallback.resolve()
    return candidate.resolve()


def build_m1_from_manifest(manifest_path: Path, output_path: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    sources = [
        SourcePage(
            page_no=int(page['page_no']),
            image_path=_resolve_manifest_image(manifest_path, page['image_path']),
            source_kind='sample',
            width=0,
            height=0,
            embedded_text=page.get('text', ''),
        )
        for page in manifest['pages']
    ]
    ocr_results = {
        page.page_no: recognize_with_rapidocr(page.image_path)
        for page in sources
    }
    fixture = FixtureVisionModel(manifest)
    visual_results = {
        page.page_no: fixture.understand_page(page.image_path, page.page_no, ocr_results[page.page_no]['text'])
        for page in sources
    }
    book = {
        **manifest['book'],
        'book_id': manifest['book'].get('book_id') or _book_id(manifest_path.name),
        'source': str(manifest_path.resolve()),
        'page_count': len(sources),
        'sample_mode': True,
    }
    result = _assemble_book(
        book, sources, ocr_results, visual_results, fixture.metadata,
        {'status': 'not_called_sample_mode'}, 0.72, 0.45,
    )
    write_json(output_path, result)
    write_json(output_path.with_name(output_path.stem + '.schema.json'), json_schema())
    return result


def build_m1_from_source(
    input_path: Path,
    output_dir: Path,
    dpi: int = 200,
    vlm_provider: str | None = None,
    vlm_model: str | None = None,
) -> dict[str, Any]:
    book_id = _book_id(str(input_path.resolve()))
    page_root = output_dir / book_id
    sources = load_source_pages(input_path, page_root, dpi=dpi)
    ocr_results = {
        page.page_no: recognize_with_rapidocr(page.image_path)
        for page in sources
    }
    try:
        vlm = GatewayVisionModel(vlm_provider, vlm_model)
    except Exception as exc:
        raise RuntimeError(
            '真实绘本必须配置VLM。请在项目根目录.env设置VLM_PROVIDER及其密钥，'
            f'并确认model_gateway配置完整。底层错误：{type(exc).__name__}: {exc}'
        ) from exc
    try:
        visual_results = {}
        vlm_failures = []
        for page in sources:
            try:
                visual_results[page.page_no] = vlm.understand_page(
                    page.image_path,
                    page.page_no,
                    ocr_results[page.page_no]['text'],
                )
            except Exception as exc:
                visual_results[page.page_no] = _fallback_visual_content(
                    page, ocr_results[page.page_no]['text'], exc
                )
                vlm_failures.append({'page_no': page.page_no, 'error': f'{type(exc).__name__}: {exc}'})
        vlm_metadata = dict(vlm.metadata)
        vlm_metadata['failures'] = vlm_failures
        vlm_metadata['failure_count'] = len(vlm_failures)
    finally:
        vlm.close()
    book = {
        'book_id': book_id,
        'title': input_path.stem,
        'source': str(input_path.resolve()),
        'page_count': len(sources),
        'sample_mode': False,
        'embedded_pdf_text_pages': sum(bool(p.embedded_text) for p in sources),
    }
    draft = _assemble_book(
        book, sources, ocr_results, visual_results, vlm_metadata,
        {'status': 'pending'}, 0.72, 0.45,
    )
    reasoning_status, normalized = _try_reasoning(draft['pages'])
    draft['provenance']['reasoning'] = reasoning_status
    if normalized:
        draft['story']['deepseek_normalization'] = normalized
    output_path = page_root / 'm1_book_state.json'
    write_json(output_path, draft)
    write_json(page_root / 'm1_book_state.schema.json', json_schema())
    return draft



