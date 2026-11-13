from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parent
sys.path.insert(0, str(PACKAGE_ROOT / 'src'))
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient
from ai_book_engine.m2.generator import build_story_package


class M2StoryPackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        state_path = PACKAGE_ROOT / 'artifacts' / 'm1' / 'sample_book.json'
        cls.state = json.loads(state_path.read_text(encoding='utf-8'))
        cls.package = build_story_package(cls.state, Path(cls.temp.name), use_deepseek=False)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_story_and_shots_cover_all_pages(self):
        shots = self.package['story']['shots']
        self.assertEqual(len(shots), len(self.state['pages']))
        self.assertEqual([shot['page_no'] for shot in shots], [1, 2, 3])
        self.assertEqual(self.package['quality']['status'], 'pass')

    def test_shot_continuity_and_prompts(self):
        shots = self.package['story']['shots']
        for index, shot in enumerate(shots):
            self.assertTrue(shot['visual_prompt'])
            self.assertTrue(shot['narration'])
            self.assertTrue(shot['start_state'])
            self.assertTrue(shot['end_state'])
            self.assertEqual(shot['start'], index * 9.0)
        self.assertEqual(shots[1]['start'], shots[0]['end'])

    def test_wu_handoff_files(self):
        output = Path(self.temp.name)
        self.assertTrue((output / 'story_package.json').exists())
        self.assertTrue((output / 'wu_storyboard_handoff.json').exists())
        self.assertTrue((output / 'wu_storyboard_handoff.md').exists())


class M2ApiTest(unittest.TestCase):
    def test_m2_demo_api(self):
        from backend.main import app
        response = TestClient(app).get('/api/m2/demo')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['schema_version'], 'm2.0')
        self.assertEqual(len(response.json()['story']['shots']), 3)

    def test_m2_english_api(self):
        from backend.main import app
        response = TestClient(app).get('/api/m2/demo?book_id=en')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['book']['title'], "Duoduo's Umbrella")


if __name__ == '__main__':
    unittest.main()
