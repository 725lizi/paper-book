from __future__ import annotations

import sys
import unittest
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parent
sys.path.insert(0, str(PACKAGE_ROOT / 'src'))
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient
from ai_book_engine.m4.service import M4DemoService


class M4ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = M4DemoService(PACKAGE_ROOT)

    def test_text_qa_has_evidence_and_clip(self):
        result = self.service.ask_text('svc-test', '小松鼠送给朵朵什么礼物？')
        self.assertIn(3, result['evidence_pages'])
        self.assertTrue(result['video_clips'])
        self.assertIn('松果', result['answer'])

    def test_touch_and_history(self):
        result = self.service.touch('svc-test', 1, 858, 574)
        self.assertEqual(result['target_name'], '小蘑菇')
        self.assertTrue(result['selected']['contains_click'])
        turns = self.service.history('svc-test')
        self.assertEqual([turn['modality'] for turn in turns], ['text', 'touch'])

    def test_info_capabilities(self):
        info = self.service.info()
        self.assertTrue(info['capabilities']['text_qa'])
        self.assertTrue(info['capabilities']['video_clip_search'])
        self.assertTrue(info['capabilities']['multimodal_history'])

    def test_english_text_qa(self):
        result = self.service.ask_text('svc-en', 'What gift did Little Squirrel give Duoduo?', 'en')
        self.assertEqual(result['book_id'], 'en')
        self.assertIn(3, result['evidence_pages'])
        self.assertIn('acorn', result['answer'].lower())


class M4ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.main import app
        cls.client = TestClient(app)

    def test_m4_api_flow(self):
        info = self.client.get('/api/m4/demo')
        self.assertEqual(info.status_code, 200)
        answer = self.client.post('/api/m4/ask', json={
            'session_id': 'api-m4-test',
            'question': '雨停以后发生了什么？',
        })
        self.assertEqual(answer.status_code, 200)
        self.assertIn(3, answer.json()['evidence_pages'])
        touch = self.client.post('/api/m4/touch', json={
            'session_id': 'api-m4-test',
            'page_no': 1,
            'x': 858,
            'y': 574,
        })
        self.assertEqual(touch.status_code, 200)
        self.assertEqual(touch.json()['target_name'], '小蘑菇')
        history = self.client.get('/api/m4/history/api-m4-test')
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.json()['turns']), 2)

    def test_m4_command_route(self):
        response = self.client.post('/api/m4/command', json={
            'session_id': 'api-m4-command',
            'book_id': 'official_zh',
            'question': '\u627e\u5230\u4e24\u4eba\u89c1\u9762\u7684\u753b\u9762',
        })
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['action']['type'], 'find_frame')
        self.assertEqual(body['evidence_pages'], [10])


if __name__ == '__main__':
    unittest.main()

