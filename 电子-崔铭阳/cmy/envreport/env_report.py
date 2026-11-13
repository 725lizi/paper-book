"""环境指纹采集：把本机演示环境一键记下来，写说明书和验收材料时直接引用。"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys

from .. import __version__, envfmt

_KEY_ENVS = ("DEEPSEEK_API_KEY", "BACKUP_API_KEY", "OPENAI_API_KEY", "KIMI_API_KEY", "ARK_API_KEY", "DASHSCOPE_API_KEY")


def _run(cmd: list[str] | str, timeout: float = 6.0) -> str:
    try:
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=isinstance(cmd, str),
            encoding="utf-8",
            errors="replace",
        )
        # 探测失败（权限不足、命令不存在等）不把错误文本当成结果
        if p.returncode != 0:
            return ""
        out = (p.stdout or "").strip()
        return out.splitlines()[0].strip()[:240] if out else ""
    except Exception:  # noqa: BLE001 - 环境探测失败不应中断
        return ""


def _ps(script: str) -> str:
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])


def _gpu() -> str:
    smi = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    if smi:
        return smi
    if platform.system() == "Windows":
        return _ps("(Get-CimInstance Win32_VideoController | Select-Object -First 1).Name")
    return ""


def _memory_gb() -> str:
    """优先用系统 API 读物理内存；读不到就留空，绝不把错误信息当结果。"""
    if platform.system() == "Windows":
        try:
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return f"{stat.ullTotalPhys / 1024 ** 3:.1f} GB"
        except Exception:  # noqa: BLE001
            pass
        return ""
    try:
        return f"{os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 1024 ** 3:.1f} GB"
    except (AttributeError, ValueError):
        return ""


def _cpu() -> str:
    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if name:
                    return str(name).strip()
        except Exception:  # noqa: BLE001
            pass
        v = _ps("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name")
        if v:
            return v
    return platform.processor() or platform.machine()


def _port_state(host: str, port: int, timeout: float = 1.2, *, local: bool = False) -> str:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return "运行中" if local else "可访问"
    except OSError:
        return "未启动" if local else "不可访问"


def collect() -> dict:
    total, used, free = shutil.disk_usage(envfmt.ROOT)
    return {
        "generated_at": envfmt.iso(),
        "cmy_version": __version__,
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "arch": platform.machine(),
        "cpu": _cpu(),
        "cpu_count": os.cpu_count(),
        "memory": _memory_gb(),
        "gpu": _gpu(),
        "python": sys.version.split()[0],
        "node": _run(["node", "--version"]),
        "git": _run(["git", "--version"]),
        "docker": _run(["docker", "--version"]),
        "ffmpeg": _run(["ffmpeg", "-version"]),
        "disk": {"total_gb": round(total / 1024 ** 3, 1), "free_gb": round(free / 1024 ** 3, 1)},
        "network": {
            "loopback_8765": _port_state("127.0.0.1", 8765, local=True),
            "pypi.org:443": _port_state("pypi.org", 443),
            "api.deepseek.com:443": _port_state("api.deepseek.com", 443),
        },
        "api_keys_present": {k: bool(os.environ.get(k)) for k in _KEY_ENVS},
        "timezone": envfmt.now_local().tzname() if hasattr(envfmt.now_local(), "tzname") else "",
        "root": os.path.basename(envfmt.ROOT),
    }


def to_markdown(d: dict) -> str:
    net = d.get("network", {})
    keys = d.get("api_keys_present", {})
    lines = [
        "# 环境指纹报告",
        "",
        f"- 采集时间：{d.get('generated_at')}",
        f"- 采集目录：项目内 `{d.get('root')}/`",
        f"- 工具包版本：cmy {d.get('cmy_version')}",
        "",
        "## 一、软硬件环境",
        "",
        "| 项目 | 值 |",
        "|---|---|",
        f"| 操作系统 | {d.get('os')} |",
        f"| 架构 | {d.get('arch')} |",
        f"| CPU | {d.get('cpu')}（{d.get('cpu_count')} 逻辑核） |",
        f"| 内存 | {d.get('memory') or '未识别'} |",
        f"| GPU | {d.get('gpu') or '未检测到（或未安装驱动）'} |",
        f"| Python | {d.get('python')} |",
        f"| Node.js | {d.get('node') or '未安装'} |",
        f"| Git | {d.get('git') or '未安装'} |",
        f"| Docker | {d.get('docker') or '未安装'} |",
        f"| ffmpeg | {d.get('ffmpeg') or '未安装'} |",
        f"| 磁盘 | 总 {d.get('disk', {}).get('total_gb')} GB / 可用 {d.get('disk', {}).get('free_gb')} GB |",
        "",
        "## 二、网络连通性",
        "",
        "| 目标 | 状态 |",
        "|---|---|",
        f"| 本机服务（127.0.0.1:8765） | {net.get('loopback_8765')} |",
        f"| PyPI（pypi.org:443） | {net.get('pypi.org:443')} |",
        f"| 模型服务（api.deepseek.com:443） | {net.get('api.deepseek.com:443')} |",
        "",
        "## 三、模型服务环境变量（只检测是否配置，不读取、不输出内容）",
        "",
        "| 环境变量 | 是否设置 |",
        "|---|---|",
    ]
    for k, v in keys.items():
        lines.append(f"| {k} | {'已设置' if v else '未设置'} |")
    lines += [
        "",
        "## 四、结论",
        "",
        "> 网络连通性是从**当前进程**视角测的：不同代理、VPN、受限运行环境下结果可能不同；"
        "正式留档请在普通终端重新执行 `python -m cmy.cli env`。本机服务未启动时显示“未启动”属正常。",
        "",
    ]
    if "未安装" in str(d.get("docker")):
        lines.append("- **Docker 未安装**：现场部署以 `deploy/scripts/start.ps1` 一键脚本为主，Docker 作为备选方案（配置文件已备好，装好即可用）。")
    if "不可访问" in str(net.get("pypi.org:443")):
        lines.append("- **无法访问 PyPI**：本模块全部使用 Python 标准库，无需安装第三方包；接真实模型时只需配置服务地址与密钥。")
    if "不可访问" in str(net.get("api.deepseek.com:443")):
        lines.append("- **无法访问模型服务**：当前使用本地 mock 提供方；在网络可用的环境（家庭/校园网）把 `configs/providers.json` 的 primary 打开即可。")
    if not any(keys.values()):
        lines.append("- **未配置模型密钥**：开发期使用本地 mock；密钥到位后只配置环境变量，不改代码。")
    lines += [
        "",
        "> 说明：本报告由 `python -m cmy.cli env` 自动生成，可重复运行；换演示机后建议再跑一次留档。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    data = collect()
    envfmt.ensure_dir(envfmt.REPORTS)
    md_path = envfmt.path("reports", "env_fingerprint.md")
    json_path = envfmt.path("reports", "env_fingerprint.json")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(to_markdown(data) + "\n")
    envfmt.write_json(json_path, data)
    print(f"[env] 已写入 {envfmt.rel(md_path)} 与 {envfmt.rel(json_path)}")
    print(f"[env] GPU={data.get('gpu') or '-'} | Python={data.get('python')} | Docker={data.get('docker') or '未安装'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
