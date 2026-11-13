"""mock 触控识别：演示"点击坐标 → 画面对象"的映射与命中判定。

真模型（冯硕腾）接进来后只要保持同样字段，前端与延迟埋点都不用改。
命中判定用"最小面积优先"：重叠时选更具体的那个对象（例如萝卜比森林小）。
"""

from __future__ import annotations

#: 固定演示画面（图像坐标系，假设原图 1240×930）
IMAGE_OBJECTS = [
    {"id": "rabbit", "label": "小兔子", "bbox": [160, 220, 520, 760], "score": 0.93},
    {"id": "radish", "label": "大萝卜", "bbox": [600, 520, 780, 780], "score": 0.90},
    {"id": "tree", "label": "大树", "bbox": [40, 80, 260, 520], "score": 0.87},
    {"id": "sun", "label": "太阳", "bbox": [900, 60, 1080, 240], "score": 0.85},
]

DEFAULT_IMAGE = {"w": 1240.0, "h": 930.0}


def _area(bbox) -> float:
    return max(0.0, float(bbox[2]) - float(bbox[0])) * max(0.0, float(bbox[3]) - float(bbox[1]))


def _inside(box, x: float, y: float, margin: float = 0.0) -> bool:
    x0, y0, x1, y1 = box
    return (x0 - margin) <= x <= (x1 + margin) and (y0 - margin) <= y <= (y1 + margin)


def hit_test(x: float, y: float, objects: list[dict] | None = None, margin_px: float = 12.0) -> dict | None:
    objs = objects if objects is not None else IMAGE_OBJECTS
    candidates = [o for o in objs if _inside(o["bbox"], x, y, margin_px)]
    if not candidates:
        return None
    best = min(candidates, key=lambda o: _area(o["bbox"]))
    return {
        "id": best["id"],
        "label": best["label"],
        "bbox": best["bbox"],
        "distance_to_center_px": round(
            ((x - (best["bbox"][0] + best["bbox"][2]) / 2) ** 2 + (y - (best["bbox"][1] + best["bbox"][3]) / 2) ** 2) ** 0.5,
            1,
        ),
    }


def detect(payload: dict) -> dict:
    viewport = payload.get("viewport") or {}
    image = payload.get("image_size") or DEFAULT_IMAGE
    vw = float(viewport.get("w") or image["w"])
    vh = float(viewport.get("h") or image["h"])
    x = float(payload.get("x", 0.0))
    y = float(payload.get("y", 0.0))
    # 线性映射：CSS 像素 → 图像像素（等比缩放时成立；留边/裁切模式需要再加 offset）
    ix = x * float(image["w"]) / vw
    iy = y * float(image["h"]) / vh
    margin = float(payload.get("margin_px", 12.0))

    hit = hit_test(ix, iy, margin_px=margin)
    candidates = [o for o in IMAGE_OBJECTS if _inside(o["bbox"], ix, iy, margin)]
    return {
        "success": True,
        "objects": IMAGE_OBJECTS,
        "candidates": [{"id": o["id"], "label": o["label"], "score": o.get("score")} for o in candidates],
        "hit": {"id": hit["id"], "label": hit["label"], "distance_to_center_px": hit["distance_to_center_px"]} if hit else None,
        "mapping": {
            "point": [round(ix, 2), round(iy, 2)],
            "scale": [round(float(image["w"]) / vw, 4), round(float(image["h"]) / vh, 4)],
            "margin_px": margin,
            "dpr": viewport.get("dpr"),
        },
        "took_ms": 6.4,
    }
