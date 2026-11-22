"""把人工标注画到样图上，肉眼快速核对框是否对准（现场/评审前看一眼）。

输出：reports/annotations_page_N.png
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
ANNOT = ROOT / "config" / "touch_annotations"
SAMPLES = ROOT / "人工智能-冯硕腾" / "artifacts" / "samples"
OUT = ROOT / "reports"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    files = sorted(ANNOT.glob("page_*.json"))
    if not files:
        print("没有标注文件", file=sys.stderr)
        return 2
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        image_name = data.get("image") or f"page_{int(data['page_no']):02d}.png"
        image_path = SAMPLES / image_name
        image = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            print(f"跳过（样图不存在）：{image_path}")
            continue
        canvas = image.copy()
        for target in data.get("targets") or []:
            x1, y1, x2, y2 = (int(v) for v in target["bbox"])
            color = (40, 190, 40)
            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 3)
            cv2.putText(
                canvas,
                str(target.get("name")),
                (x1, max(20, y1 - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                color,
                2,
                cv2.LINE_AA,
            )
        out = OUT / f"annotations_page_{int(data['page_no'])}.png"
        ok, encoded = cv2.imencode(".png", canvas)
        if ok:
            out.write_bytes(encoded.tobytes())
            print(f"已输出：{out.relative_to(ROOT)}（{len(data.get('targets') or [])} 个框）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())