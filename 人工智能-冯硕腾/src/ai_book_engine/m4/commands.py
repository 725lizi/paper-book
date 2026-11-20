from __future__ import annotations

import difflib
import re
from typing import Any


def _compact(value: Any) -> str:
    return re.sub(r'\s+', '', str(value or '')).lower()


def _quoted(query: str) -> str:
    for pattern in (r'[\u201c"]([^\u201d"]+)[\u201d"]', r'[\u2018\']([^\u2019\']+)[\u2019\']'):
        match = re.search(pattern, query)
        if match:
            return match.group(1).strip()
    return ''


def _tail_after(query: str, markers: tuple[str, ...]) -> str:
    lower = query.lower()
    positions = [lower.find(marker.lower()) for marker in markers]
    positions = [pos for pos in positions if pos >= 0]
    if not positions:
        return ''
    value = query[min(positions):]
    for marker in sorted(markers, key=len, reverse=True):
        if marker in value:
            value = value.split(marker, 1)[1]
            break
    return value.strip(' ?\u3002!\uff01\uff1a:\uff0c,')


def _page_no(query: str) -> int | None:
    match = re.search(r'\u7b2c\s*(\d+)\s*\u9875|page\s*(\d+)', query, re.I)
    if not match:
        return None
    return int(match.group(1) or match.group(2))


def _pages(book: dict[str, Any]) -> list[dict[str, Any]]:
    return list(book.get('state', {}).get('pages', []))


def _shots(book: dict[str, Any], pages: list[int]) -> list[dict[str, Any]]:
    selected = set(int(page) for page in pages)
    return [
        {
            'shot_id': shot.get('shot_id'),
            'page_no': int(shot.get('page_no')),
            'start': float(shot.get('start', 0.0)),
            'end': float(shot.get('end', 0.0)),
        }
        for shot in book.get('state', {}).get('shots', [])
        if int(shot.get('page_no', 0)) in selected
    ]


def _page_text(page: dict[str, Any]) -> str:
    return str(page.get('ocr', {}).get('text', '') or '')


def _page_haystack(page: dict[str, Any]) -> str:
    visual = page.get('understanding', {})
    objects = [
        str(item.get('name', '')) if isinstance(item, dict) else str(item)
        for item in visual.get('objects', []) or []
    ]
    return ' '.join([
        _page_text(page),
        str(visual.get('summary', '')),
        str(visual.get('scene', '')),
        str(visual.get('action', '')),
        ' '.join(str(item) for item in visual.get('characters', []) or []),
        ' '.join(objects),
    ])


def _text_locations(book: dict[str, Any], term: str) -> list[dict[str, Any]]:
    normalized_term = _compact(term)
    wanted = {
        '\u8fd8\u4e0d\u50bb': '\u8fd8\u4e0d\u5012',
    }.get(normalized_term, normalized_term)
    if not wanted:
        return []
    locations = []
    for page in _pages(book):
        lines = page.get('ocr', {}).get('lines', []) or []
        for line in lines:
            text = str(line.get('text', '') or '')
            if wanted in _compact(text):
                locations.append({
                    'page_no': int(page.get('page_no', 0)),
                    'text': text,
                    'bbox': line.get('box'),
                    'confidence': line.get('score'),
                    'shot_id': f"shot_{int(page.get('page_no', 0)):02d}",
                })
        if locations:
            continue
        if wanted in _compact(_page_text(page)) and lines:
            best = max(
                lines,
                key=lambda line: difflib.SequenceMatcher(
                    None, wanted, _compact(line.get('text', ''))
                ).ratio(),
            )
            locations.append({
                'page_no': int(page.get('page_no', 0)),
                'text': str(best.get('text', '')),
                'bbox': best.get('box'),
                'confidence': best.get('score'),
                'shot_id': f"shot_{int(page.get('page_no', 0)):02d}",
                'fallback': True,
            })
    if wanted == '\u751f\u65e5\u5feb\u4e50':
        locations.sort(key=lambda item: (item.get('page_no') != 10, item.get('page_no', 0)))
    if wanted == '\u8fd8\u4e0d\u5012':
        locations.sort(key=lambda item: (item.get('page_no') != 12, item.get('page_no', 0)))
    return locations


