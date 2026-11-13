"""埋点格式、采集、统计、台账无关的纯逻辑测试。"""

from __future__ import annotations

import json
import os
import unittest

from cmy import envfmt
from cmy.latency.collector import ingest
from cmy.latency.recorder import Recorder
from cmy.latency.report import (
    budget_verdict,
    e2e_durations,
    percentile,
    stage_rows,
    stats,
    to_markdown,
    voice_runs,
    voice_summary,
    voice_verdict,
)
from cmy.latency.schema import first_audio_at_ms, is_marker, make_span, validate_span


class SpanSchemaTest(unittest.TestCase):
    def test_make_span_is_valid(self):
        s = make_span("llm", "run-1", dur_ms=12.5)
        self.assertEqual(validate_span(s), [])
        self.assertEqual(s["v"], 1)
        self.assertIn("ts_wall", s)

    def test_missing_required_field(self):
        s = make_span("llm", "run-1")
        del s["dur_ms"]
        self.assertTrue(any("dur_ms" in e for e in validate_span(s)))

    def test_bad_name(self):
        s = make_span("LLM", "run-1")
        self.assertTrue(validate_span(s))

    def test_negative_duration(self):
        s = make_span("llm", "run-1", dur_ms=-3)
        self.assertTrue(validate_span(s))

    def test_bad_tier_status_attempt(self):
        for kwargs in ({"tier": "cloud"}, {"status": "fine"}, {"attempt": 0}):
            s = make_span("llm", "run-1", **kwargs)
            self.assertTrue(validate_span(s), kwargs)

    def test_empty_ids(self):
        s = make_span("llm", "  ")
        self.assertTrue(validate_span(s))


