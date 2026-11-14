from __future__ import annotations

from typing import Any


SCHEMA_VERSION = 'm1.0'
PAGE_KEYS = {
    'page_no',
    'text',
    'visual_content',
    'characters',
    'scene',
    'narrative_order',
    'character_image_links',
    'hotspots',
}


def json_schema() -> dict[str, Any]:
    character = {
        'type': 'object',
        'required': ['character_id', 'name', 'visual_instance_id'],
        'properties': {
            'character_id': {'type': 'string'},
            'name': {'type': 'string'},
            'aliases': {'type': 'array', 'items': {'type': 'string'}},
            'visual_instance_id': {'type': 'string'},
            'appearance': {'type': 'string'},
            'action': {'type': 'string'},
            'emotion': {'type': 'string'},
            'bbox': {'type': ['array', 'null']},
            'confidence': {'type': 'number'},
        },
    }
    page = {
        'type': 'object',
        'required': sorted(PAGE_KEYS),
        'properties': {
            'page_no': {'type': 'integer', 'minimum': 1},
            'image_path': {'type': 'string'},
            'text': {
                'type': 'object',
                'required': ['raw', 'normalized', 'confidence_avg', 'quality_flags'],
                'properties': {
                    'raw': {'type': 'string'},
                    'normalized': {'type': 'string'},
                    'confidence_avg': {'type': 'number'},
                    'confidence_min': {'type': 'number'},
                    'character_count': {'type': 'integer'},
                    'blocks': {'type': 'array'},
                    'quality_flags': {'type': 'array', 'items': {'type': 'string'}},
                    'review_status': {'type': 'string'},
                    'normalization_source': {'type': 'string'},
                    'vlm_text_similarity': {'type': ['number', 'null']},
                },
            },
            'visual_content': {'type': 'object'},
            'characters': {'type': 'array', 'items': character},
            'scene': {'type': 'object'},
            'narrative_order': {'type': 'string'},
            'character_image_links': {'type': 'array'},
            'hotspots': {'type': 'array'},
        },
    }
    return {
        '$schema': 'https://json-schema.org/draft/2020-12/schema',
        'title': 'Linked Page M1 Book State',
        'type': 'object',
        'required': ['schema_version', 'book', 'pages', 'story', 'quality', 'provenance'],
        'properties': {
            'schema_version': {'const': SCHEMA_VERSION},
            'book': {'type': 'object'},
            'pages': {'type': 'array', 'items': page},
            'story': {'type': 'object'},
            'quality': {'type': 'object'},
            'provenance': {'type': 'object'},
        },
    }


def validate_book_state(value: dict[str, Any]) -> list[str]:
    errors = []
    for key in ['schema_version', 'book', 'pages', 'story', 'quality', 'provenance']:
        if key not in value:
            errors.append(f'missing top-level field: {key}')
    pages = value.get('pages', [])
    if not isinstance(pages, list) or not pages:
        errors.append('pages must be a non-empty array')
        return errors
    page_numbers = []
    for index, page in enumerate(pages):
        missing = PAGE_KEYS.difference(page)
        if missing:
            errors.append(f'page[{index}] missing: {sorted(missing)}')
        page_no = page.get('page_no')
        if not isinstance(page_no, int) or page_no < 1:
            errors.append(f'page[{index}] invalid page_no')
        else:
            page_numbers.append(page_no)
        if page.get('narrative_order') != f'P{page_no:03d}':
            errors.append(f'page {page_no} narrative_order mismatch')
        char_ids = {c.get('character_id') for c in page.get('characters', [])}
        for link in page.get('character_image_links', []):
            if link.get('character_id') not in char_ids:
                errors.append(f'page {page_no} link references unknown character')
    if page_numbers != list(range(1, len(page_numbers) + 1)):
        errors.append('page order must be continuous and start at 1')
    return errors


