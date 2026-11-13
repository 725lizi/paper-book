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

from ai_book_engine.m1.analysis import assess_text_quality
from ai_book_engine.m1.contracts import validate_book_state
from ai_book_engine.m1.evaluation import EvaluationNotConfigured, submit_cases
from ai_book_engine.m1.pipeline import build_m1_from_manifest
from ai_book_engine.m1.ingest import load_source_pages
from model_gateway.config import load_gateway_config


class M1PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        manifest = PACKAGE_ROOT / 'artifacts' / 'samples' / 'manifest.json'
        output = Path(cls.temp.name) / 'sample_book.json'
        cls.result = build_m1_from_manifest(manifest, output)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_schema_is_valid(self):
        self.assertEqual(validate_book_state(self.result), [])

    def test_required_content_fields(self):
        first = self.result['pages'][0]
        for key in ['page_no', 'text', 'visual_content', 'characters', 'scene', 'narrative_order', 'character_image_links']:
            self.assertIn(key, first)
        self.assertEqual(first['narrative_order'], 'P001')

    def test_characters_link_to_visual_instances(self):
        for page in self.result['pages']:
            ids = {c['character_id'] for c in page['characters']}
            for link in page['character_image_links']:
                self.assertIn(link['character_id'], ids)
                self.assertTrue(link['visual_instance_id'].startswith(page['narrative_order']))

    def test_story_sequence(self):
        self.assertEqual(self.result['story']['sequence'], ['P001', 'P002', 'P003'])
        self.assertGreaterEqual(len(self.result['story']['events']), 3)

    def test_empty_and_low_confidence_flags(self):
        empty = assess_text_quality({'text': '', 'lines': []})
        self.assertIn('empty_text', empty['quality_flags'])
        low = assess_text_quality({'text': '测试', 'lines': [{'score': 0.2}]})
        self.assertIn('low_average_confidence', low['quality_flags'])

    def test_deepseek_flash_is_factory_configured(self):
        config = load_gateway_config()
        self.assertIn('deepseek_flash', config.providers)
        self.assertEqual(config.providers['deepseek_flash'].model, 'deepseek-flash')

    def test_evaluation_pending_contract(self):
        with self.assertRaises(EvaluationNotConfigured):
            submit_cases([], endpoint='')

    def test_pdf_clickable_annotation(self):
        pdf = PACKAGE_ROOT / 'artifacts' / 'm1' / 'annotated_sample.pdf'
        pages = load_source_pages(pdf, Path(self.temp.name) / 'annotation', dpi=150)
        self.assertTrue(pages[0].hotspots)
        self.assertEqual(pages[0].hotspots[0]['type'], 'Link')
        self.assertIn('mushroom', pages[0].hotspots[0]['label'])


if __name__ == '__main__':
    unittest.main()

