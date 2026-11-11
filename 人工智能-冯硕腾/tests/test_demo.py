from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_book_engine.cli import run_demo  # noqa: E402


class DemoAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.summary = run_demo()

    def test_all_pages_structured(self) -> None:
        self.assertEqual(self.summary["ocr_pages"], 3)
        self.assertEqual(self.summary["story_pages"], 3)

    def test_ocr_extracts_text(self) -> None:
        self.assertGreaterEqual(self.summary["ocr_chars"], 30)

    def test_qa_returns_evidence(self) -> None:
        self.assertEqual(self.summary["qa_cases"], self.summary["qa_with_evidence"])

    def test_grounding_is_in_range(self) -> None:
        self.assertGreaterEqual(self.summary["grounding_iou"], 0.0)
        self.assertLessEqual(self.summary["grounding_iou"], 1.0)


if __name__ == "__main__":
    unittest.main()

