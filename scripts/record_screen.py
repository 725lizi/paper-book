"""屏幕录制兜底：录制全屏并保存为 MP4（纯画面，无声音）。

用法：
  python record_screen.py                # 默认录 150 秒
  python record_screen.py 120 out.mp4    # 录 120 秒，存到指定文件
运行后立刻开始按演示手册操作，倒计时结束自动保存。现场播放时可真人在旁讲解。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import ImageGrab


def record(seconds: int, out: Path, fps: int = 12) -> None:
    w, h = ImageGrab.grab().size
    w2, h2 = w - w % 2, h - h % 2  # 偶数尺寸，编码器才接受
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(out), fourcc, float(fps), (w2, h2))

    frame_interval = 1.0 / fps
    end = time.time() + seconds
    n = 0
    print(f"开始录制 {seconds} 秒，{w2}x{h2}，{fps}fps，输出 {out}")
    while time.time() < end:
        t0 = time.time()
        frame = cv2.cvtColor(np.array(ImageGrab.grab()), cv2.COLOR_RGB2BGR)
        frame = cv2.resize(frame, (w2, h2))
        writer.write(frame)
        n += 1
        left = int(end - time.time())
        if n % fps == 0:
            print(f"剩余 {left} 秒……", flush=True)
        dt = time.time() - t0
        if dt < frame_interval:
            time.sleep(frame_interval - dt)
    writer.release()
    print(f"录制完成：{out}，共 {n} 帧，大小 {out.stat().st_size} 字节")


def main() -> None:
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    if len(sys.argv) > 2:
        out = Path(sys.argv[2])
    else:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out = Path(r"C:\Users\qq959\Projects\paper-book\artifacts") / f"demo_record_{stamp}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    record(seconds, out)


if __name__ == "__main__":
    main()
