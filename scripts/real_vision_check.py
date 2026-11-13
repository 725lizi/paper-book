"""真实绘本视觉链路验证：用真实 PDF 走 build_m1_from_source，
让豆包视觉模型逐页真实看图（不是 manifest 真值、不是占位桩）。

会真实调用模型、消耗少量 token（走免费额度）。
运行：python scripts/real_vision_check.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M1_SRC = ROOT / "人工智能-冯硕腾" / "src"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(M1_SRC))

from ai_book_engine.m1.pipeline import build_m1_from_source  # noqa: E402

PDF = ROOT / "人工智能-冯硕腾" / "artifacts" / "m1" / "sample_book.pdf"
OUT_DIR = ROOT / "artifacts" / "real_vision_check"


def main() -> int:
    if not PDF.exists():
        print(f"找不到 PDF：{PDF}")
        return 1

    print(f"输入 PDF：{PDF.name}")
    print("开始真实视觉理解（逐页调用豆包，首次较慢）...\n")
    t0 = time.perf_counter()
    result = build_m1_from_source(PDF, OUT_DIR, dpi=200)
    elapsed = time.perf_counter() - t0

    print("=" * 60)
    print(f"视觉模型来源：{result['provenance']['vlm']}")
    print(f"叙事归一：{result['provenance']['reasoning']['status']}")
    print(f"总耗时：{elapsed:.1f} 秒\n")

    for page in result["pages"]:
        print(f"--- 第 {page['page_no']} 页（来源类型 {page['source_kind']}）---")
        print(f"  画面概述：{page['visual_content']['summary']}")
        print(f"  场景：{page['scene'].get('name', '')}")
        chars = [c["name"] for c in page["characters"]]
        print(f"  角色：{chars}")
        print(f"  物品：{page['visual_content']['objects']}")
        print(f"  文字质量标记：{page['text']['quality_flags']}")

    print("\n" + "=" * 60)
    print(f"页数：{len(result['pages'])}")
    print(f"角色总数：{len(result['story']['characters'])}  角色：{[c['canonical_name'] for c in result['story']['characters']]}")
    print(f"事件总数：{len(result['story']['events'])}")
    errors = result["quality"]["validation_errors"]
    print(f"结构校验错误：{errors if errors else '无'}")
    print(f"质量状态：{result['quality']['status']}")

    saved = OUT_DIR
    book_id = result["book"]["book_id"]
    print(f"\n结果已保存：{saved / book_id / 'm1_book_state.json'}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
