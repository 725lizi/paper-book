from __future__ import annotations

import unittest

from backend.voice.normalization import normalize_voice_query


class VoiceNormalizationTest(unittest.TestCase):
    def test_domain_aliases(self):
        cases = {
            '\u4e0e\u537f\u4ee5\u540e\u53d1\u751f\u4e86\u4ec0\u4e48': '\u96e8\u505c\u4ee5\u540e\u53d1\u751f\u4e86\u4ec0\u4e48',
            '\u54ea\u4e9b\u63a9\u9762\u51fa\u73b0\u677e\u624b': '\u54ea\u4e9b\u9875\u9762\u51fa\u73b0\u677e\u9f20',
            '\u5c0f\u677e\u9f20\u9001\u7ed9\u4e86\u72ec\u5750\u4ec0\u4e48\u793c\u7269': '\u5c0f\u677e\u9f20\u9001\u7ed9\u4e86\u6735\u6735\u4ec0\u4e48\u793c\u7269',
        }
        for original, expected in cases.items():
            result = normalize_voice_query(original, '\u4e00\u8d77\u642d\u79ef\u6728\u5427')
            self.assertEqual(result.normalized, expected)
            self.assertTrue(result.corrections)

    def test_book_context_grammar_does_not_encode_answer(self):
        result = normalize_voice_query('\u4ed6\u4eec\u5728\u7b54\u4ec0\u4e48', '\u4e00\u8d77\u642d\u79ef\u6728\u5427')
        self.assertEqual(result.normalized, '\u4ed6\u4eec\u5728\u642d\u4ec0\u4e48')
        self.assertNotIn('\u57ce\u5821', result.normalized)

    def test_unrelated_text_is_not_rewritten(self):
        for query in ('\u4f60\u662f\u8c01\u554a', '\u4e2d\u56fd\u5730\u5740\u5927\u5b66\u5317\u4eac'):
            result = normalize_voice_query(query, '\u4e00\u8d77\u642d\u79ef\u6728\u5427')
            self.assertEqual(result.normalized, query)
            self.assertFalse(result.changed)


if __name__ == '__main__':
    unittest.main()
