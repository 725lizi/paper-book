"""生成一段“演示用”绘本视频：把公开样图做成 6 秒缓慢平移的视频。

用途：
    M3 的真实生成视频还没交到仓库，但“点击视频 → 暂停 → 识别画面上的物体”
    这条链路必须先能自测。这里用样图合成一段可控视频，并输出 meta.json，
    让自检脚本知道每一帧里目标的位置（平移量可算），从而能验证“逐帧识别”。

输出：
    人工智能-冯硕腾/artifacts/m4/media/sample_story.mp4
    人工智能-冯硕腾/artifacts/m4/media/sample_story.meta.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "人工智能-冯硕腾" / "artifacts" / "samples" / "page_01.png"
OUT_DIR = ROOT / "人工智能-冯硕腾" / "artifacts" / "m4" / "media"

FPS = 24
DURATION_S = 6.0
PAN_PX_PER_S = 8.0
#: 样图里“小蘑菇”的标注框中心（manifest.click_case 的同源真值）
TARGET_CENTER = (858.0, 574.0)


def main() -> int:
    from pathlib import Path as _P

    if not PAGE.exists():
        print(f"[FAIL] 样图不存在：{PAGE}", file=sys.stderr)
        return 2

    image = cv2.imdecode(np.fromfile(str(PAGE), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        print(f"[FAIL] 样图无法解码：{PAGE}", file=sys.stderr)
        return 2
    height, width = image.shape[:2]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUT_DIR / "sample_story.mp4"

    writer = cv2.VideoWriter(
        str(target), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (width, height)
    )
    frames = int(FPS * DURATION_S)
    for index in range(frames):
        seconds = index / FPS
        dx = -PAN_PX_PER_S * seconds
        matrix = np.float32([[1, 0, dx], [0, 1, 0]])
        frame = cv2.warpAffine(
            image, matrix, (width, height), borderMode=cv2.BORDER_REFLECT
        )
        writer.write(frame)
    writer.release()

    meta = {
        "file": target.name,
        "fps": FPS,
        "frames": frames,
        "duration_s": DURATION_S,
        "width": width,
        "height": height,
        "pan_px_per_s": PAN_PX_PER_S,
        "target": "小蘑菇",
        "target_center_at_t0": list(TARGET_CENTER),
        "note": "合成演示视频：样图按每秒 PAN_PX_PER_S 像素向左平移；目标中心 x = 858 - 8*t",
    }
    (OUT_DIR / "sample_story.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    size_kb = round(target.stat().st_size / 1024, 1)
    print(f"已生成：{target.relative_to(ROOT)}（{frames} 帧，{width}x{height}，{size_kb}KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())