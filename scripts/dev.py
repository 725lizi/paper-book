"""跨平台一键启动器：检查环境、安装依赖、同时启动前后端并负责清理子进程。"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"
BACKEND_REQUIREMENTS = ROOT / "backend" / "requirements.txt"
FALLBACK_REQUIREMENTS = ROOT / "requirements.txt"

BACKEND_PORT = 8010
FRONTEND_PORT = 5173
IS_WINDOWS = os.name == "nt"

BACKEND_IMPORTS = "import fastapi, uvicorn, openai, dotenv, yaml, pydantic"
FRONTEND_MODULES = (
    "vite",
    "react",
    "react-dom",
    "react-router-dom",
    "@vitejs/plugin-react",
)

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JobObjectExtendedLimitInformation = 9
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class WindowsJob:
        """Windows Job Object：句柄关闭时强杀整棵进程树，作为 taskkill 的兜底。"""

        def __init__(self) -> None:
            self._handle = _kernel32.CreateJobObjectW(None, None)
            if not self._handle:
                raise ctypes.WinError(ctypes.get_last_error())

            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = _kernel32.SetInformationJobObject(
                self._handle,
                _JobObjectExtendedLimitInformation,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                error = ctypes.get_last_error()
                _kernel32.CloseHandle(self._handle)
                self._handle = None
                raise ctypes.WinError(error)

        def assign(self, process: subprocess.Popen) -> None:
            if not self._handle:
                return
            try:
                handle = wintypes.HANDLE(int(process._handle))
            except (AttributeError, TypeError, ValueError):
                warn(f"无法读取{process.pid}的进程句柄，Job Object 将跳过。")
                return

            if not _kernel32.AssignProcessToJobObject(self._handle, handle):
                warn(
                    f"进程 {process.pid} 未能加入 Job Object（错误码 "
                    f"{ctypes.get_last_error()}），将用 taskkill 兜底。"
                )

        def close(self) -> None:
            if self._handle:
                _kernel32.CloseHandle(self._handle)
                self._handle = None


def log(message: str) -> None:
    print(f"[dev] {message}", flush=True)


def warn(message: str) -> None:
    print(f"[dev] 提示：{message}", flush=True)


def fail(message: str) -> None:
    print(f"[dev] 错误：{message}", file=sys.stderr, flush=True)


def create_process_job() -> object | None:
    if not IS_WINDOWS:
        return None
    try:
        return WindowsJob()
    except Exception as exc:  # noqa: BLE001 - 兜底仍可 taskkill
        warn(f"Windows Job Object 初始化失败，改用 taskkill 兜底：{exc}")
        return None


def install_signal_handlers() -> None:
    """让 Ctrl+C、SIGTERM、Windows Ctrl+Break 都走同一套 finally 清理。"""

    def raise_interrupt(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, raise_interrupt)
        except (OSError, ValueError):
            pass


def check_python() -> bool:
    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    log(f"Python {version} ({sys.executable})")
    if sys.version_info < (3, 10):
        fail("需要 Python 3.10+（项目目标 3.13），请安装后重试。")
        return False
    if sys.version_info < (3, 13):
        warn(f"当前 Python {version} 低于项目目标 3.13；若出现语法/依赖问题请升级。")
    return True


def check_node() -> bool:
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node:
        fail("未找到 node。请安装 Node.js 22 并确保它在 PATH 中。")
        return False
    if not npm:
        fail("未找到 npm。请重新安装 Node.js 22（安装包包含 npm）。")
        return False
    log(f"Node: {node}")
    log(f"npm:  {npm}")
    return True


def is_port_open(port: int) -> bool:
    """通过本地连接判断端口是否已有服务监听。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def port_help(port: int) -> None:
    if IS_WINDOWS:
        log(f"  查看占用：netstat -ano | findstr :{port}")
        log("  结束进程：taskkill /PID <PID> /F")
    else:
        log(f"  查看占用：lsof -i :{port}")
        log("  结束进程：kill <PID>")


def check_ports() -> bool:
    ok = True
    for label, port in (("后端", BACKEND_PORT), ("前端", FRONTEND_PORT)):
        if is_port_open(port):
            fail(f"{label}端口 {port} 已被占用，请先停止占用进程。")
            port_help(port)
            ok = False
    if ok:
        log(f"端口检查通过：{BACKEND_PORT}、{FRONTEND_PORT} 空闲。")
    return ok


def requirements_file() -> Path | None:
    if BACKEND_REQUIREMENTS.exists():
        return BACKEND_REQUIREMENTS
    if FALLBACK_REQUIREMENTS.exists():
        return FALLBACK_REQUIREMENTS
    return None


