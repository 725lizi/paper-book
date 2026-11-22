"""标注驱动的触控精度自检：逐页逐目标点中心，验证“点哪认哪”。

为什么用它：
    没有标注时，触控只能靠轮廓模型，对“这个小蘑菇”这种小目标很不稳。
    现在 `config/touch_annotations/page_N.json` 给了人工标注（名字+框+说明），
    本脚本把每个标注目标都点一遍，验证命中、命名、说明、以及“点偏不误判”。

检查项（每页）：
    1. 点每个标注目标中心 → 命中 + 名字正确 + 有说明；
    2. 点目标外 300px → 不命中（不能随便点都算中）；
    3. 点画面空白角落 → 不命中；
    4. 两个目标靠近时 → 返回多个候选并提示二次确认（不硬猜）。

用法：
    python scripts/probe_touch_annotations.py
    python scripts/probe_touch_annotations.py --base http://127.0.0.1:8010 --json reports/touch_annotations.json
退出码：0 全部通过；1 有失败；2 环境问题。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANNOT_DIR = ROOT / "config" / "touch_annotations"
DEFAULT_BASE = "http://127.0.0.1:8010"


def http_json(url: str, payload: dict | None = None, timeout: float = 30):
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


def load_annotations() -> list[dict]:
    pages = []
    for path in sorted(ANNOT_DIR.glob("page_*.json")):
        try:
            pages.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return pages


def bbox_center(bbox: list[float]) -> tuple[float, float]:
    return (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="标注驱动的触控精度自检")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--json", default="", help="结果 JSON 路径")
    args = parser.parse_args(argv)

    pages = load_annotations()
    if not pages:
        print(f"[FAIL] 没有标注文件：{ANNOT_DIR}", file=sys.stderr)
        return 2

    health, status = http_json(f"{args.base}/health", timeout=10)
    if status != 200:
        print(f"[FAIL] 服务不可用（HTTP {status}），先运行 scripts/start_demo.ps1", file=sys.stderr)
        return 2

    checks: list[dict] = []
    rows: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    for page in pages:
        page_no = int(page.get("page_no") or 0)
        size = page.get("size") or [960, 720]
        targets = page.get("targets") or []
        print(f"\n=== 第 {page_no} 页（{len(targets)} 个标注目标）===")
        for target in targets:
            name = target.get("name")
            bbox = [float(v) for v in target["bbox"]]
            x, y = bbox_center(bbox)
            started = time.perf_counter()
            body, code = http_json(
                f"{args.base}/api/m4/touch",
                {"session_id": "probe-annot", "page_no": page_no, "x": x, "y": y, "hit_radius": 44},
            )
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            row = {
                "page": page_no,
                "target": name,
                "click": [round(x, 1), round(y, 1)],
                "http": code,
                "hit": body.get("hit"),
                "name": body.get("target_name"),
                "reason": body.get("selection_reason"),
                "description": body.get("target_description"),
                "elapsed_ms": elapsed,
            }
            rows.append(row)
            print(
                f"  点「{name}」({x:.0f},{y:.0f}) → hit={row['hit']} "
                f"选中={row['name']} 依据={row['reason']} {elapsed}ms"
            )
            check(f"{page_no} 页「{name}」中心命中", code == 200 and bool(row["hit"]), f"HTTP {code}")
            check(f"{page_no} 页「{name}」名字正确", row["name"] == name, f"实际 {row['name']}")
            check(
                f"{page_no} 页「{name}」返回说明",
                bool(row["description"]),
                str(row["description"])[:30],
            )

            # 点该目标框外 ≥200px 必须“不再选中它”（可能落到别的目标或空白，但不能还判成它）
            far_x = bbox[2] + 250 if bbox[2] + 250 < size[0] - 10 else bbox[0] - 250
            far_x = max(10.0, min(size[0] - 10.0, far_x))
            far_y = y
            far, far_code = http_json(
                f"{args.base}/api/m4/touch",
                {"session_id": "probe-annot", "page_no": page_no, "x": far_x, "y": far_y, "hit_radius": 44},
            )
            still_same = bool(far.get("hit")) and far.get("target_name") == name
            check(
                f"{page_no} 页「{name}」偏出框 250px 不再选中它",
                far_code == 200 and not still_same,
                f"hit={far.get('hit')} 选中={far.get('target_name')}",
            )

        # 空白角落不命中
        blank, blank_code = http_json(
            f"{args.base}/api/m4/touch",
            {"session_id": "probe-annot", "page_no": page_no, "x": 30, "y": size[1] - 20, "hit_radius": 44},
        )
        check(
            f"{page_no} 页空白处不命中",
            blank_code == 200 and not blank.get("hit"),
            f"hit={blank.get('hit')}",
        )
        check(
            f"{page_no} 页空白处仍返回本页信息",
            bool((blank.get("page_context") or {}).get("scene")),
            str((blank.get("page_context") or {}).get("scene")),
        )

    # 靠近的两个目标：给候选而不是硬猜（第 3 页 松果/小松鼠）
    near, near_code = http_json(
        f"{args.base}/api/m4/touch",
        {"session_id": "probe-annot", "page_no": 3, "x": 570, "y": 445, "hit_radius": 44},
    )
    others = near.get("annotation_candidates") or []
    check(
        "两目标靠近时给出候选/二次确认",
        near_code == 200 and bool(others),
        f"候选={[item.get('name') for item in others]}",
    )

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
                    "base": args.base,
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