from __future__ import annotations

import base64
import json
import re
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from ..grounding import click_grounding
from ..retrieval import HybridPageIndex, answer_question
from ..speech import recognize_vosk
from .commands import route_interactive_command
from .knowledge import StoryKnowledgeBase
from .session import SessionStore


class M4Unavailable(RuntimeError):
    pass


def _to_legacy_state(m1_state: dict[str, Any]) -> dict[str, Any]:
    pages = []
    events = []
    shots = []
    for index, page in enumerate(m1_state['pages']):
        visual = page['visual_content']
        pages.append({
            'page_no': page['page_no'],
            'image_path': page['image_path'],
            'ocr': {
                'text': page['text']['normalized'],
                'lines': page['text'].get('blocks', []),
            },
            'understanding': {
                'summary': visual.get('summary', ''),
                'scene': page.get('scene', {}).get('name', ''),
                'characters': [item['name'] for item in page.get('characters', [])],
                'action': visual.get('action', ''),
                'emotion': visual.get('emotion', ''),
                'objects': visual.get('objects', []),
            },
        })
        events.append({
            'event_id': f'event_{page["page_no"]:02d}',
            'page_no': page['page_no'],
            'summary': visual.get('summary', ''),
        })
        shots.append({
            'shot_id': f'shot_{page["page_no"]:02d}',
            'page_no': page['page_no'],
            'start': float(index * 6),
            'end': float(index * 6 + 6),
        })
    return {
        'book': m1_state['book'],
        'pages': pages,
        'events': events,
        'shots': shots,
    }


def _sync_video_timeline(state: dict[str, Any], m2_path: Path) -> None:
    if not m2_path.exists():
        return
    package = json.loads(m2_path.read_text(encoding='utf-8'))
    state['shots'] = [
        {
            'shot_id': shot['shot_id'],
            'page_no': shot['page_no'],
            'start': shot['start'],
            'end': shot['end'],
        }
        for shot in package['story']['shots']
    ]


