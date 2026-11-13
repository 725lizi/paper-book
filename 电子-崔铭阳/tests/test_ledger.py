"""素材台账校验器的测试：6 本 × 50 条能被正确统计与报缺。"""

from __future__ import annotations

import csv
import os
import unittest

from cmy import envfmt
from cmy.ledger import COLUMNS, EXPECTED_BOOKS, QUERIES_PER_BOOK, load, main, summarize


def write_ledger(path: str, books: int, per_book: int) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for b in range(1, books + 1):
            book = f"B{b:02d}"
            w.writerow(
                {
                    "素材类型": "绘本",
                    "素材编号": book,
                    "所属绘本": "—",
                    "文件名": f"{book}.pdf",
                    "格式": "PDF",
                    "分辨率或采样率": "300dpi",
                    "大小KB": "1000",
                    "页数或时长秒": "24",
                    "说话人/口音/噪声": "无",
                    "来源": "组委会",
                    "授权说明": "仅赛事使用",
                    "存放路径": f"assets/{book}/",
                    "盘点人": "崔铭阳",
                    "盘点日期": "2026-11-10",
                    "验收状态": "待验收",
                    "备注": "",
                }
            )
            for i in range(1, per_book + 1):
                w.writerow(
                    {
                        "素材类型": "Query音频",
                        "素材编号": f"Q-{book}-{i:03d}",
                        "所属绘本": book,
                        "文件名": f"{book}_q{i:03d}.wav",
                        "格式": "WAV",
                        "分辨率或采样率": "16kHz",
                        "大小KB": "300",
                        "页数或时长秒": "4.0",
                        "说话人/口音/噪声": "儿童/普通话/安静",
                        "来源": "组委会",
                        "授权说明": "仅赛事使用",
                        "存放路径": f"assets/query/{book}/",
                        "盘点人": "崔铭阳",
                        "盘点日期": "2026-11-10",
                        "验收状态": "待验收",
                        "备注": "",
                    }
                )


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = envfmt.temp_dir("ledger-")

    def test_complete_ledger(self):
        path = os.path.join(self.tmp, "ok.csv")
        write_ledger(path, EXPECTED_BOOKS, QUERIES_PER_BOOK)
        rows, errors = load(path)
        self.assertEqual(errors, [])
        s = summarize(rows)
        self.assertEqual(s["book_count"], 6)
        self.assertEqual(s["audio_total"], 300)
        self.assertEqual(s["missing_audio"], {})
        self.assertEqual(s["empty_required_count"], 0)

    def test_incomplete_ledger_reports_missing(self):
        path = os.path.join(self.tmp, "short.csv")
        write_ledger(path, 2, 3)
        rows, _ = load(path)
        s = summarize(rows)
        self.assertEqual(s["book_count"], 2)
        self.assertEqual(s["audio_total"], 6)
        self.assertEqual(s["missing_audio"], {"B01": 47, "B02": 47})

    def test_strict_mode_fails_when_incomplete(self):
        path = os.path.join(self.tmp, "short.csv")
        write_ledger(path, 1, 1)
        self.assertEqual(main(["--csv", path, "--strict"]), 1)

    def test_strict_mode_passes_when_complete(self):
        path = os.path.join(self.tmp, "ok.csv")
        write_ledger(path, EXPECTED_BOOKS, QUERIES_PER_BOOK)
        self.assertEqual(main(["--csv", path, "--strict"]), 0)

    def test_missing_file_is_structure_error(self):
        self.assertEqual(main(["--csv", os.path.join(self.tmp, "nope.csv")]), 2)


if __name__ == "__main__":
    unittest.main()
