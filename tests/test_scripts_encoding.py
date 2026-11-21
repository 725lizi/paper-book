r"""Windows 脚本编码守卫（离线、秒级）。

背景（2026-11-19 真实踩坑）：
    `scripts\start_demo.ps1` 里全是中文注释和中文提示语。Windows PowerShell 5.1
    读取 .ps1 时，**没有 UTF-8 BOM 就按 ANSI/GBK 解释**，中文会变成乱码，进而
    出现“字符串未终止 / 意外的 token”这类语法错误——脚本一行都跑不起来，
    但双击 .cmd 仍然会停在“按任意键关闭”，看起来像“启动成功了但页面不对”。

所以这里守住三条：
1. 所有 .ps1 必须带 UTF-8 BOM；
2. .ps1 用 UTF-8 解码后不能出现替换字符（U+FFFD），否则说明编码已损坏；
3. .cmd 必须是纯 ASCII（cmd.exe 在中文代码页下对多字节字符很敏感）。

运行：
    python -m pytest tests/test_scripts_encoding.py -q
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _ps1_files() -> list[Path]:
    return sorted(SCRIPTS.glob("*.ps1"))


def _cmd_files() -> list[Path]:
    return sorted(SCRIPTS.glob("*.cmd"))


def test_powershell_scripts_have_utf8_bom():
    files = _ps1_files()
    assert files, "scripts/ 下应当有 .ps1 脚本"
    missing = [path.name for path in files if not path.read_bytes().startswith(b"\xef\xbb\xbf")]
    assert not missing, (
        "这些 .ps1 缺少 UTF-8 BOM，Windows PowerShell 5.1 会把中文读成乱码并报语法错误："
        + "、".join(missing)
    )


def test_powershell_scripts_decode_cleanly():
    for path in _ps1_files():
        text = path.read_text(encoding="utf-8-sig")
        assert "\ufffd" not in text, f"{path.name} 含替换字符，编码已损坏"


def test_cmd_scripts_are_ascii_only():
    for path in _cmd_files():
        raw = path.read_bytes()
        offending = [byte for byte in raw if byte > 0x7F]
        assert not offending, f"{path.name} 含非 ASCII 字节，中文代码页下可能解析失败"