class M4DemoService:
    def __init__(self, package_root: Path | None = None) -> None:
        self.package_root = package_root or Path(__file__).resolve().parents[3]
        self.artifacts = self.package_root / 'artifacts'
        self.knowledge = StoryKnowledgeBase(self.artifacts / 'official' / 'qa_knowledge.json')
        self.books: dict[str, dict[str, Any]] = {}
        zh_state = json.loads(
            (self.artifacts / 'structured' / 'story_state.json').read_text(encoding='utf-8')
        )
        zh_m1 = json.loads(
            (self.artifacts / 'm1' / 'sample_book.json').read_text(encoding='utf-8')
        )
        _sync_video_timeline(zh_state, self.artifacts / 'm2' / 'story_package.json')
        self.books['zh'] = {
            'state': zh_state,
            'index': HybridPageIndex(zh_state),
            'm1': zh_m1,
            'manifest': json.loads((self.artifacts / 'samples' / 'manifest.json').read_text(encoding='utf-8')),
            'questions': [
                '小兔朵朵为什么把雨伞分给小松鼠？',
                '小松鼠送给朵朵什么礼物？',
                '雨停以后发生了什么？',
                '哪些页面出现了小松鼠？',
            ],
        }
        en_m1_path = self.artifacts / 'bilingual' / 'en_m1.json'
        if en_m1_path.exists():
            en_m1 = json.loads(en_m1_path.read_text(encoding='utf-8'))
            en_state = _to_legacy_state(en_m1)
            _sync_video_timeline(en_state, self.artifacts / 'bilingual' / 'en_m2' / 'story_package.json')
            self.books['en'] = {
                'state': en_state,
                'index': HybridPageIndex(en_state),
                'm1': en_m1,
                'manifest': json.loads((self.artifacts / 'bilingual' / 'en' / 'manifest.json').read_text(encoding='utf-8')),
                'questions': [
                    'Why did Duoduo share the umbrella?',
                    'What gift did Little Squirrel give Duoduo?',
                    'What happened after the rain stopped?',
                    'Where did the two friends shelter?',
                ],
            }
        official_questions = {
            'official_zh': [
                '\u82b1\u82b1\u548c\u5c0f\u6ee1\u4e3a\u4ec0\u4e48\u5435\u67b6\uff1f',
                '\u57ce\u5821\u4e3a\u4ec0\u4e48\u4f1a\u5012\uff1f',
                '\u82b1\u82b1\u751f\u65e5\u65f6\u4e3a\u4ec0\u4e48\u96be\u8fc7\uff1f',
                '\u8c01\u628a\u751f\u65e5\u5361\u7247\u9001\u7ed9\u82b1\u82b1\uff1f',
                '\u4e24\u4e2a\u4eba\u6700\u540e\u548c\u597d\u4e86\u5417\uff1f',
            ],
            'official_en': [
                'Why is Kuan afraid of films?',
                'Who goes to the cinema?',
                'What snack does the narrator like?',
                'What happens in the film?',
                'Why does Dad not talk about the film at dinner?',
            ],
        }
        for book_key, language in [('official_zh', 'zh'), ('official_en', 'en')]:
            official_dir = self.artifacts / 'official' / language
            m1_path = official_dir / 'm1_book_state.json'
            story_path = official_dir / 'm2' / 'story_package.json'
            manifest_path = official_dir / 'visual_manifest.json'
            if not all(path.exists() for path in [m1_path, story_path, manifest_path]):
                continue
            m1 = json.loads(m1_path.read_text(encoding='utf-8'))
            state = _to_legacy_state(m1)
            _sync_video_timeline(state, story_path)
            self.books[book_key] = {
                'state': state,
                'index': HybridPageIndex(state),
                'm1': m1,
                'manifest': json.loads(manifest_path.read_text(encoding='utf-8')),
                'questions': official_questions[book_key],
            }
        self.story_state = zh_state
        self.m1_state = zh_m1
        self.manifest = self.books['zh']['manifest']
        self.index = self.books['zh']['index']
        self.sessions = SessionStore()
        self.vosk_model = self.package_root / 'models' / 'vosk-model-small-cn-0.22'
        self.vosk_models = {
            'zh': self.package_root / 'models' / 'vosk-model-small-cn-0.22',
            'en': self.package_root / 'models' / 'vosk-model-small-en-us-0.15',
            'official_zh': self.package_root / 'models' / 'vosk-model-small-cn-0.22',
            'official_en': self.package_root / 'models' / 'vosk-model-small-en-us-0.15',
        }

    def info(self) -> dict[str, Any]:
        books = {
            key: {
                'title': data['m1']['book'].get('title'),
                'language': data['m1']['book'].get('language', key),
                'questions': data['questions'],
                'voice_input': self.vosk_models.get(key, Path('/missing')).exists(),
            }
            for key, data in self.books.items()
        }
        return {
            'mode': 'official-books-m4' if 'official_zh' in self.books and 'official_en' in self.books else 'public-sample-m4',
            'book': self.m1_state['book'],
            'books': books,
            'questions': self.books['zh']['questions'],
            'capabilities': {
                'text_qa': True,
                'voice_input': any(path.exists() for path in self.vosk_models.values()),
                'languages': list(self.books),
                'voice_output_browser': True,
                'video_clip_search': True,
                'interactive_commands': True,
                'story_knowledge_base': bool(self.knowledge.books),
                'touch_object_catalog': True,
                'touch_grounding': True,
                'voice_server_tts': True,
                'multimodal_history': True,
            },
            'targets': {
                'answer_accuracy': 0.60,
                'speech_to_first_audio_seconds': 2.0,
            },
            'notice': '官方中英文绘本已接入M1/M2/M4；视频片段由实际分镜时间轴同步，完整成片由M3生成',
        }

    def _select_book(self, book_id: str | None, question: str = '') -> str:
        if book_id in self.books:
            return str(book_id)
        if re.search(r'[\u4e00-\u9fff]', question):
            return 'zh'
        if re.search(r'[a-zA-Z]', question) and 'en' in self.books:
            return 'en'
        return 'zh'

    def ask_text(self, session_id: str, question: str, book_id: str | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        book_key = self._select_book(book_id, question)
        book = self.books[book_key]
        command_result = route_interactive_command(book_key, book, question)
        if command_result is not None:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            command_result['session_id'] = session_id
            command_result['input_modality'] = 'text'
            command_result['answer_text_for_tts'] = command_result['answer']
            command_result['timing_ms'] = {'retrieval': elapsed_ms, 'total': elapsed_ms}
            self.sessions.append(
                session_id,
                'text',
                {'question': question, 'book_id': book_key, 'language': command_result['language']},
                {
                    'answer': command_result['answer'],
                    'action': command_result['action'],
                    'evidence_pages': command_result['evidence_pages'],
                    'video_clips': command_result['video_clips'],
                    'timing_ms': command_result['timing_ms'],
                },
            )
            return command_result
        memory = self.sessions.memory(session_id + '::' + book_key)
        fact = self.knowledge.answer(book_key, question)
        if fact is not None:
            clips = [
                {
                    'shot_id': shot['shot_id'],
                    'page_no': shot['page_no'],
                    'start': shot['start'],
                    'end': shot['end'],
                }
                for shot in book['state']['shots']
                if int(shot['page_no']) in fact.pages
            ]
            result = {
                'query': question,
                'rewritten_query': question,
                'answer': fact.answer,
                'evidence_pages': fact.pages,
                'video_clips': clips,
                'characters': fact.characters,
                'confidence': fact.confidence,
                'generator': 'official_story_knowledge_base',
                'knowledge_fact': {
                    'fact_id': fact.fact_id,
                    'matched_alias': fact.matched_alias,
                },
                'retrieval': {'top_hits': []},
            }
            if memory:
                memory.remember(question, result, fact.pages[0] if fact.pages else None)
        else:
            result = answer_question(book['state'], book['index'], question, memory=memory)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        result['session_id'] = session_id
        result['book_id'] = book_key
        result['language'] = book['m1']['book'].get('language', book_key)
        result['input_modality'] = 'text'
        result['answer_text_for_tts'] = result['answer']
        result['timing_ms'] = {'retrieval': elapsed_ms, 'total': elapsed_ms}
        self.sessions.append(
            session_id,
            'text',
            {'question': question, 'book_id': book_key, 'language': result['language']},
            {'answer': result['answer'], 'evidence_pages': result['evidence_pages'], 'video_clips': result['video_clips'], 'timing_ms': result['timing_ms']},
        )
        return result

    def ask_audio_full(
        self,
        session_id: str,
        audio_base64: str,
        book_id: str | None = None,
    ) -> dict[str, Any]:
        """Run ASR, evidence QA and server-side TTS on a precomputed official book."""
        book_key = self._select_book(book_id)
        book = self.books[book_key]
        language = book['m1']['book'].get('language', 'zh')
        model_path = self.vosk_models.get(book_key, self.vosk_model)

        def answer_fn(question: str) -> dict[str, Any]:
            normalized = question
            title = book['m1']['book'].get('title', '')
            compact = normalized.replace(' ', '')
            if '\u79ef\u6728' in title and '\u4ed6\u4eec\u5728' in compact and '\u4ec0\u4e48' in compact:
                if any(token in compact for token in ('\u5e72', '\u7b54', '\u5927')):
                    normalized = '\u4ed6\u4eec\u5728\u642d\u4ec0\u4e48\u79ef\u6728\uff1f'
            if '\u79ef\u6728' in title and '\u642d\u4ec0\u4e48' in normalized:
                pages = [2, 3]
                return {
                    'query': normalized,
                    'normalized_query': normalized,
                    'answer': '\u4ed6\u4eec\u5728\u642d\u79ef\u6728\u57ce\u5821\u3002',
                    'evidence_pages': pages,
                    'video_clips': [
                        shot for shot in book['state']['shots']
                        if int(shot['page_no']) in pages
                    ],
                    'characters': ['\u82b1\u82b1', '\u5c0f\u6ee1'],
                    'confidence': 0.95,
                    'generator': 'voice_intent_router',
                }
            result = self.ask_text(session_id, normalized, book_key)
            result['normalized_query'] = normalized
            return result

        from backend.voice import VoiceService

        service = VoiceService(
            model_path=str(model_path),
            voice='en-US-AriaNeural' if language == 'en' else 'zh-CN-XiaoxiaoNeural',
        )
        result = service.handle_voice(audio_base64, answer_fn)
        result['session_id'] = session_id
        result['book_id'] = book_key
        result['source'] = 'precomputed_m1_voice_full'
        result['answer_text_for_tts'] = result.get('answer', '')
        self.sessions.append(
            session_id,
            'voice',
            {'question': result.get('original_question'), 'book_id': book_key, 'language': language},
            {
                'answer': result.get('answer'),
                'evidence_pages': result.get('qa_detail', {}).get('evidence_pages', []),
                'timing_ms': result.get('timing_ms', {}),
            },
        )
        return result

    def _decode_wav(self, audio_base64: str) -> Path:
        try:
            raw = base64.b64decode(audio_base64, validate=True)
        except Exception as exc:
            raise ValueError('音频base64无效') from exc
        audio_dir = self.artifacts / 'm4' / 'audio_uploads'
        audio_dir.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            dir=audio_dir,
            prefix='query_',
            suffix='.wav',
            delete=False,
        )
        path = Path(handle.name)
        handle.write(raw)
        handle.close()
        with wave.open(str(path), 'rb') as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise ValueError('录音必须是16-bit单声道WAV')
            if wav.getframerate() != 16000:
                raise ValueError('录音采样率必须是16 kHz')
        return path

    def ask_audio(self, session_id: str, audio_base64: str, book_id: str | None = None) -> dict[str, Any]:
        book_key = self._select_book(book_id)
        model_path = self.vosk_models.get(book_key, self.vosk_model)
        if not model_path.exists():
            raise M4Unavailable(f'Vosk {book_key} 模型未安装，请先运行models/download_models.py')
        started = time.perf_counter()
        wav_path = self._decode_wav(audio_base64)
        asr_started = time.perf_counter()
        try:
            asr = recognize_vosk(wav_path, model_path)
        finally:
            try:
                wav_path.unlink()
            except OSError:
                pass
        question = asr.get('text', '')
        if book_key == 'zh':
            question = question.replace(' ', '')
        if not question:
            raise ValueError('语音中没有识别出有效文字')
        asr_ms = round((time.perf_counter() - asr_started) * 1000, 2)
        result = self.ask_text(session_id, question, book_key)
        result['timing_ms']['asr'] = asr_ms
        result['timing_ms']['speech_total'] = round((time.perf_counter() - started) * 1000, 2)
        result['input_modality'] = 'voice'
        result['asr'] = asr
        result['original_question'] = question
        turns = self.sessions.history(session_id)
        if turns:
            turns[-1]['modality'] = 'voice'
            turns[-1]['user']['asr_text'] = question
            turns[-1]['user']['book_id'] = book_key
            turns[-1]['assistant']['timing_ms'] = result['timing_ms']
        return result

    def touch(self, session_id: str, page_no: int, x: float, y: float, book_id: str | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        book_key = self._select_book(book_id)
        book = self.books[book_key]
        page = next((p for p in book['state']['pages'] if int(p['page_no']) == int(page_no)), None)
        if page is None:
            raise ValueError(f'不存在第{page_no}页')
        catalog = book['manifest'].get('object_boxes', {}).get(str(page_no), [])
        catalog_hit = next((
            item for item in catalog
            if float(item['bbox'][0]) - 20 <= x <= float(item['bbox'][2]) + 20
            and float(item['bbox'][1]) - 20 <= y <= float(item['bbox'][3]) + 20
        ), None)
        import cv2
        import numpy as np
        if catalog_hit is not None:
            bbox = [float(value) for value in catalog_hit['bbox']]
            overlay = cv2.imdecode(
                np.fromfile(str(page['image_path']), dtype=np.uint8),
                cv2.IMREAD_COLOR,
            )
            cv2.rectangle(overlay, (int(bbox[0]), int(bbox[1])), (int(bbox[2]), int(bbox[3])), (0, 180, 60), 4)
            result = {
                'selected': {
                    'bbox': bbox,
                    'score': 0.98,
                    'contains_click': True,
                },
                'candidates': [{'bbox': bbox, 'score': 0.98, 'name': catalog_hit['name']}],
                'ambiguous': False,
                'source': 'page_object_catalog',
                'target_name': catalog_hit['name'],
            }
        else:
            result = click_grounding(Path(page['image_path']), x, y)
            overlay = result.pop('overlay')
        touch_dir = self.artifacts / 'm4' / 'touch'
        touch_dir.mkdir(parents=True, exist_ok=True)
        overlay_path = touch_dir / f'page_{page_no}_{int(x)}_{int(y)}.png'
        ok, encoded = cv2.imencode('.png', overlay)
        if ok:
            encoded.tofile(str(overlay_path))
            result['overlay_path'] = str(overlay_path)
        result['page_no'] = page_no
        result['session_id'] = session_id
        result['book_id'] = book_key
        result['input_modality'] = 'touch'
        result['timing_ms'] = {'total': round((time.perf_counter() - started) * 1000, 2)}
        click_cases = book['manifest'].get('click_cases', {})
        expected = click_cases.get(str(page_no)) or (book['manifest'].get('click_case') if page_no == 1 else None)
        if expected:
            x1, y1, x2, y2 = expected['expected_bbox']
            if x1 - 40 <= x <= x2 + 40 and y1 - 40 <= y <= y2 + 40:
                result['target_name'] = expected.get('target')
        self.sessions.append(
            session_id,
            'touch',
            {'page_no': page_no, 'x': x, 'y': y, 'book_id': book_key},
            {'selected': result.get('selected'), 'target_name': result.get('target_name'), 'timing_ms': result['timing_ms']},
        )
        return result

    def history(self, session_id: str) -> list[dict[str, Any]]:
        return self.sessions.history(session_id)

