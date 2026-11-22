"""触控链路自检：起服务后一条命令验证“点击坐标 → 命中判定 → 标注图”整条链路。

它解决什么问题：
    触控是现场演示的第二个核心动作，但“点得准不准”很难靠肉眼稳定复现——
    手指偏 10px 到底算不算点中？换个分辨率还准不准？这个脚本用样书的
    真实目标框做参照，沿水平方向按 0 / 30 / 60 / 200 像素偏移连续点几次，
    逐项断言命中判定和容差换算，并检查服务端标注图能不能打开。

判定规则（与后端 backend/routers/m4_demo.py 的 _hit_info 一致）：
    点击落进目标框，或点击位置离框的最近距离 ≤ hit_radius，就算命中；
    否则返回 hit=false 并给出提示语，绝不 500。

用法：
    python scripts/probe_touch_chain.py
    python scripts/probe_touch_chain.py --offsets 0,20,44,45,200
    python scripts/probe_touch_chain.py --json reports/touch_chain.json

退出码：0 = 全部通过；1 = 有断言失败；2 = 环境/参数问题。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASE = "http://127.0.0.1:8010"
DEFAULT_OFFSETS = "0,30,60,200"
DEFAULT_RADIUS = 44.0


def http_json(url: str, payload: dict[str, Any] | None = None, timeout: float = 30) -> tuple[Any, int, str]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            status = response.status
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode("utf-8", "replace") or "{}"), exc.code, ""
    try:
        return json.loads(body), status, content_type
    except json.JSONDecodeError:
        return {"_raw": body[:200].decode("utf-8", "replace")}, status, content_type


def distance_to_box(x: float, y: float, bbox: list[float]) -> float:
    x1, y1, x2, y2 = (float(value) for value in bbox)
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    dx = max(left - x, 0.0, x - right)
    dy = max(top - y, 0.0, y - bottom)
    return round((dx * dx + dy * dy) ** 0.5, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="触控链路自检")
    parser.add_argument("--base", default=DEFAULT_BASE, help="服务地址")
    parser.add_argument("--page-no", type=int, default=0, help="页码；默认取样图演示里的那一页")
    parser.add_argument("--offsets", default=DEFAULT_OFFSETS, help="水平偏移像素，逗号分隔")
    parser.add_argument("--radius", type=float, default=DEFAULT_RADIUS, help="命中容差（原图像素）")
    parser.add_argument("--json", default="", help="把结果写成 JSON 报告")
    args = parser.parse_args(argv)

    offsets = [float(item) for item in str(args.offsets).replace("，", ",").split(",") if item.strip()]
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    # 1) 服务
    try:
        health, status, _ = http_json(f"{args.base}/health", timeout=10)
        check("服务健康 /health", status == 200 and isinstance(health, dict), f"HTTP {status}")
    except Exception as exc:
        print(f"[FAIL] 连不上 {args.base}：{type(exc).__name__}: {exc}", file=sys.stderr)
        print("       先运行 scripts/start_demo.ps1，再重跑本脚本。", file=sys.stderr)
        return 2

    # 2) 样图演示数据（拿到真实目标框，才能算“应该命中/不应该命中”）
    demo, status, _ = http_json(f"{args.base}/api/m1/demo", timeout=30)
    if status != 200 or not isinstance(demo, dict):
        print(f"[FAIL] /api/m1/demo 不可用（HTTP {status}）：{str(demo)[:200]}", file=sys.stderr)
        return 2

    touch_meta = demo.get("touch") or {}
    bbox = touch_meta.get("bbox")
    page_no = args.page_no or int(touch_meta.get("page_no") or 1)
    if not bbox or len(bbox) != 4:
        print(f"[FAIL] 样图演示里没有目标框：{touch_meta}", file=sys.stderr)
        return 2

    left, top = float(bbox[0]), float(bbox[1])
    right, bottom = float(bbox[2]), float(bbox[3])
    centre_x = (left + right) / 2
    centre_y = (top + bottom) / 2
    print(
        f"目标「{touch_meta.get('target')}」第 {page_no} 页，"
        f"框 {bbox}，中心 ({centre_x:.0f}, {centre_y:.0f})，容差 {args.radius}px"
    )

    def tap(x: float, y: float, radius: float) -> dict[str, Any]:
        payload = {
            "session_id": "probe_touch",
            "page_no": page_no,
            "x": round(x, 1),
            "y": round(y, 1),
            "hit_radius": radius,
        }
        body, status_code, _ = http_json(f"{args.base}/api/m4/touch", payload)
        if status_code != 200:
            raise RuntimeError(f"HTTP {status_code}: {str(body)[:200]}")
        return body

    # 3) 沿水平方向连续偏移点击：命中判定必须与几何距离一致
    rows: list[dict[str, Any]] = []
    print("")
    print(f"{'偏移':>6} {'离框距离':>10} {'应命中':>7} {'实命中':>7} {'耗时':>8}  结果")
    for offset in offsets:
        x = centre_x + offset
        y = centre_y
        expected_distance = distance_to_box(x, y, [left, top, right, bottom])
        expected_hit = expected_distance <= args.radius
        started = time.perf_counter()
        try:
            result = tap(x, y, args.radius)
        except Exception as exc:
            check(f"偏移 {offset:g}px 请求成功", False, f"{type(exc).__name__}: {exc}")
            continue
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        actual_hit = bool(result.get("hit"))
        row = {
            "offset": offset,
            "x": round(x, 1),
            "y": round(y, 1),
            "expected_distance": expected_distance,
            "expected_hit": expected_hit,
            "actual_hit": actual_hit,
            "distance_px": result.get("distance_px"),
            "hit_radius": result.get("hit_radius"),
            "target_name": result.get("target_name"),
            "hint": result.get("hint"),
            "elapsed_ms": elapsed,
            "overlay_url": result.get("overlay_url"),
            "candidates": len(result.get("candidates") or []),
        }
        rows.append(row)
        print(
            f"{offset:>6.0f} {expected_distance:>10.1f} {str(expected_hit):>7} "
            f"{str(actual_hit):>7} {elapsed:>7.1f}ms  {result.get('target_name') or '-'}"
        )
        check(
            f"偏移 {offset:g}px 命中判定与几何距离一致",
            actual_hit == expected_hit,
            f"应 {expected_hit}，实 {actual_hit}（距离 {result.get('distance_px')}，容差 {result.get('hit_radius')}）",
        )
        check(
            f"偏移 {offset:g}px 返回候选列表",
            isinstance(result.get("candidates"), list),
            f"{len(result.get('candidates') or [])} 个候选",
        )
        # 形状契约：selected 要么是对象、要么明确为 null，前端据此判空，不会崩
        check(
            f"偏移 {offset:g}px selected 形状合法",
            result.get("selected") is None or isinstance(result.get("selected"), dict),
            type(result.get("selected")).__name__,
        )
        if offset == 0:
            check(
                "点目标中心：命中且落在框内",
                actual_hit and bool((result.get("selected") or {}).get("contains_click")),
                f"contains_click={(result.get('selected') or {}).get('contains_click')}",
            )
            check("点目标中心：报出目标名", bool(result.get("target_name")), str(result.get("target_name")))

    # 3.5) 完整性：没点中时也必须能看到“这一页有什么”，不能只显示一句“无元素”
    try:
        blank_x = max(1.0, left - 150)
        blank_y = max(1.0, top - 150)
        blank = tap(blank_x, blank_y, args.radius)
        context = blank.get("page_context") or {}
        known = blank.get("known_targets") or []
        has_context = any(
            context.get(key) for key in ("scene", "summary", "action", "characters", "objects")
        )
        check(
            "点空白处仍返回本页信息（场景/人物/物件至少一项）",
            has_context,
            f"scene={context.get('scene')!r} objects={context.get('objects')}",
        )
        check(
            "返回本页可点目标清单",
            isinstance(known, list) and len(known) > 0,
            f"{len(known)} 个：{[item.get('name') for item in known]}",
        )
        check("点空白处给出提示语", bool(blank.get("hint")), str(blank.get("hint")))

        # 直接点“已知目标”的框中心：必须命中并报出名字（小目标也能点到）
        if known and known[0].get("bbox"):
            bx1, by1, bx2, by2 = (float(v) for v in known[0]["bbox"])
            direct = tap((bx1 + bx2) / 2, (by1 + by2) / 2, args.radius)
            check(
                f"点已知目标「{known[0].get('name')}」中心命中并报名字",
                bool(direct.get("hit")) and bool(direct.get("target_name")),
                f"hit={direct.get('hit')} name={direct.get('target_name')}",
            )
    except Exception as exc:
        check("点空白处仍返回本页信息（场景/人物/物件至少一项）", False, f"{type(exc).__name__}: {exc}")

    # 4) 容差为 0 时，框外一点点必须判定不中（验证容差真的在用）
    outside_x = right + 30
    try:
        strict = tap(outside_x, centre_y, 0)
        strict_distance = distance_to_box(outside_x, centre_y, [left, top, right, bottom])
        check(
            "容差 0：框外 30px 不命中",
            bool(strict.get("hit")) is False and strict_distance > 0,
            f"距离 {strict.get('distance_px')}，hit={strict.get('hit')}",
        )
        check("容差 0：给出提示语", bool(strict.get("hint")), str(strict.get("hint")))
    except Exception as exc:
        check("容差 0：框外 30px 不命中", False, f"{type(exc).__name__}: {exc}")

    # 4.5) 换页也要有信息：第 2 页没有标注目标，但场景/人物/物件必须还在
    try:
        body, status_code, _ = http_json(
            f"{args.base}/api/m4/touch",
            {"session_id": "probe_touch", "page_no": 2, "x": 400, "y": 400, "hit_radius": args.radius},
        )
        context = (body or {}).get("page_context") or {}
        check(
            "第 2 页返回本页信息",
            status_code == 200 and bool(context.get("scene") or context.get("summary")),
            f"HTTP {status_code} scene={context.get('scene')!r}",
        )
        check(
            "第 2 页有可展示的人物或物件",
            bool(context.get("characters") or context.get("objects")),
            f"characters={context.get('characters')} objects={context.get('objects')}",
        )
    except Exception as exc:
        check("第 2 页返回本页信息", False, f"{type(exc).__name__}: {exc}")

    # 5) 标注图能不能直接打开（现场要指着画面讲）
    overlay_url = next((row["overlay_url"] for row in rows if row.get("overlay_url")), None)
    if overlay_url:
        url = overlay_url if overlay_url.startswith("http") else f"{args.base}{overlay_url}"
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                content_type = response.headers.get("Content-Type", "")
                size = len(response.read())
            check(
                "服务端标注图可访问",
                content_type.startswith("image/") and size > 1000,
                f"{content_type}，{size} 字节",
            )
        except Exception as exc:
            check("服务端标注图可访问", False, f"{type(exc).__name__}: {exc}")
    else:
        check("服务端标注图可访问", False, "响应里没有 overlay_url")

    # 6) 不存在的页码必须给明确的 4xx/503，而不是 500 白屏
    try:
        body, status_code, _ = http_json(
            f"{args.base}/api/m4/touch",
            {"session_id": "probe_touch", "page_no": 9999, "x": 10, "y": 10, "hit_radius": 44},
        )
        check(
            "越界页码不 500",
            status_code in (404, 422, 503),
            f"HTTP {status_code}：{str(body.get('detail'))[:60]}",
        )
    except Exception as exc:
        check("越界页码不 500", False, f"{type(exc).__name__}: {exc}")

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
                    "page_no": page_no,
                    "target": touch_meta.get("target"),
                    "bbox": bbox,
                    "radius": args.radius,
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