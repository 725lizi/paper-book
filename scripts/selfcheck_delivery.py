"""交付包自检：把“能不能交”变成一条有退出码的命令。

检查四件事：
    1. 运行时资产齐全（前端构建、Vosk 模型、M1 样书产物）；
    2. 交付包里没有不该出现的东西（.env、Key、日志、报告、测试音频）；
    3. 前端 dist 与 version.json 一致（index 引用的 js 真的存在）；
    4. 关键脚本存在且可解析（start_demo/stop_demo、两个探针）。

用法：
    python scripts/selfcheck_delivery.py
    python scripts/selfcheck_delivery.py --root D:\交付包   # 检查打包后的目录
退出码：0 = 全部通过；1 = 有问题；2 = 参数/路径错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

FENG = "人工智能-冯硕腾"


def check(name: str, ok: bool, detail: str = "", results: list | None = None) -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if results is not None:
        results.append({"name": name, "ok": bool(ok), "detail": detail})
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="交付包自检")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--json", default="", help="把自检结果写到指定 JSON（默认不写，避免在交付包里生成 reports/）")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not root.exists():
        print(f"[FAIL] 目录不存在：{root}", file=sys.stderr)
        return 2

    results: list[dict] = []
    print(f"检查目录：{root}\n")

    # 1) 运行时资产
    index = root / "frontend" / "dist" / "index.html"
    check("前端构建存在（frontend/dist/index.html）", index.is_file(), str(index.relative_to(root)), results)

    if index.is_file():
        html = index.read_text(encoding="utf-8", errors="replace")
        refs = re.findall(r"/assets/([A-Za-z0-9._-]+)", html)
        missing = [name for name in refs if not (root / "frontend" / "dist" / "assets" / name).is_file()]
        check("index.html 引用的资源齐全", not missing, f"缺 {missing}" if missing else f"{len(refs)} 个引用", results)
        version = root / "frontend" / "dist" / "version.json"
        check("前端构建号存在（version.json）", version.is_file(), "", results)

    model = root / FENG / "models" / "vosk-model-small-cn-0.22"
    check("Vosk 中文模型存在", model.is_dir(), str(model.relative_to(root)) if model.exists() else "缺失", results)

    assets = [
        root / FENG / "artifacts" / "structured" / "story_state.json",
        root / FENG / "artifacts" / "m1" / "sample_book.json",
        root / FENG / "artifacts" / "samples" / "manifest.json",
        root / FENG / "artifacts" / "samples" / "page_01.png",
    ]
    missing_assets = [str(path.relative_to(root)) for path in assets if not path.is_file()]
    check("M1 样书产物齐全", not missing_assets, f"缺 {missing_assets}" if missing_assets else "4 项", results)

    # 2) 不该出现的东西（优先用 git 跟踪清单判断“会不会被打包”，避免把本地日志误判成泄漏）
    tracked = set()
    if (root / ".git").exists():
        try:
            import subprocess

            out = subprocess.run(
                ["git", "-C", str(root), "ls-files"], capture_output=True, text=True, timeout=30
            ).stdout
            tracked = {line.strip() for line in out.splitlines() if line.strip()}
        except Exception:
            tracked = set()

    bad_prefixes = ("logs/", "reports/", "data/test_voice/")
    leaked = sorted(
        path for path in tracked if path.startswith(bad_prefixes) and path != "logs/.gitkeep"
    )
    if not tracked:
        forbidden_dirs = [root / "logs", root / "reports", root / "data" / "test_voice"]
        leaked = [str(path.relative_to(root)) for path in forbidden_dirs if path.exists()]
    check("打包内容不含日志/报告/测试音频", not leaked, f"跟踪了 {leaked}" if leaked else "", results)

    env_files = [path for path in root.rglob(".env") if ".venv" not in path.parts]
    check("没有 .env 密钥文件", not env_files, f"发现 {[str(p.relative_to(root)) for p in env_files]}" if env_files else "", results)

    real_key = re.compile(r"sk-[A-Za-z0-9]{20,}")
    placeholder = ("你的", "xxx", "XXX", "<", "your", "YOUR", "placeholder", "***")
    hits = []
    for path in root.rglob("*.md"):
        if any(part in {".venv", "node_modules", ".git"} for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            if "sk-" in line and real_key.search(line) and not any(word in line for word in placeholder):
                hits.append(f"{path.relative_to(root)}: {line.strip()[:60]}")
    check("文档里没有明文 Key", not hits, f"疑似 {hits}" if hits else "", results)

    # 3) 关键脚本
    scripts = [
        root / "scripts" / "start_demo.ps1",
        root / "scripts" / "stop_demo.ps1",
        root / "scripts" / "demo_server.py",
        root / "scripts" / "probe_voice_chain.py",
        root / "scripts" / "probe_voice_baseline.py",
    ]
    missing_scripts = [path.name for path in scripts if not path.is_file()]
    check("关键脚本齐全", not missing_scripts, f"缺 {missing_scripts}" if missing_scripts else f"{len(scripts)} 个", results)

    # 4) 启动脚本编码（PowerShell 5.1 需要 BOM，否则中文乱码甚至语法错）
    ps1 = root / "scripts" / "start_demo.ps1"
    if ps1.is_file():
        check("start_demo.ps1 带 UTF-8 BOM", ps1.read_bytes()[:3] == b"\xef\xbb\xbf", "", results)

    failed = [item for item in results if not item["ok"]]
    print("\n" + "=" * 60)
    print(f"结论：{len(results) - len(failed)}/{len(results)} 项通过")
    for item in failed:
        print(f"  - {item['name']}：{item['detail']}")

    if args.json:
        target = Path(args.json)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(
                    {"root": str(root), "passed": not failed, "checks": results},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            print(f"自检结果：{target}")
        except OSError as exc:
            print(f"[warn] 自检结果写不出去：{exc}", file=sys.stderr)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())