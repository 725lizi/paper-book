from __future__ import annotations

import json
import unittest
from pathlib import Path

from ai_book_engine.m4.service import M4DemoService


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
OFFICIAL = PACKAGE_ROOT / 'artifacts' / 'official'


class OfficialBookTest(unittest.TestCase):
    def test_m1_and_m2_cover_both_official_books(self):
        expected = {'zh': 12, 'en': 28}
        for language, page_count in expected.items():
            state = json.loads(
                (OFFICIAL / language / 'm1_book_state.json').read_text(encoding='utf-8')
            )
            story = json.loads(
                (OFFICIAL / language / 'm2' / 'story_package.json').read_text(encoding='utf-8')
            )
            self.assertEqual(len(state['pages']), page_count)
            self.assertEqual(len(story['story']['shots']), page_count)
            self.assertGreaterEqual(story['story']['shots'][-1]['end'], 100)
            self.assertLessEqual(story['story']['shots'][-1]['end'], 200)

    def test_official_touch_targets_are_resolved(self):
        service = M4DemoService(PACKAGE_ROOT)
        zh = service.touch('touch-official-zh', 1, 505, 647, 'official_zh')
        en = service.touch('touch-official-en', 24, 680, 545, 'official_en')
        self.assertEqual(zh.get('target_name'), '\u79ef\u6728\u57ce\u5821')
        self.assertEqual(en.get('target_name'), 'Talking car')

    def test_cross_page_questions_have_correct_evidence(self):
        service = M4DemoService(PACKAGE_ROOT)
        cases = [
            ('official_zh', '\u57ce\u5821\u4e3a\u4ec0\u4e48\u4f1a\u5012\uff1f', 5),
            ('official_zh', '\u82b1\u82b1\u751f\u65e5\u65f6\u4e3a\u4ec0\u4e48\u96be\u8fc7\uff1f', 8),
            ('official_en', 'Why is Kuan afraid of films?', 7),
            ('official_en', 'Why does Dad not talk about the film at dinner?', 28),
        ]
        for book_id, question, expected_page in cases:
            result = service.ask_text(f'test-{book_id}', question, book_id)
            self.assertIn(expected_page, result['evidence_pages'])
            self.assertTrue(result['answer'])
            self.assertTrue(result['video_clips'])


if __name__ == '__main__':
    unittest.main()