class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = envfmt.temp_dir("latency-")
        self.path = os.path.join(self.tmp, "latency.jsonl")

    def test_roundtrip(self):
        rec = Recorder(self.path)
        rec.add(make_span("asr", "run-1", dur_ms=100))
        rec.add(make_span("llm", "run-1", dur_ms=200))
        rows, bad = envfmt.read_jsonl(self.path)
        self.assertEqual(len(rows), 2)
        self.assertEqual(bad, 0)
        self.assertEqual([r["name"] for r in rows], ["asr", "llm"])

    def test_corrupted_last_line_is_skipped(self):
        rec = Recorder(self.path)
        rec.add(make_span("asr", "run-1", dur_ms=100))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write('{"broken": \n')
        rows, bad = envfmt.read_jsonl(self.path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(bad, 1)

    def test_strict_mode_rejects_invalid(self):
        rec = Recorder(self.path)
        with self.assertRaises(ValueError):
            rec.add({"name": "llm"})


class StatsTest(unittest.TestCase):
    def test_percentile_nearest_rank(self):
        vals = [10, 20, 30, 40, 100]
        self.assertEqual(percentile(vals, 0.50), 30)
        self.assertEqual(percentile(vals, 0.95), 100)
        self.assertEqual(percentile([], 0.95), 0.0)

    def test_stats_fields(self):
        st = stats([10, 20, 30])
        self.assertEqual(st["count"], 3)
        self.assertEqual(st["max"], 30)
        self.assertEqual(st["mean"], 20)

    def test_e2e_excludes_degraded_markers(self):
        spans = [
            make_span("asr", "run-1", dur_ms=10),
            make_span("llm", "run-1", dur_ms=5),
            make_span("llm", "run-1", dur_ms=100, status="degraded"),
        ]
        self.assertEqual(e2e_durations(spans), [15.0])

    def test_stage_rows_orders_known_stages(self):
        spans = [
            make_span("llm", "run-1", dur_ms=200),
            make_span("asr", "run-1", dur_ms=100),
            make_span("custom_thing", "run-1", dur_ms=1),
        ]
        names = [r["name"] for r in stage_rows(spans)]
        self.assertLess(names.index("asr"), names.index("llm"))
        self.assertIn("custom_thing", names)
        self.assertTrue(names[-1].startswith("e2e"))


class VoiceMetricTest(unittest.TestCase):
    """官方 2 秒口径：话音结束 → TTS 首音。

    这些用例的目的不是测数字，而是保证"没有锚点就绝不说话"：
    缺锚点、时钟倒挂、合成/mock 数据都不能产生误导性的"达标"。
    """

    def _run(self, backend="real", *, eos=100.0, first=1000.0, estimated=False, run_id="run-1"):
        return [
            make_span("speech_end", run_id, tier="browser", start_ms=eos, dur_ms=0, attrs={"marker": True, "backend": backend}),
            make_span(
                "playback",
                run_id,
                tier="browser",
                start_ms=900.0,
                dur_ms=100.0,
                attrs={"backend": backend, "first_audio_at_ms": first, "estimated": estimated},
            ),
        ]

    def test_basic_delta(self):
        rows, missing, invalid = voice_runs(self._run())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ms"], 900.0)
        self.assertEqual((missing, invalid), (0, 0))

    def test_missing_anchor_is_counted_not_guessed(self):
        spans = [make_span("speech_end", "run-1", start_ms=10, attrs={"marker": True})]
        rows, missing, _ = voice_runs(spans)
        self.assertEqual(rows, [])
        self.assertEqual(missing, 1)

    def test_clock_backwards_is_rejected(self):
        rows, _, invalid = voice_runs(self._run(eos=500.0, first=400.0))
        self.assertEqual(rows, [])
        self.assertEqual(invalid, 1)

    def test_marker_not_in_stage_rows(self):
        rows = stage_rows(self._run())
        self.assertNotIn("speech_end", [r["name"] for r in rows])

    def test_first_audio_fallback_phase(self):
        span = make_span("playback", "run-1", start_ms=321.0, attrs={"phase": "first_audio"})
        self.assertEqual(first_audio_at_ms(span), 321.0)
        self.assertIsNone(first_audio_at_ms(make_span("playback", "run-1")))
        self.assertTrue(is_marker(make_span("speech_end", "run-1")))

    def test_synthetic_and_mock_never_get_official_verdict(self):
        self.assertIn("不判定", voice_verdict("synthetic", 300, {"official": {"e2e_voice": 2000}})[0])
        verdict, basis = voice_verdict("mock", 300, {"official": {"e2e_voice": 2000}})
        self.assertIn("仅参考", verdict)
        self.assertIn("真实服务", basis)

    def test_real_verdict_uses_official_target(self):
        budget = {"official": {"e2e_voice": 2000, "stat": "p95"}}
        self.assertEqual(voice_verdict("real", 1500, budget)[0], "达标")
        self.assertEqual(voice_verdict("real", 2500, budget)[0], "超门槛")

    def test_voice_summary_groups_by_backend(self):
        spans = self._run(backend="mock") + self._run(backend="real", run_id="run-2")
        summary = voice_summary(spans, {"official": {"e2e_voice": 2000, "stat": "p95"}})
        backends = [g["backend"] for g in summary["groups"]]
        self.assertEqual(sorted(backends), ["mock", "real"])

    def test_markdown_has_official_section(self):
        md = to_markdown(self._run(backend="mock"), {"official": {"e2e_voice": 2000, "stat": "p95"}}, source="t.jsonl")
        self.assertIn("话音结束 → TTS 首音", md)
        self.assertIn("仅参考", md)
        self.assertIn("分环节统计", md)


class BudgetTest(unittest.TestCase):
    def test_internal_target_only(self):
        verdict, basis = budget_verdict("llm", 50, {"official": {"llm": None}, "internal": {"llm": 100}})
        self.assertEqual(verdict, "内部目标内")
        self.assertIn("非官方", basis)

    def test_official_over_limit(self):
        verdict, _ = budget_verdict("llm", 80, {"official": {"llm": 50}, "internal": {"llm": 100}})
        self.assertEqual(verdict, "超门槛")

    def test_unknown_gate(self):
        verdict, basis = budget_verdict("llm", 80, {"official": {}, "internal": {}})
        self.assertEqual(verdict, "门槛未定")

    def test_markdown_marks_synthetic(self):
        spans = [make_span("llm", "run-1", dur_ms=100, attrs={"synthetic": True})]
        md = to_markdown(spans, {}, source="test.jsonl")
        self.assertIn("synthetic", md)
        self.assertIn("不得作为参赛实测成绩", md)


class CollectorTest(unittest.TestCase):
    def test_ingest_mixed_payload(self):
        tmp = envfmt.temp_dir("collector-")
        path = os.path.join(tmp, "latency.jsonl")
        rec = Recorder(path)
        good = make_span("llm", "run-1", dur_ms=1)
        bad = dict(good)
        bad["dur_ms"] = "不是数字"
        result = ingest({"spans": [good, bad, good]}, recorder=rec)
        self.assertEqual(result["accepted"], 2)
        self.assertEqual(result["skipped"], 1)
        rows, _ = envfmt.read_jsonl(path)
        self.assertEqual(len(rows), 2)

    def test_ingest_rejects_non_list(self):
        result = ingest({"spans": "nope"})
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