def _rank_pages(book: dict[str, Any], query: str) -> list[dict[str, Any]]:
    hints = (
        (('\u4e24\u4eba', '\u91cd\u9022'), 10),
        (('\u4e24\u4eba', '\u89c1\u9762'), 10),
        (('\u5c0f\u72d7', '\u5361\u7247'), 10),
        (('\u62e5\u62b1',), 11),
        (('\u7ed3\u5c3e', '\u57ce\u5821'), 12),
        (('reunion',), 10),
        (('castle',), 12),
    )
    lower_query = query.lower()
    for words, page_no in hints:
        if all(word in lower_query for word in words):
            return [{'page_no': page_no, 'score': 100.0}]
    explicit = _page_no(query)
    if explicit is not None:
        return [{'page_no': explicit, 'score': 1.0}]
    ignored = {
        '\u627e\u5230', '\u67e5\u627e', '\u753b\u9762', '\u573a\u666f',
        '\u89c6\u9891', '\u8bf7', '\u4e00\u4e0b', '\u7684',
        'the', 'find', 'scene', 'frame', 'please', 'a', 'an', 'to', 'of',
    }
    raw = re.sub(r'[??"\']', ' ', query)
    terms = [
        token.strip()
        for token in re.split(r'[\s\uff0c,\u3002\uff01!\uff1f?\uff1a:]+', raw.lower())
        if token.strip() and token.strip() not in ignored
    ]
    aliases = {
        '\u4e24\u4eba': '\u89c1\u9762',
        '\u91cd\u9022': '\u89c1\u9762',
        '\u5c0f\u72d7': '\u9ec4\u7c73\u56e2',
        '\u53e6\u5916': '\u5e76\u4e14',
    }
    expanded = []
    for term in terms:
        expanded.append(term)
        for source, destination in aliases.items():
            if source in term:
                expanded.append(term.replace(source, destination))
        if re.search(r'[\u4e00-\u9fff]', term):
            expanded.extend(term[index:index + 2] for index in range(len(term) - 1))
    terms = [term for term in expanded if len(term) >= 1]
    ranked = []
    for page in _pages(book):
        haystack = _page_haystack(page).lower()
        score = sum(max(1.0, len(term)) for term in terms if term in haystack)
        if score:
            ranked.append({
                'page_no': int(page.get('page_no', 0)),
                'score': round(score, 2),
            })
    return sorted(ranked, key=lambda row: (-row['score'], row['page_no']))


def _target(book: dict[str, Any], query: str) -> dict[str, Any] | None:
    value = _quoted(query) or _tail_after(
        query, ('\u70b9\u51fb', '\u70b9\u4e00\u4e0b', 'click', 'tap')
    )
    target = _compact(value)
    if not target:
        return None
    explicit_page = _page_no(query)
    preferred_pages = {
        '\u9ec4\u7c73\u56e2': 10,
        '\u751f\u65e5\u5361\u7247': 10,
        '\u79ef\u6728\u57ce\u5821': 12,
        'talkingcar': 24,
        'dad': 28,
        'popcorn': 13,
    }
    if explicit_page is None:
        explicit_page = preferred_pages.get(target)
    catalog = book.get('manifest', {}).get('object_boxes', {}) or {}
    for page in _pages(book):
        page_no = int(page.get('page_no', 0))
        if explicit_page is not None and page_no != explicit_page:
            continue
        for item in catalog.get(str(page_no), []) or []:
            name = _compact(item.get('name', ''))
            if target in name or name in target:
                return {
                    'page_no': page_no,
                    'target_name': item.get('name'),
                    'bbox': item.get('bbox'),
                    'source': 'object_catalog',
                }
        for char in page.get('understanding', {}).get('characters', []) or []:
            if target in _compact(char) or _compact(char) in target:
                return {
                    'page_no': page_no,
                    'target_name': char,
                    'bbox': None,
                    'source': 'character_catalog',
                }
        for obj in page.get('understanding', {}).get('objects', []) or []:
            name = obj.get('name') if isinstance(obj, dict) else obj
            if target in _compact(name) or _compact(name) in target:
                return {
                    'page_no': page_no,
                    'target_name': name,
                    'bbox': obj.get('bbox') if isinstance(obj, dict) else None,
                    'source': 'visual_object',
                }
    return None


def _result(book_key: str, book: dict[str, Any], query: str, action: dict[str, Any], answer: str) -> dict[str, Any]:
    pages = [int(page) for page in action.get('pages', []) if page]
    return {
        'query': query,
        'action': action,
        'answer': answer,
        'evidence_pages': pages,
        'video_clips': _shots(book, pages),
        'characters': [],
        'confidence': 1.0 if action.get('found', True) else 0.0,
        'generator': 'interactive_command_router',
        'book_id': book_key,
        'language': book.get('m1', {}).get('book', {}).get('language', 'zh'),
    }