def backend_deps_ready() -> bool:
    """已能导入关键包就认为依赖已装，避免每次启动都跑 pip。"""
    try:
        result = subprocess.run(
            [sys.executable, "-c", BACKEND_IMPORTS],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return result.returncode == 0
    except OSError:
        return False


def ensure_backend_deps() -> bool:
    requirements = requirements_file()
    if requirements is None:
        fail("未找到 backend/requirements.txt（或根 requirements.txt）。")
        return False
    if backend_deps_ready():
        log("后端依赖已就绪，跳过 pip install。")
        return True

    log(f"后端依赖缺失，安装：{requirements}")
    code = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(requirements)],
        cwd=str(ROOT),
        check=False,
    ).returncode
    if code != 0:
        fail("后端依赖安装失败。请检查网络，或手动执行：python -m pip install -r backend/requirements.txt")
        return False
    if not backend_deps_ready():
        fail("pip 安装完成但依赖仍无法导入，请检查 Python 环境。")
        return False
    log("后端依赖安装完成。")
    return True


def npm_command(*args: str) -> list[str]:
    if IS_WINDOWS:
        return ["cmd.exe", "/c", "npm", *args]
    return ["npm", *args]


def frontend_deps_ready() -> bool:
    modules = FRONTEND_DIR / "node_modules"
    return all((modules / name).exists() for name in FRONTEND_MODULES)


def ensure_frontend_deps() -> bool:
    if not (FRONTEND_DIR / "package.json").exists():
        fail("未找到 frontend/package.json。")
        return False
    if frontend_deps_ready():
        log("前端依赖已就绪，跳过 npm install。")
        return True

    log("前端依赖缺失，执行 npm install ...")
    code = subprocess.run(
        npm_command("install"),
        cwd=str(FRONTEND_DIR),
        check=False,
    ).returncode
    if code != 0:
        fail("前端依赖安装失败。请执行：cd frontend && npm install")
        return False
    if not frontend_deps_ready():
        fail("npm install 完成但关键依赖仍未找到，请检查 node_modules。")
        return False
    log("前端依赖安装完成。")
    return True


def warn_env() -> None:
    if not (ROOT / ".env").exists():
        warn("未找到 .env；/health 仍可用，但聊天会返回 503。请复制 .env.example 为 .env 并填入 Key。")


def spawn(
    name: str,
    command: list[str],
    cwd: Path,
    job: object | None = None,
) -> subprocess.Popen | None:
    log(f"启动{name}：{' '.join(command)}")
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")

    kwargs = {"cwd": str(cwd), "env": env}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True

    try:
        process = subprocess.Popen(command, **kwargs)
    except OSError as exc:
        fail(f"{name}启动失败：{exc}")
        return None

    if job is not None:
        try:
            job.assign(process)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            warn(f"{name}加入 Job Object 失败，将用 taskkill 兜底：{exc}")
    return process


def stop_process(name: str, process: subprocess.Popen | None) -> None:
    """优先结束整棵进程树，避免 npm/uvicorn 留下子进程。"""
    if process is None or process.poll() is not None:
        return

    log(f"停止{name}（PID {process.pid}）...")
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            try:
                process.terminate()
            except OSError:
                pass

    try:
        process.wait(timeout=5)
        return
    except subprocess.TimeoutExpired:
        log(f"{name}未在 5 秒内退出，强制结束。")

    if IS_WINDOWS:
        try:
            process.kill()
        except OSError:
            pass
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                process.kill()
            except OSError:
                pass

    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass


def run_servers() -> int:
    job = create_process_job()
    backend: subprocess.Popen | None = None
    frontend: subprocess.Popen | None = None
    exit_code = 1

    try:
        backend = spawn(
            "后端",
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(BACKEND_PORT),
            ],
            ROOT,
            job,
        )
        if backend is None:
            return 1

        frontend = spawn("前端", npm_command("run", "dev"), FRONTEND_DIR, job)
        if frontend is None:
            return 1

        print(flush=True)
        log(f"前端：http://127.0.0.1:{FRONTEND_PORT}")
        log(f"后端：http://127.0.0.1:{BACKEND_PORT}/health")
        log("按 Ctrl+C 同时停止前后端。")
        print(flush=True)

        exit_code = 0
        while True:
            backend_code = backend.poll()
            frontend_code = frontend.poll()
            if backend_code is not None:
                log(f"后端已退出（code={backend_code}），正在停止前端...")
                exit_code = 0 if backend_code == 0 else backend_code
                break
            if frontend_code is not None:
                log(f"前端已退出（code={frontend_code}），正在停止后端...")
                exit_code = 0 if frontend_code == 0 else frontend_code
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        log("收到 Ctrl+C，正在停止前后端...")
        exit_code = 130
    finally:
        # Windows 上先关闭 Job Object 直接杀整棵树，再 stop_process 兜底并回收句柄。
        if job is not None:
            job.close()  # type: ignore[attr-defined]
            time.sleep(0.3)
        stop_process("前端", frontend)
        stop_process("后端", backend)

    return exit_code


def main() -> int:
    install_signal_handlers()
    try:
        log(f"项目根目录：{ROOT}")
        if not check_python():
            return 1
        if not check_node():
            return 1
        if not check_ports():
            return 1

        warn_env()
        if not ensure_backend_deps():
            return 1
        if not ensure_frontend_deps():
            return 1

        return run_servers()
    except KeyboardInterrupt:
        log("已取消启动。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
