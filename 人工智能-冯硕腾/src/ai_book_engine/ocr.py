from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np


class OCRUnavailable(RuntimeError):
    pass


def recognize_with_rapidocr(image_path: Path, min_score: float = 0.45) -> dict[str, Any]:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:  # pragma: no cover - environment-specific
        raise OCRUnavailable(
            "RapidOCR未安装。执行 python -m pip install -r requirements.txt"
        ) from exc

    engine = RapidOCR()
    image = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(image_path)
    result, elapsed = engine(image)
    lines: list[dict[str, Any]] = []
    for item in result or []:
        box, text, score = item
        score = float(score)
        if score < min_score:
            continue
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        lines.append(
            {
                "text": str(text),
                "score": round(score, 4),
                "box": [
                    round(min(xs), 2),
                    round(min(ys), 2),
                    round(max(xs), 2),
                    round(max(ys), 2),
                ],
            }
        )
    lines.sort(key=lambda row: (row["box"][1], row["box"][0]))
    if isinstance(elapsed, (list, tuple)):
        elapsed_seconds = sum(float(value) for value in elapsed)
    elif elapsed is None:
        elapsed_seconds = None
    else:
        elapsed_seconds = float(elapsed)
    return {
        "engine": "rapidocr_onnxruntime",
        "language": "zh-CN",
        "lines": lines,
        "text": "".join(line["text"] for line in lines),
        "elapsed_seconds": (
            round(elapsed_seconds, 4) if elapsed_seconds is not None else None
        ),
    }

