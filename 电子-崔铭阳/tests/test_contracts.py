"""接口契约测试：样例必须合法，常见错法必须被拦下。"""

from __future__ import annotations

import copy
import unittest

from cmy.contracts.schemas import SAMPLES, SCHEMAS, validate, validate_named


class SampleValidityTest(unittest.TestCase):
    def test_every_schema_has_valid_sample(self):
        for name in SCHEMAS:
            self.assertIn(name, SAMPLES, f"{name} 缺少样例")
            self.assertEqual(validate_named(name, SAMPLES[name]), [], f"{name} 样例不合法")

    def test_unknown_schema(self):
        self.assertTrue(validate_named("nope.request", {}))


class InvalidPayloadTest(unittest.TestCase):
    def test_asr_missing_text(self):
        payload = copy.deepcopy(SAMPLES["asr.response"])
        del payload["text"]
        self.assertTrue(validate_named("asr.response", payload))

    def test_asr_confidence_out_of_range(self):
        payload = copy.deepcopy(SAMPLES["asr.response"])
        payload["confidence"] = 1.5
        self.assertTrue(validate_named("asr.response", payload))

    def test_tts_empty_text(self):
        payload = copy.deepcopy(SAMPLES["tts.request"])
        payload["text"] = ""
        self.assertTrue(validate_named("tts.request", payload))

    def test_touch_bbox_wrong_length(self):
        payload = copy.deepcopy(SAMPLES["touch.response"])
        payload["objects"][0]["bbox"] = [1, 2, 3]
        self.assertTrue(validate_named("touch.response", payload))

    def test_touch_negative_coordinate(self):
        payload = copy.deepcopy(SAMPLES["touch.request"])
        payload["x"] = -5
        self.assertTrue(validate_named("touch.request", payload))

    def test_health_missing_uptime(self):
        payload = copy.deepcopy(SAMPLES["health.response"])
        del payload["uptime_ms"]
        self.assertTrue(validate_named("health.response", payload))

    def test_wrong_type(self):
        self.assertTrue(validate({"x": "1"}, {"type": "object", "properties": {"x": {"type": "integer"}}}))

    def test_additional_properties_false(self):
        schema = {"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": False}
        self.assertTrue(validate({"a": "x", "b": 1}, schema))


if __name__ == "__main__":
    unittest.main()
