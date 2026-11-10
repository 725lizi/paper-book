from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _bbox_distance(x: float, y: float, bbox: list[int]) -> float:
    x1, y1, x2, y2 = bbox
    dx = max(x1 - x, 0, x - x2)
    dy = max(y1 - y, 0, y - y2)
    return math.hypot(dx, dy)


def _iou(a: list[int], b: list[int]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    inter_w = max(0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0, min(ay2, by2) - max(ay1, by1))
    intersection = inter_w * inter_h
    union = max(1, (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - intersection)
    return intersection / union


def click_grounding(
    image_path: Path,
    click_x: float,
    click_y: float,
    top_k: int = 3,
) -> dict[str, Any]:
    """CPU baseline for click-to-instance selection.

    Production replacement contract: detector boxes + segmentation masks feed
    the same scoring function. The local baseline derives candidate regions
    from strong outlines so it can run without a GPU or downloaded detector.
    """

    image_bgr = cv2.imdecode(
        np.fromfile(str(image_path), dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    if image_bgr is None:
        raise FileNotFoundError(image_path)
    height, width = image_bgr.shape[:2]
    click_x = min(max(float(click_x), 0.0), width - 1)
    click_y = min(max(float(click_y), 0.0), height - 1)

    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 45, 110)
    kernel = np.ones((5, 5), np.uint8)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=2)
    edges = cv2.dilate(edges, kernel, iterations=1)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    image_area = float(width * height)
    candidates: list[dict[str, Any]] = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < 120 or area > image_area * 0.35:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if w < 8 or h < 8:
            continue
        mask = np.zeros((height, width), dtype=np.uint8)
        cv2.drawContours(mask, [contour], -1, 255, thickness=-1)
        inside = bool(mask[int(round(click_y)), int(round(click_x))] > 0)
        distance = _bbox_distance(click_x, click_y, [x, y, x + w, y + h])
        distance_score = math.exp(-distance / 110.0)
        area_ratio = area / image_area
        size_score = min(1.0, math.sqrt(max(area_ratio, 1e-8)) / 0.16)
        compactness = 1.0 - min(1.0, abs(w - h) / max(w, h))
        score = (
            (0.62 if inside else 0.0)
            + 0.24 * distance_score
            + 0.08 * size_score
            + 0.06 * compactness
        )
        candidates.append(
            {
                "candidate_id": f"obj_{int(x)}_{int(y)}_{int(w)}_{int(h)}",
                "bbox": [int(x), int(y), int(x + w), int(y + h)],
                "mask_area": int(area),
                "contains_click": inside,
                "score": round(score, 4),
            }
        )

    if not candidates:
        radius = 54
        candidates.append(
            {
                "candidate_id": "fallback_local",
                "bbox": [
                    max(0, int(click_x - radius)),
                    max(0, int(click_y - radius)),
                    min(width, int(click_x + radius)),
                    min(height, int(click_y + radius)),
                ],
                "mask_area": radius * radius,
                "contains_click": True,
                "score": 0.3,
            }
        )

    candidates.sort(key=lambda row: row["score"], reverse=True)
    candidates = candidates[: max(1, top_k)]
    selected = candidates[0]
    ambiguous = (
        len(candidates) > 1
        and candidates[1]["score"] >= selected["score"] - 0.08
    )

    overlay = image_bgr.copy()
    for rank, candidate in enumerate(candidates):
        x1, y1, x2, y2 = candidate["bbox"]
        color = (40, 190, 40) if rank == 0 else (40, 140, 230)
        cv2.rectangle(overlay, (x1, y1), (x2, y2), color, 4)
        cv2.putText(
            overlay,
            f"{rank + 1}: {candidate['score']:.2f}",
            (x1, max(22, y1 - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            color,
            2,
            cv2.LINE_AA,
        )
    cv2.drawMarker(
        overlay,
        (int(click_x), int(click_y)),
        (20, 20, 230),
        cv2.MARKER_CROSS,
        24,
        3,
    )

    return {
        "page_image": str(image_path),
        "click": [round(click_x, 2), round(click_y, 2)],
        "selected": selected,
        "candidates": candidates,
        "ambiguous": ambiguous,
        "clarification_prompt": (
            "我找到了几个相似的对象，你指的是哪一个？"
            if ambiguous
            else None
        ),
        "backend": "opencv_outline_baseline",
        "production_upgrade": "YOLO/RT-DETR候选框 + SAM系列实例掩码",
        "overlay": overlay,
    }


def check_bbox_iou(result: dict[str, Any], expected_bbox: list[int]) -> float:
    return _iou(result["selected"]["bbox"], expected_bbox)

