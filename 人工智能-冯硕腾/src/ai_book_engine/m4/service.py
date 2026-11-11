from __future__ import annotations

import base64
import json
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from ..grounding import click_grounding
from ..retrieval import HybridPageIndex, answer_question
from ..speech import recognize_vosk
from .session import SessionStore


class M4Unavailable(RuntimeError):
    pass


class M4DemoService:
    def __init__(self, package_root: Path | None = None) -> None:
        self.package_root = package_root or Path(__file__).resolve().parents[3]
        self.artifacts = self.package_root / 'artifacts'
        self.story_state = json.loads(
            (self.artifacts / 'structured' / 'story_state.json').read_text(encoding='utf-8')
        )
        self.m1_state = json.loads(
            (self.artifacts / 'm1' / 'sample_book.json').read_text(encoding='utf-8')
        )
        self.manifest = json.loads(
            (self.artifacts / 'samples' / 'manifest.json').read_text(encoding='utf-8')
        )
        self.index = HybridPageIndex(self.story_state)
        self.sessions = SessionStore()
        self.vosk_model = self.package_root / 'models' / 'vosk-model-small-cn-0.22'

    def info(self) -> dict[str, Any]:
        return {
            'mode': 'public-sample-m4',
            'book': self.m1_state['book'],
            'questions': [
                '小兔朵朵为什么把雨伞分给小松鼠？',
                '小松鼠送给朵朵什么礼物？',
                '雨停以后发生了什么？',
                '哪些页面出现了小松鼠？',
            ],
            'capabilities': {
                'text_qa': True,
                'voice_input': self.vosk_model.exists(),
                'voice_output_browser': True,
                'video_clip_search': True,
                'touch_grounding': True,
                'multimodal_history': True,
            },
            'targets': {
                'answer_accuracy': 0.60,
                'speech_to_first_audio_seconds': 2.0,
            },
            'notice': 'M4公开样图演示：视频时间段由分镜表定位，正式视频待M3生成',
        }

    def ask_text(self, session_id: str, question: str) -> dict[str, Any]:
        started = time.perf_counter()
        memory = self.sessions.memory(session_id)
        result = answer_question(self.story_state, self.index, question, memory=memory)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        result['session_id'] = session_id
        result['input_modality'] = 'text'
        result['answer_text_for_tts'] = result['answer']
        result['timing_ms'] = {'retrieval': elapsed_ms, 'total': elapsed_ms}
        self.sessions.append(
            session_id,
            'text',
            {'question': question},
            {'answer': result['answer'], 'evidence_pages': result['evidence_pages'], 'video_clips': result['video_clips'], 'timing_ms': result['timing_ms']},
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

    def ask_audio(self, session_id: str, audio_base64: str) -> dict[str, Any]:
        if not self.vosk_model.exists():
            raise M4Unavailable('Vosk中文模型未安装，请先运行models/download_models.py')
        started = time.perf_counter()
        wav_path = self._decode_wav(audio_base64)
        asr_started = time.perf_counter()
        try:
            asr = recognize_vosk(wav_path, self.vosk_model)
        finally:
            try:
                wav_path.unlink()
            except OSError:
                pass
        question = asr.get('text', '').replace(' ', '')
        if not question:
            raise ValueError('语音中没有识别出有效文字')
        asr_ms = round((time.perf_counter() - asr_started) * 1000, 2)
        result = self.ask_text(session_id, question)
        result['timing_ms']['asr'] = asr_ms
        result['timing_ms']['speech_total'] = round((time.perf_counter() - started) * 1000, 2)
        result['input_modality'] = 'voice'
        result['asr'] = asr
        result['original_question'] = question
        turns = self.sessions.history(session_id)
        if turns:
            turns[-1]['modality'] = 'voice'
            turns[-1]['user']['asr_text'] = question
            turns[-1]['assistant']['timing_ms'] = result['timing_ms']
        return result

    def touch(self, session_id: str, page_no: int, x: float, y: float) -> dict[str, Any]:
        started = time.perf_counter()
        page = next((p for p in self.story_state['pages'] if int(p['page_no']) == int(page_no)), None)
        if page is None:
            raise ValueError(f'不存在第{page_no}页')
        result = click_grounding(Path(page['image_path']), x, y)
        overlay = result.pop('overlay')
        touch_dir = self.artifacts / 'm4' / 'touch'
        touch_dir.mkdir(parents=True, exist_ok=True)
        overlay_path = touch_dir / f'page_{page_no}_{int(x)}_{int(y)}.png'
        import cv2
        ok, encoded = cv2.imencode('.png', overlay)
        if ok:
            encoded.tofile(str(overlay_path))
            result['overlay_path'] = str(overlay_path)
        result['page_no'] = page_no
        result['session_id'] = session_id
        result['input_modality'] = 'touch'
        result['timing_ms'] = {'total': round((time.perf_counter() - started) * 1000, 2)}
        expected = self.manifest.get('click_case') if page_no == 1 else None
        if expected:
            cx = (expected['expected_bbox'][0] + expected['expected_bbox'][2]) / 2
            cy = (expected['expected_bbox'][1] + expected['expected_bbox'][3]) / 2
            if ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 < 80:
                result['target_name'] = expected.get('target')
        self.sessions.append(
            session_id,
            'touch',
            {'page_no': page_no, 'x': x, 'y': y},
            {'selected': result.get('selected'), 'target_name': result.get('target_name'), 'timing_ms': result['timing_ms']},
        )
        return result

    def history(self, session_id: str) -> list[dict[str, Any]]:
        return self.sessions.history(session_id)

