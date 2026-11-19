# -*- coding: utf-8 -*-
"""角色归并模块单元测试（纯标准库，离线可跑）。

夹具数据取自《角色名册定稿.json》的定稿特征。运行：
  python tests/test_character_merge.py
"""
from __future__ import annotations

import copy
import importlib.util
import sys
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]

# 直接按文件路径加载模块：绕开 ai_book_engine 包初始化里的 cv2/onnxruntime 等
# 重依赖，保证角色归并模块本身在任何纯标准库环境都能测试。
_MODULE_PATH = PACKAGE_ROOT / "src" / "ai_book_engine" / "m1" / "character_merge.py"
_spec = importlib.util.spec_from_file_location("character_merge", _MODULE_PATH)
character_merge = importlib.util.module_from_spec(_spec)
sys.modules["character_merge"] = character_merge
_spec.loader.exec_module(character_merge)

AUTO_MERGE_THRESHOLD = character_merge.AUTO_MERGE_THRESHOLD
CharacterMergeEngine = character_merge.CharacterMergeEngine
apply_to_book_state = character_merge.apply_to_book_state
feature_pair_similarity = character_merge.feature_pair_similarity
_Feature = character_merge._Feature

# ---------- 名册夹具（取定稿特征） ----------

KUAN_P4 = {
    "name": "Kuan", "aliases": ["红发男孩"],
    "species": "人类", "gender_or_age": "男童",
    "main_colors": ["深红色", "蓝色", "绿色", "黄色"],
    "signature_marks": ["黄色领结", "蓝色短袖Polo衫", "绿色短裤", "黄色鞋", "两颗明显门牙"],
    "appearance": "红棕色刺猬头男孩，穿蓝色上衣、绿色短裤",
}
KUAN_P26 = {
    "name": "Kuan", "aliases": [],
    "species": "人类", "gender_or_age": "男童",
    "main_colors": ["橙色", "黑色", "黄色"],
    "signature_marks": ["橙黑条纹居家服", "黄色鞋"],
    "appearance": "红棕色刺猬头男孩，穿橙黑条纹长袖居家服",
}
DAD_P7 = {
    "name": "未命名角色1", "aliases": ["爸爸"],
    "species": "人类", "gender_or_age": "成年男性",
    "main_colors": ["深绿色", "红棕色", "白色"],
    "signature_marks": ["黑框眼镜", "绿色外套", "红棕色长裤"],
    "appearance": "红棕色短卷发，戴黑框眼镜的成年男性，穿绿色外套",
}
DAD_P9 = {
    "name": "未命名角色2", "aliases": ["爸爸"],  # 名册定稿：Dad 的别名含“爸爸”，两页共有同一别名
    "species": "人类", "gender_or_age": "成年男性",
    "main_colors": ["酒红色", "黑色"],
    "signature_marks": ["光头", "浓密黑胡须", "酒红色肖像T恤"],
    "appearance": "光头、浓密黑胡须的成年男性，穿酒红色T恤",
}
HUANGMITUAN = {
    "name": "未命名角色3", "aliases": ["浅黄棕斑狗"],
    "species": "狗", "gender_or_age": None,
    "main_colors": ["浅黄色", "棕色", "红色"],
    "signature_marks": ["红色项圈", "背部棕色斑块", "深棕色耳尖", "上翘尾巴"],
    "appearance": "浅黄色短毛小狗，戴红色项圈",
}
SPOTTED_DOG = {
    "name": "未命名角色4", "aliases": ["黑白斑点狗"],
    "species": "狗", "gender_or_age": None,
    "main_colors": ["白色", "黑色"],
    "signature_marks": ["黑色眼罩状斑纹", "身体黑色斑块", "红色舌头"],
    "appearance": "白色短毛中型犬，头部和身体有黑色斑块",
}
GIRL_RED = {
    "name": "小女孩1", "aliases": ["小满"],
    "species": "人类", "gender_or_age": "女孩",
    "main_colors": ["红色", "白色"],
    "signature_marks": ["红色瓢虫背带裤", "白色短袖上衣"],
    "appearance": "黑色短发女孩，穿红色背带裤",
}


def _feature(obs: dict) -> _Feature:
    return _Feature.from_observation(obs, 1, 1)


