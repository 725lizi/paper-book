"""契约校验：先离线验样例，再可选地对运行中的服务做真实请求校验。"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

from .. import envfmt
from .schemas import SAMPLES, SCHEMAS, validate_named


def check_samples() -> list[dict]:
    rows = []
    for name in SCHEMAS:
        sample = SAMPLES.get(name)
        if sample is None:
            rows.append({"name": name, "ok": False, "detail": "缺少样例"})
            continue
        errs = validate_named(name, sample)
        rows.append({"name": name, "ok": not errs, "detail": "; ".join(errs) or "合法"})
    return rows


def _post_json(url: str, payload: dict, timeout_s: float = 5.0) -> tuple[int, dict, bytes]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type", "")
            parsed = json.loads(raw.decode("utf-8")) if "json" in ct else {}
            return resp.status, parsed, raw
    except urllib.error.HTTPError as exc:
        return exc.code, {}, b""


def _get_json(url: str, timeout_s: float = 5.0) -> tuple[int, dict, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            raw = resp.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
            return resp.status, parsed, raw
    except urllib.error.HTTPError as exc:
        return exc.code, {}, b""


def check_live(base_url: str) -> list[dict]:
    base = base_url.rstrip("/")
    rows: list[dict] = []

    status, body, _ = _get_json(base + "/health")
    errs = validate_named("health.response", body) if status == 200 else [f"HTTP {status}"]
    rows.append({"name": "GET /health", "ok": status == 200 and not errs, "detail": "; ".join(errs) or f"HTTP {status}"})

    status, body, _ = _post_json(base + "/api/asr", SAMPLES["asr.request"])
    errs = validate_named("asr.response", body) if status == 200 else [f"HTTP {status}"]
    rows.append({"name": "POST /api/asr", "ok": status == 200 and not errs, "detail": "; ".join(errs) or f"HTTP {status}"})

    status, _, raw = _post_json(base + "/api/tts", SAMPLES["tts.request"])
    ok_wav = status == 200 and raw[:4] == b"RIFF" and len(raw) > 1000
    rows.append(
        {
            "name": "POST /api/tts",
            "ok": ok_wav,
            "detail": f"HTTP {status}, {len(raw)} bytes, RIFF={raw[:4] == b'RIFF'}",
        }
    )

    status, body, _ = _post_json(base + "/api/touch-detect", SAMPLES["touch.request"])
    errs = validate_named("touch.response", body) if status == 200 else [f"HTTP {status}"]
    rows.append({"name": "POST /api/touch-detect", "ok": status == 200 and not errs, "detail": "; ".join(errs) or f"HTTP {status}"})

    status, body, _ = _post_json(base + "/api/spans", {"spans": []})
    rows.append({"name": "POST /api/spans", "ok": status == 200 and body.get("accepted") == 0, "detail": json.dumps(body, ensure_ascii=False)[:120]})
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="接口契约校验")
    ap.add_argument("--server", default=None, help="对运行中的 mock 服务做在线校验，例如 http://127.0.0.1:8765")
    args = ap.parse_args(argv)

    rows = check_samples()
    if args.server:
        rows += check_live(args.server)

    width = max(len(r["name"]) for r in rows)
    for r in rows:
        print(f"[{'PASS' if r['ok'] else 'FAIL'}] {r['name'].ljust(width)}  {r['detail']}")
    failed = [r for r in rows if not r["ok"]]
    print(f"\n契约校验：{len(rows) - len(failed)}/{len(rows)} 通过" + ("" if not args.server else f"（含在线 {args.server}）"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