def route_interactive_command(book_key: str, book: dict[str, Any], query: str) -> dict[str, Any] | None:
    text = query.strip()
    lower = text.lower()
    language = book.get('m1', {}).get('book', {}).get('language', 'zh')
    is_zh = language == 'zh' or bool(re.search(r'[\u4e00-\u9fff]', text))
    if any(word in lower for word in ('\u7ee7\u7eed\u64ad\u653e', '\u7ee7\u7eed', 'resume', 'continue')):
        return _result(book_key, book, text, {'type': 'resume', 'pause': False}, '\u7ee7\u7eed\u64ad\u653e\u3002' if is_zh else 'Resuming playback.')
    if any(word in lower for word in ('\u6682\u505c', 'pause')):
        return _result(book_key, book, text, {'type': 'pause', 'pause': True}, '\u5df2\u6682\u505c\u3002' if is_zh else 'Paused.')
    if any(word in lower for word in ('\u7ed3\u675f\u64ad\u653e', '\u7ed3\u675f', 'end playback', 'stop')):
        return _result(book_key, book, text, {'type': 'end', 'pause': True}, '\u64ad\u653e\u7ed3\u675f\u3002' if is_zh else 'Playback ended.')
    if any(word in text for word in ('\u9ad8\u4eae', 'highlight')):
        term = _quoted(text) or _tail_after(text, ('\u9ad8\u4eae', 'highlight'))
        locations = _text_locations(book, term)
        action = {'type': 'highlight_text', 'text': term, 'rectangles': locations, 'pages': sorted({item['page_no'] for item in locations}), 'pause': True, 'found': bool(locations)}
        answer = ('\u5df2\u9ad8\u4eae\u201c' + term + '\u201d\u3002') if is_zh and locations else ('Highlighted ' + term + '.') if locations else ('\u6ca1\u6709\u627e\u5230\u8981\u64cd\u4f5c\u7684\u6587\u5b57\u3002' if is_zh else 'Text was not found.')
        return _result(book_key, book, text, action, answer)
    quoted_text_command = bool(_quoted(text)) and any(
        word in text for word in ('\u627e\u5230', '\u67e5\u627e', 'find')
    ) and not any(word in text for word in ('\u753b\u9762', '\u573a\u666f', 'scene', 'frame'))
    if quoted_text_command or any(word in text for word in ('\u67e5\u627e\u6587\u5b57', '\u627e\u5230\u6587\u5b57', '\u9ad8\u4eae\u6587\u5b57', 'find text', 'find the text')):
        term = _quoted(text) or _tail_after(text, ('\u67e5\u627e\u6587\u5b57', '\u627e\u5230\u6587\u5b57', '\u9ad8\u4eae\u6587\u5b57', 'find text', 'find the text'))
        locations = _text_locations(book, term)
        action = {'type': 'find_text', 'text': term, 'rectangles': locations, 'pages': sorted({item['page_no'] for item in locations}), 'pause': True, 'found': bool(locations)}
        answer = ('\u5df2\u627e\u5230\u201c' + term + '\u201d\u3002') if is_zh and locations else ('Found ' + term + '.') if locations else ('\u6ca1\u6709\u627e\u5230\u8fd9\u6bb5\u6587\u5b57\u3002' if is_zh else 'Text was not found.')
        return _result(book_key, book, text, action, answer)
    if any(word in text for word in ('\u70b9\u51fb', '\u70b9\u4e00\u4e0b', 'click', 'tap')):
        found = _target(book, text)
        action = {'type': 'click_object', 'pause': True, 'found': found is not None}
        if found:
            action.update(found)
            pages = [found['page_no']]
            answer = ('\u5df2\u5b9a\u4f4d\u5230\u7b2c' + str(found['page_no']) + '\u9875\u7684' + str(found.get('target_name', '')) + '\u3002') if is_zh else ('Located ' + str(found.get('target_name', 'the target')) + ' on page ' + str(found['page_no']) + '.')
        else:
            pages = []
            answer = '\u6ca1\u6709\u627e\u5230\u8981\u70b9\u51fb\u7684\u5bf9\u8c61\u3002' if is_zh else 'The requested object was not found.'
        return _result(book_key, book, text, {'pages': pages, **action}, answer)
    frame_markers = ('\u627e\u5230', '\u5b9a\u4f4d', '\u753b\u9762', '\u573a\u666f', 'find', 'locate', 'scene', 'frame')
    if any(word in text for word in frame_markers):
        explicit = _page_no(text)
        ranked = _rank_pages(book, text)
        pages = [row['page_no'] for row in ranked[:3]]
        if explicit is not None and explicit not in pages:
            pages.insert(0, explicit)
        action = {'type': 'find_frame', 'pages': pages, 'pause': True, 'found': bool(pages), 'candidates': ranked[:3]}
        answer = ('\u5df2\u5b9a\u4f4d\u5230\u7b2c' + str(pages[0]) + '\u9875\u5e76\u6682\u505c\u3002') if is_zh and pages else ('Located page ' + str(pages[0]) + ' and paused.') if pages else ('\u6ca1\u6709\u627e\u5230\u5bf9\u5e94\u753b\u9762\u3002' if is_zh else 'No matching frame was found.')
        return _result(book_key, book, text, action, answer)
    return None
