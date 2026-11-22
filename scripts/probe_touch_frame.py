"""视频帧触控自检：逐帧暂停 → 传帧 → 识别画面上的物体。

验证的是竞赛要求的“点击视频 → 暂停 → 点到哪识别到哪”：
    1. 用合成演示视频（scripts/make_sample_video.py）抽 3 个时间点的帧；
    2. 每帧把画面截成 PNG 传到 /api/m4/touch-frame；
    3. 点击位置是这一帧里目标的真实中心（视频有平移，位置可按时间算出来）；
    4. 断言：命中、框对得上、标注图能打开、点偏了不命中、坏帧图返回 4xx。

用法：
    python scripts/probe_touch_frame.py
    python scripts/probe_touch_frame.py --json reports/touch_frame.json
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MEDIA_DIR = ROOT / "人工智能-冯硕腾" / "artifacts" / "m4" / "media"
VIDEO = MEDIA_DIR / "sample_story.mp4"
META = MEDIA_DIR / "sample_story.meta.json"
DEFAULT_BASE = "http://127.0.0.1:8010"


def http_json(url: str, payload: dict | None = None, timeout: float = 60):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}"), response.status
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read() or b"{}"), exc.code
        except json.JSONDecodeError:
            return {}, exc.code
    except OSError as exc:
        return {"detail": f"{type(exc).__name__}: {exc}"}, 0


def ensure_video() -> dict:
    if not VIDEO.exists() or not META.exists():
        print("[info] 演示视频不存在，先合成一段……")
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "make_sample_video.py")],
            check=True,
            cwd=str(ROOT),
        )
    return json.loads(META.read_text(encoding="utf-8"))


def frame_png_base64(capture, seconds: float) -> tuple[str, tuple[float, float]]:
    capture.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000)
    ok, frame = capture.read()
    if not ok:
        raise RuntimeError(f"读不到 {seconds}s 的帧")
    ok, encoded = cv2.imencode(".png", frame)
    if not ok:
        raise RuntimeError("帧编码失败")
    return base64.b64encode(encoded.tobytes()).decode("ascii"), (frame.shape[1], frame.shape[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="视频帧触控自检")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--times", default="0.5,2.0,4.5", help="抽帧时间点（秒）")
    parser.add_argument("--json", default="", help="结果 JSON 路径")
    args = parser.parse_args(argv)

    meta = ensure_video()
    times = [float(item) for item in args.times.split(",")]
    checks: list[dict] = []
    rows: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    health, status = http_json(f"{args.base}/health", timeout=10)
    if status != 200:
        print(f"[FAIL] 服务不可用（HTTP {status}），先运行 scripts/start_demo.ps1", file=sys.stderr)
        return 2

    video, vstatus = http_json(f"{args.base}/api/version", timeout=10)
    capture = cv2.VideoCapture(str(VIDEO))
    if not capture.isOpened():
        print(f"[FAIL] 演示视频打不开：{VIDEO}", file=sys.stderr)
        return 2

    pan = float(meta.get("pan_px_per_s", 0))
    base_x, base_y = meta["target_center_at_t0"]
    fps = float(meta.get("fps", 24))

    check("演示视频可播放", True, f"{meta.get('frames')} 帧 @{fps}fps，{meta.get('width')}x{meta.get('height')}")

    for seconds in times:
        payload_b64, (width, height) = frame_png_base64(capture, seconds)
        expected_x = base_x - pan * seconds
        expected_y = base_y
        body, code = http_json(
            f"{args.base}/api/m4/touch-frame",
            {
                "session_id": "probe-frame",
                "image_base64": payload_b64,
                "x": round(expected_x, 1),
                "y": round(expected_y, 1),
                "hit_radius": 44,
                "frame_ms": round(seconds * 1000, 1),
            },
        )
        selected = (body or {}).get("selected") or {}
        bbox = selected.get("bbox")
        row = {
            "seconds": seconds,
            "expected_xy": [round(expected_x, 1), round(expected_y, 1)],
            "http": code,
            "hit": (body or {}).get("hit"),
            "bbox": bbox,
            "overlay_url": (body or {}).get("overlay_url"),
            "elapsed_ms": (body or {}).get("elapsed_ms"),
            "frame_size": [width, height],
        }
        rows.append(row)
        print(
            f"  t={seconds:4.1f}s 点击({expected_x:.0f},{expected_y:.0f}) → "
            f"hit={row['hit']} bbox={bbox} {row['elapsed_ms']}ms"
        )
        check(f"{seconds:g}s 帧：接口返回 200", code == 200, f"HTTP {code}")
        inside = False
        if bbox:
            inside = bbox[0] - 44 <= expected_x <= bbox[2] + 44 and bbox[1] - 44 <= expected_y <= bbox[3] + 44
        check(f"{seconds:g}s 帧：点到目标命中", bool(row["hit"]) and inside, f"bbox={bbox}")
        overlay = row["overlay_url"]
        if overlay:
            url = overlay if overlay.startswith("http") else f"{args.base}{overlay}"
            try:
                with urllib.request.urlopen(url, timeout=15) as response:
                    content_type = response.headers.get("Content-Type", "")
                    size = len(response.read())
                check(
                    f"{seconds:g}s 帧：标注图可打开",
                    content_type.startswith("image/") and size > 1000,
                    f"{content_type} {size}B",
                )
            except Exception as exc:
                check(f"{seconds:g}s 帧：标注图可打开", False, f"{type(exc).__name__}: {exc}")
        else:
            check(f"{seconds:g}s 帧：标注图可打开", False, "响应里没有 overlay_url")

    # 跨帧一致性：相邻两帧点同一物体，第二次带上上一帧的框，应该沿用而不是跳走
    def iou(box_a, box_b) -> float:
        if not box_a or not box_b:
            return 0.0
        ax1, ay1, ax2, ay2 = (float(v) for v in box_a)
        bx1, by1, bx2, by2 = (float(v) for v in box_b)
        ix1, iy1 = max(ax1, bx1), max(ay1, by1)
        ix2, iy2 = min(ax2, bx2), min(ay2, by2)
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
        area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
        return inter / max(1e-6, area_a + area_b - inter)

    payload_b64, _ = frame_png_base64(capture, 2.0)
    first, _ = http_json(
        f"{args.base}/api/m4/touch-frame",
        {
            "session_id": "probe-frame",
            "image_base64": payload_b64,
            "x": round(base_x - pan * 2.0, 1),
            "y": base_y,
            "hit_radius": 44,
            "frame_ms": 2000,
        },
    )
    first_bbox = ((first or {}).get("selected") or {}).get("bbox")
    payload_b64, _ = frame_png_base64(capture, 2.5)
    second, _ = http_json(
        f"{args.base}/api/m4/touch-frame",
        {
            "session_id": "probe-frame",
            "image_base64": payload_b64,
            "x": round(base_x - pan * 2.5, 1),
            "y": base_y,
            "hit_radius": 44,
            "frame_ms": 2500,
            "prev_bbox": first_bbox,
        },
    )
    second_bbox = ((second or {}).get("selected") or {}).get("bbox")
    overlap = iou(first_bbox, second_bbox)
    check(
        "相邻帧沿用同一目标（跨帧一致）",
        bool((second or {}).get("hit")) and overlap >= 0.4,
        f"IoU={overlap:.2f} continuity={(second or {}).get('continuity')}",
    )

    # 点偏：目标外 200px 必须不命中（不能“随便点都算中”）
    seconds = times[0]
    payload_b64, _ = frame_png_base64(capture, seconds)
    far_x = base_x - pan * seconds + 200
    body, code = http_json(
        f"{args.base}/api/m4/touch-frame",
        {
            "session_id": "probe-frame",
            "image_base64": payload_b64,
            "x": far_x,
            "y": base_y,
            "hit_radius": 44,
            "frame_ms": seconds * 1000,
        },
    )
    check("点偏 200px 不命中", code == 200 and not (body or {}).get("hit"), f"hit={(body or {}).get('hit')}")

    # 坏帧图：必须 4xx，不能 500
    body, code = http_json(
        f"{args.base}/api/m4/touch-frame",
        {"session_id": "probe-frame", "image_base64": "!!!not-base64!!!", "x": 10, "y": 10},
    )
    check("坏帧图返回 4xx", code in (413, 422), f"HTTP {code}")

    capture.release()
    failed = [item for item in checks if not item["ok"]]
    print("\n" + "=" * 60)
    print(f"结论：{len(checks) - len(failed)}/{len(checks)} 项通过")
    for item in failed:
        print(f"  - {item['name']}：{item['detail']}")

    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                {
                    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "video": str(VIDEO.relative_to(ROOT)),
                    "rows": rows,
                    "checks": checks,
                    "passed": not failed,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"报告已写入：{target}")

    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())