class SimilarityTest(unittest.TestCase):
    def test_name_hit_is_decisive_even_when_looks_differ(self):
        sim = feature_pair_similarity(_feature(KUAN_P4), _feature(KUAN_P26))
        self.assertEqual(sim["score"], 1.0)
        self.assertIn("name_alias", sim["basis"])

    def test_species_mismatch_is_hard_gate(self):
        # 狗与女孩都有“红色”，旧单字 Jaccard 会误合并；物种硬门槛必须拦下
        sim = feature_pair_similarity(_feature(HUANGMITUAN), _feature(GIRL_RED))
        self.assertEqual(sim["score"], 0.0)
        self.assertEqual(sim["blocked"], "species_mismatch")

    def test_dad_two_looks_merge_only_with_name_evidence(self):
        named = feature_pair_similarity(_feature(DAD_P7), _feature(DAD_P9))
        self.assertEqual(named["score"], 1.0)  # 别名“爸爸”精确命中
        unnamed_a = {**DAD_P7, "aliases": []}
        unnamed_b = {**DAD_P9, "aliases": []}
        unnamed = feature_pair_similarity(_feature(unnamed_a), _feature(unnamed_b))
        # 没有名字证据时，眼镜绿外套 vs 光头酒红T恤 不够高置信度 → 不自动合并
        self.assertLess(unnamed["score"], AUTO_MERGE_THRESHOLD)

    def test_spotted_dog_not_huangmituan(self):
        # 同为“狗”，物种门槛不拦，靠颜色/特征低重叠分开
        sim = feature_pair_similarity(_feature(HUANGMITUAN), _feature(SPOTTED_DOG))
        self.assertLess(sim["score"], AUTO_MERGE_THRESHOLD)


class EngineTest(unittest.TestCase):
    def _run(self, observations: list[dict]) -> dict:
        engine = CharacterMergeEngine()
        for index, obs in enumerate(observations, start=1):
            engine.observe(obs, 1, index)
        return engine.finalize()

    def test_same_character_different_outfits_merges(self):
        result = self._run([KUAN_P4, KUAN_P26])
        self.assertEqual(len(result["records"]), 1)
        self.assertEqual(result["records"][0]["canonical_name"], "kuan")
        self.assertEqual(result["records"][0]["review_status"], "auto_pass")

    def test_dad_two_looks_named_merges_unnamed_does_not(self):
        merged = self._run([DAD_P7, DAD_P9])
        self.assertEqual(len(merged["records"]), 1)
        unnamed = self._run([{**DAD_P7, "aliases": []}, {**DAD_P9, "aliases": []}])
        self.assertEqual(len(unnamed["records"]), 2)
        global_merges = [e for e in unnamed["merge_log"] if e["action"] == "merge_global"]
        self.assertEqual(global_merges, [])

    def test_species_gate_never_merges(self):
        result = self._run([HUANGMITUAN, GIRL_RED])
        self.assertEqual(len(result["records"]), 2)

    def test_spotted_dog_and_huangmituan_stay_separate(self):
        result = self._run([HUANGMITUAN, SPOTTED_DOG])
        self.assertEqual(len(result["records"]), 2)

    def test_poster_and_prop_not_characters(self):
        poster = {"name": "超人（Superman）", "kind": "poster",
                  "appearance": "海报上的超人形象"}
        prop = {"name": "红色毛怪", "kind": "prop", "appearance": "书桌上的玩偶"}
        engine = CharacterMergeEngine()
        b1 = engine.observe(poster, 2, 1)
        b2 = engine.observe(prop, 2, 2)
        result = engine.finalize()
        for b in (b1, b2):
            self.assertTrue(b["character_id"].startswith("nonchar_"))
            self.assertEqual(b["review_status"], "excluded_not_character")
        self.assertEqual(result["records"], [])
        self.assertEqual(len(result["excluded"]), 2)
        self.assertTrue(any(e["action"] == "exclude" for e in result["merge_log"]))

    def test_fuzzy_band_flags_review_not_merge(self):
        # 两个无名角色：特征部分重叠但不完全一致 → 落模糊区间 [0.55, 0.75)
        a = {"name": "小女孩1", "aliases": [],
             "species": "人类", "gender_or_age": "女孩",
             "main_colors": ["粉色", "白色"],
             "signature_marks": ["粉色发饰", "粉色鞋", "粉白条纹短裤"],
             "appearance": "扎泡泡辫的女孩，穿粉色上衣和条纹短裤"}
        b = {"name": "小女孩2", "aliases": [],
             "species": "人类", "gender_or_age": "女孩",
             "main_colors": ["粉色", "白色", "蓝色"],
             "signature_marks": ["粉色发饰", "白色鞋", "蓝色短裤"],
             "appearance": "扎泡泡辫的女孩，穿白色上衣和条纹裤子"}
        score = feature_pair_similarity(_feature(a), _feature(b))["score"]
        self.assertGreaterEqual(score, character_merge.REVIEW_BAND_LOW)
        self.assertLess(score, AUTO_MERGE_THRESHOLD)
        engine = CharacterMergeEngine()
        bound_a = engine.observe(a, 3, 1)
        bound_b = engine.observe(b, 4, 1)
        result = engine.finalize()
        self.assertEqual(len(result["records"]), 2)  # 不自动合并
        for r in result["records"]:
            self.assertEqual(r["review_status"], "needs_human_review")
            self.assertTrue(r["candidates"], "模糊区间必须保留候选")
        self.assertTrue(any(e["action"] == "flag_review" for e in result["merge_log"]))
        self.assertNotEqual(bound_a["character_id"], bound_b["character_id"])

    def test_merge_log_fields_for_audit(self):
        result = self._run([KUAN_P4, KUAN_P26, DAD_P7, DAD_P9])
        for entry in result["merge_log"]:
            for key in ("action", "merged_ids", "into", "basis", "score", "reason"):
                self.assertIn(key, entry)
        merges = [e for e in result["merge_log"] if e["action"] in ("merge", "merge_global")]
        self.assertTrue(merges)


