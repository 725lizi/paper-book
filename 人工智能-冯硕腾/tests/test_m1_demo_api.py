from __future__ import annotations

import sys
import unittest
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parent
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient


class M1DemoApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.main import app
        cls.client = TestClient(app)

    def test_demo_payload(self):
        response = self.client.get('/api/m1/demo')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['mode'], 'public-sample-zh')
        self.assertEqual(len(data['pages']), 3)
        self.assertEqual(data['metrics']['character_count'], 2)
        self.assertEqual(data['touch']['target'], '小蘑菇')

    def test_demo_asset(self):
        response = self.client.get('/api/m1/assets/page-1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['content-type'], 'image/png')
        self.assertGreater(len(response.content), 1000)

    def test_unknown_asset_is_404(self):
        response = self.client.get('/api/m1/assets/not-allowed')
        self.assertEqual(response.status_code, 404)

    def test_bilingual_demo(self):
        response = self.client.get('/api/m1/demo?book_id=en')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['book_id'], 'en')
        self.assertGreater(response.json()['metrics']['ocr_char_accuracy'], 0.8)


if __name__ == '__main__':
    unittest.main()

