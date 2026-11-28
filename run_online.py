"""PatrolX 在线服务启动器。

用法：

    python run_online.py

脚本首次运行会创建 `.venv` 并按 `requirements-lock.txt` 安装依赖；每天首次启动会删除并
重建 `.venv`，当天后续启动直接复用。每次启动前都会完整校验 Python 版本、安装标记和锁文件
指纹；不会读取或回退到宿主机全局依赖，重建失败也不会恢复旧环境。启动器使用 `.venv` 中的
Python 运行 FastAPI 后端，并默认构建、预览生产前端，统一处理 Ctrl+C 停止；
也可通过 `--host`、`--port`、`--web-host`、`--web-port` 覆盖默认地址，
或使用 `--dev-web` 显式启动 Vite 开发服务器。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import time
import types
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IS_WINDOWS = os.name == "nt"


class LauncherError(RuntimeError):
    """在线启动前置条件不满足。"""


def _load_build_module() -> types.ModuleType:
    """按文件路径加载仓库根目录 build.py，避免与第三方同名模块冲突。"""
    spec = importlib.util.spec_from_file_location(
        "_patrolx_online_build",
        Path(__file__).resolve().parent / "build.py",
    )
    if spec is None or spec.loader is None:
        raise LauncherError("无法加载 build.py；请从项目根目录重新执行启动命令。")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    return module


build = _load_build_module()


def venv_python(root: Path = ROOT) -> Path:
    """返回当前平台对应的虚拟环境 Python 路径。"""
    suffix = "Scripts/python.exe" if IS_WINDOWS else "bin/python"
    return root / ".venv" / suffix


def backend_command(*, python: Path, host: str, port: int, reload: bool) -> list[str]:
    """构造后端启动命令。"""
    command = [
        str(python),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        host,
        "--port",
        str(port),
    ]
    if reload:
        command.append("--reload")
    return command


def web_build_command(*, npm: str) -> list[str]:
    """构造生产前端构建命令。"""
    return [npm, "run", "build"]


def web_command(*, npm: str, host: str, port: int, dev: bool = False) -> list[str]:
    """构造前端启动命令；默认预览生产构建，显式指定时使用开发服务器。"""
    script = "dev" if dev else "preview"
    return [npm, "run", script, "--", "--host", host, "--port", str(port)]


def _prepare_python(root: Path) -> Path:
    """确保标准 venv 可用；首次运行和每日首次启动自动精确安装。"""
    context = build.BuildContext(root=root)
    try:
        python = build.ensure_backend(context)
    except build.BuildError as exc:
        print(f"[PatrolX] Python 环境需要初始化：{exc}")
        try:
            build.cmd_install(context)
            return build.ensure_backend(context)
        except (build.BuildError, OSError) as install_exc:
            raise LauncherError(str(install_exc)) from install_exc

    if build.venv_refreshed_today(root):
        return python

    print("[PatrolX] 每日首次启动，重建 Python 虚拟环境...")
    try:
        shutil.rmtree(root / ".venv")
        build.cmd_install(context)
        return build.ensure_backend(context)
    except (build.BuildError, OSError) as exc:
        raise LauncherError(f"每日重建 .venv 失败：{exc}") from exc


def _find_npm() -> str:
    if IS_WINDOWS:
        return shutil.which("npm.cmd") or shutil.which("npm") or ""
    return shutil.which("npm") or ""


def _prepare_web(root: Path, npm: str) -> None:
    web_dir = root / "web"
    if (web_dir / "node_modules").exists():
        return
    print("[PatrolX] 安装前端依赖...")
    subprocess.run([npm, "install"], cwd=web_dir, check=True)


def _stop(processes: list[subprocess.Popen[bytes]]) -> None:
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
    for process in reversed(processes):
        if process.poll() is None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _wait_any(processes: list[subprocess.Popen[bytes]]) -> int:
    while True:
        for index, process in enumerate(processes):
            code = process.poll()
            if code is not None:
                if index == 0:
                    print("[PatrolX] 后端已退出")
                else:
                    print("[PatrolX] 前端已退出")
                return code or 1
        time.sleep(0.2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 PatrolX 在线服务（API + Web）")
    parser.add_argument("--host", default="127.0.0.1", help="后端 API 地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8000, help="后端 API 端口，默认 8000")
    parser.add_argument("--web-host", default="127.0.0.1", help="前端页面地址，默认 127.0.0.1")
    parser.add_argument("--web-port", type=int, default=5173, help="前端页面端口，默认 5173")
    parser.add_argument("--no-reload", action="store_true", help="关闭后端自动重载")
    parser.add_argument("--dev-web", action="store_true", help="使用 Vite 开发服务器（默认构建并预览生产前端）")
    args = parser.parse_args(argv)

    npm = _find_npm()
    if not npm:
        print("[PatrolX] 未找到 npm，请先安装 Node.js 18+", file=sys.stderr)
        return 1

    try:
        python = _prepare_python(ROOT)
    except LauncherError as exc:
        print(f"[PatrolX] {exc}", file=sys.stderr)
        return 1
    _prepare_web(ROOT, npm)

    if not args.dev_web:
        print("[PatrolX] 构建生产前端...")
        try:
            subprocess.run(web_build_command(npm=npm), cwd=ROOT / "web", check=True)
        except subprocess.CalledProcessError:
            print("[PatrolX] 前端生产构建失败，请检查构建日志", file=sys.stderr)
            return 1

    backend = subprocess.Popen(
        backend_command(
            python=python,
            host=args.host,
            port=args.port,
            reload=not args.no_reload,
        ),
        cwd=ROOT,
    )
    frontend = subprocess.Popen(
        web_command(npm=npm, host=args.web_host, port=args.web_port, dev=args.dev_web),
        cwd=ROOT / "web",
    )
    processes = [backend, frontend]

    print("[PatrolX] 在线服务启动中...")
    print(f"[PatrolX] 后端 API：http://{args.host}:{args.port}")
    print(f"[PatrolX] 前端页面：http://{args.web_host}:{args.web_port}")
    print("[PatrolX] 停止服务：按 Ctrl+C")

    exit_code = 0
    try:
        exit_code = _wait_any(processes)
    except KeyboardInterrupt:
        print("\n[PatrolX] 正在停止服务...")
    finally:
        _stop(processes)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
