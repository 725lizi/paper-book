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
        self.assertEqual(zh.get('source'), 'page_object_catalog')
        self.assertEqual(en.get('source'), 'page_object_catalog')

    def test_expanded_official_query_set_covers_script_questions(self):
        cases = json.loads((OFFICIAL / 'official_qa_cases.json').read_text(encoding='utf-8'))
        self.assertEqual(len(cases['books']['official_zh']), 16)
        self.assertEqual(len(cases['books']['official_en']), 17)

    def test_paraphrased_questions_route_to_story_facts(self):
        service = M4DemoService(PACKAGE_ROOT)
        cases = [
            ('official_zh', '\u4ed6\u4eec\u7528\u79ef\u6728\u642d\u4e86\u4ec0\u4e48\uff1f', 2),
            ('official_zh', '\u79ef\u6728\u5854\u4e3a\u4ec0\u4e48\u584c\u4e86\uff1f', 5),
            ('official_en', 'Who was frightened during the movie?', 7),
            ('official_en', 'What is the blue machine?', 7),
        ]
        for book_id, question, expected_page in cases:
            result = service.ask_text(f'paraphrase-{book_id}', question, book_id)
            self.assertIn(expected_page, result['evidence_pages'])
            self.assertEqual(result['generator'], 'official_story_knowledge_base')

    def test_knowledge_route_preserves_multi_turn_memory(self):
        service = M4DemoService(PACKAGE_ROOT)
        first = service.ask_text('memory-case', '\u82b1\u82b1\u4e3a\u4ec0\u4e48\u4e0d\u9ad8\u5174\uff1f', 'official_zh')
        second = service.ask_text('memory-case', '\u5979\u540e\u6765\u5f00\u5fc3\u5417\uff1f', 'official_zh')
        self.assertEqual(first['evidence_pages'], [8])
        self.assertIn(11, second['evidence_pages'])
        self.assertEqual(second['generator'], 'official_story_knowledge_base')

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

    def test_interactive_commands_return_player_actions(self):
        service = M4DemoService(PACKAGE_ROOT)
        highlight = service.ask_text(
            'cmd-highlight', '\u9ad8\u4eae\u201c\u751f\u65e5\u5feb\u4e50\u201d', 'official_zh'
        )
        self.assertEqual(highlight['action']['type'], 'highlight_text')
        self.assertIn(10, highlight['action']['pages'])
        self.assertTrue(highlight['action']['rectangles'])

        text = service.ask_text(
            'cmd-text', '\u627e\u5230\u201c\u8fd8\u4e0d\u50bb\u201d', 'official_zh'
        )
        self.assertEqual(text['action']['type'], 'find_text')
        self.assertEqual(text['action']['rectangles'][0]['page_no'], 12)

        frame = service.ask_text(
            'cmd-frame', '\u627e\u5230\u4e24\u4eba\u89c1\u9762\u7684\u753b\u9762', 'official_zh'
        )
        self.assertEqual(frame['action']['type'], 'find_frame')
        self.assertEqual(frame['evidence_pages'], [10])
        self.assertTrue(frame['action']['pause'])

        click = service.ask_text(
            'cmd-click', '\u70b9\u51fb\u9ec4\u7c73\u56e2', 'official_zh'
        )
        self.assertEqual(click['action']['type'], 'click_object')
        self.assertEqual(click['action']['page_no'], 10)

        resume = service.ask_text('cmd-resume', 'continue', 'official_en')
        self.assertEqual(resume['action']['type'], 'resume')
        self.assertFalse(resume['action']['pause'])


if __name__ == '__main__':
    unittest.main()
