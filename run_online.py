"""PatrolX 在线服务启动器。

用法：

    python build.py install
    python build.py run

脚本使用 `.venv` 中的 Python 运行 FastAPI 后端，并默认构建、预览生产前端，统一处理 Ctrl+C
停止；缺少 `.venv` 时会提示先执行 `python build.py install`，不会自动安装依赖或回退到宿主机
全局环境。`build.py` 负责创建和校验环境，并在每个本地自然日首次在线启动时重建 `.venv`，再用
其中的 Python 执行本脚本；也可通过 `--host`、`--port`、`--web-host`、`--web-port` 覆盖默认
地址，或使用 `--dev-web` 显式启动 Vite 开发服务器。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IS_WINDOWS = os.name == "nt"


class LauncherError(RuntimeError):
    """在线启动前置条件不满足。"""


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


def _require_python(root: Path) -> Path:
    """返回已生成的虚拟环境 Python；环境缺失时只提示构建命令。"""
    python = venv_python(root)
    if not python.exists():
        raise LauncherError("缺少 .venv；请先执行 python build.py install，再使用 python build.py run 启动。")
    return python


def _find_npm() -> str:
    if IS_WINDOWS:
        return shutil.which("npm.cmd") or shutil.which("npm") or ""
    return shutil.which("npm") or ""


def _web_dependency_fingerprint(web_dir: Path) -> str:
    """计算前端依赖清单指纹，识别 package.json 与 package-lock.json 变化。"""
    hasher = hashlib.sha256()
    for name in ("package.json", "package-lock.json"):
        path = web_dir / name
        if path.exists():
            hasher.update(name.encode("utf-8"))
            hasher.update(b"\0")
            hasher.update(path.read_bytes())
    return hasher.hexdigest()


def _has_missing_direct_dependency(web_dir: Path) -> bool:
    """检查 package.json 声明的直接依赖是否已安装到 node_modules。"""
    package_path = web_dir / "package.json"
    package = json.loads(package_path.read_text(encoding="utf-8"))
    node_modules = web_dir / "node_modules"
    dependencies = package.get("dependencies", {})
    dev_dependencies = package.get("devDependencies", {})
    return any(not (node_modules / name).exists() for name in (*dependencies, *dev_dependencies))


def _web_dependencies_need_install(web_dir: Path) -> bool:
    """返回前端依赖目录是否缺失、清单变化或直接依赖缺失。"""
    node_modules = web_dir / "node_modules"
    if not node_modules.exists():
        return True
    marker = node_modules / ".patrolx-dependencies.json"
    try:
        state = json.loads(marker.read_text(encoding="utf-8"))
        fingerprint_matches = state.get("fingerprint") == _web_dependency_fingerprint(web_dir)
    except (OSError, json.JSONDecodeError, TypeError):
        fingerprint_matches = False
    return not fingerprint_matches or _has_missing_direct_dependency(web_dir)


def _prepare_web(root: Path, npm: str) -> None:
    web_dir = root / "web"
    if not _web_dependencies_need_install(web_dir):
        return
    print("[PatrolX] 安装前端依赖...")
    subprocess.run([npm, "install"], cwd=web_dir, check=True)
    node_modules = web_dir / "node_modules"
    node_modules.mkdir(parents=True, exist_ok=True)
    marker = node_modules / ".patrolx-dependencies.json"
    marker.write_text(
        json.dumps({"fingerprint": _web_dependency_fingerprint(web_dir)}) + "\n",
        encoding="utf-8",
    )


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

    try:
        python = _require_python(ROOT)
    except LauncherError as exc:
        print(f"[PatrolX] {exc}", file=sys.stderr)
        return 1

    npm = _find_npm()
    if not npm:
        print("[PatrolX] 未找到 npm，请先安装 Node.js 18+", file=sys.stderr)
        return 1

    _prepare_web(ROOT, npm)

    if not args.dev_web:
        print("[PatrolX] 构建生产前端...")
        try:
            subprocess.run(web_build_command(npm=npm), cwd=ROOT / "web", check=True)
        except subprocess.CalledProcessError:
            print("[PatrolX] 前端生产构建失败，请检查构建日志", file=sys.stderr)
            return 1

    frontend_env = os.environ.copy()
    frontend_env["VITE_API_PROXY"] = f"http://{args.host}:{args.port}"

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
        env=frontend_env,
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