class BookStateTest(unittest.TestCase):
    def _book(self) -> dict:
        return {
            "schema_version": "m1.0",
            "book": {"title": "测试书"},
            "pages": [
                {
                    "page_no": 1, "text": {"raw": "", "normalized": "",
                                           "confidence_avg": 0.9, "quality_flags": [],
                                           "review_status": "auto_pass"},
                    "visual_content": {}, "scene": {}, "narrative_order": "P001",
                    "characters": [
                        {"character_id": "old_1", "name": "Kuan", "aliases": [],
                         "visual_instance_id": "P001_C01", "appearance": KUAN_P4["appearance"],
                         "action": "", "emotion": "", "bbox": None, "confidence": 0.9,
                         **{k: KUAN_P4[k] for k in ("species", "main_colors", "signature_marks", "gender_or_age")}},
                        {"character_id": "old_2", "name": "未命名角色1", "aliases": ["爸爸"],
                         "visual_instance_id": "P001_C02", "appearance": DAD_P7["appearance"],
                         "action": "", "emotion": "", "bbox": None, "confidence": 0.9,
                         **{k: DAD_P7[k] for k in ("species", "main_colors", "signature_marks", "gender_or_age")}},
                    ],
                    "character_image_links": [
                        {"character_id": "old_1", "name": "Kuan",
                         "visual_instance_id": "P001_C01", "bbox": None, "confidence": 0.9},
                        {"character_id": "old_2", "name": "未命名角色1",
                         "visual_instance_id": "P001_C02", "bbox": None, "confidence": 0.9},
                    ],
                },
                {
                    "page_no": 2, "text": {"raw": "", "normalized": "",
                                           "confidence_avg": 0.9, "quality_flags": [],
                                           "review_status": "auto_pass"},
                    "visual_content": {}, "scene": {}, "narrative_order": "P002",
                    "characters": [
                        {"character_id": "old_3", "name": "Kuan", "aliases": [],
                         "visual_instance_id": "P002_C01", "appearance": KUAN_P26["appearance"],
                         "action": "", "emotion": "", "bbox": None, "confidence": 0.9,
                         **{k: KUAN_P26[k] for k in ("species", "main_colors", "signature_marks", "gender_or_age")}},
                    ],
                    "character_image_links": [
                        {"character_id": "old_3", "name": "Kuan",
                         "visual_instance_id": "P002_C01", "bbox": None, "confidence": 0.9},
                    ],
                },
            ],
            "story": {}, "quality": {}, "provenance": {},
        }

    def test_stable_ids_backfilled_and_deterministic(self):
        first = apply_to_book_state(copy.deepcopy(self._book()))
        second = apply_to_book_state(copy.deepcopy(self._book()))
        ids_first = [c["character_id"] for p in first["pages"] for c in p["characters"]]
        ids_second = [c["character_id"] for p in second["pages"] for c in p["characters"]]
        self.assertEqual(ids_first, ids_second)  # 确定性
        self.assertEqual(ids_first, ["char_001", "char_002", "char_001"])  # Kuan 两页同 id
        for page in first["pages"]:
            char_ids = {c["character_id"] for c in page["characters"]}
            for link in page["character_image_links"]:
                self.assertIn(link["character_id"], char_ids)
        records = first["story"]["characters"]
        self.assertEqual(len(records), 2)
        self.assertEqual({r["character_id"] for r in records}, {"char_001", "char_002"})
        self.assertIn("character_merge", first["story"])
        self.assertTrue(first["story"]["character_merge"]["merge_log"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
