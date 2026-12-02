"""在线运行脚本的跨平台命令与启动边界测试。"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from run_online import backend_command, venv_python, web_build_command, web_command


def test_backend_command_uses_venv_python_and_uvicorn() -> None:
    command = backend_command(
        python=Path(".venv/bin/python"),
        host="0.0.0.0",
        port=9000,
        reload=False,
    )
    assert command == [
        ".venv/bin/python",
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        "9000",
    ]


def test_web_build_command_builds_production_assets() -> None:
    command = web_build_command(npm="npm.cmd")
    assert command == ["npm.cmd", "run", "build"]


def test_web_command_defaults_to_previewing_production_assets() -> None:
    command = web_command(npm="npm.cmd", host="0.0.0.0", port=5174)
    assert command == [
        "npm.cmd",
        "run",
        "preview",
        "--",
        "--host",
        "0.0.0.0",
        "--port",
        "5174",
    ]


def test_web_command_can_explicitly_start_vite_dev_server() -> None:
    command = web_command(npm="npm.cmd", host="127.0.0.1", port=5173, dev=True)
    assert command == [
        "npm.cmd",
        "run",
        "dev",
        "--",
        "--host",
        "127.0.0.1",
        "--port",
        "5173",
    ]


class _FakeProcess:
    def poll(self) -> int:
        return 0

    def terminate(self) -> None:
        return None

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        return None


def _write_standard_venv(root: Path, *, installed_at: datetime | None = None) -> None:
    python = venv_python(root)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.touch()
    venv_dir = root / ".venv"
    (venv_dir / "pyvenv.cfg").write_text(
        "version = 3.12.0\ninclude-system-site-packages = false\n",
        encoding="utf-8",
    )
    state = {
        "python": "3.12",
        "lock_sha256": "test-lock",
        "installed_at": (installed_at or datetime.now(UTC)).isoformat(),
    }
    (venv_dir / ".patrolx-build-state.json").write_text(json.dumps(state) + "\n", encoding="utf-8")


def test_main_tells_user_to_build_missing_venv(tmp_path: Path, monkeypatch, capsys) -> None:
    import run_online

    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(
        run_online.subprocess,
        "Popen",
        lambda *args, **kwargs: pytest.fail("缺少 .venv 时不应启动在线服务"),
    )

    assert run_online.main(["--no-reload", "--dev-web"]) == 1
    assert "python build.py install" in capsys.readouterr().err


def test_missing_venv_hint_precedes_npm_check(tmp_path: Path, monkeypatch, capsys) -> None:
    import run_online

    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "")

    assert run_online.main(["--dev-web"]) == 1
    assert "python build.py install" in capsys.readouterr().err


def test_main_reuses_existing_venv(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(
        tmp_path,
        installed_at=datetime.now(UTC) - timedelta(days=1),
    )
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0


def test_main_builds_web_before_starting_default_preview(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    commands: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(
        run_online.subprocess,
        "run",
        lambda command, **kwargs: commands.append((command, kwargs)),
    )
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload"]) == 0
    assert commands == [
        (
            ["npm", "run", "build"],
            {"cwd": tmp_path / "web", "check": True},
        )
    ]


def test_main_skips_web_build_when_dev_server_is_explicit(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    commands: list[list[str]] = []
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "run", lambda command, **kwargs: commands.append(command))
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert commands == []


def test_main_starts_backend_with_venv_python(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    commands: list[list[str]] = []
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(
        run_online.subprocess,
        "Popen",
        lambda command, **kwargs: commands.append(command) or _FakeProcess(),
    )
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert commands[0] == backend_command(
        python=venv_python(tmp_path),
        host="127.0.0.1",
        port=8000,
        reload=False,
    )


def test_main_sets_frontend_api_proxy_to_backend_port(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    popen_kwargs: list[dict[str, object]] = []

    def _popen(command: list[str], **kwargs: object) -> _FakeProcess:
        popen_kwargs.append(kwargs)
        return _FakeProcess()

    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", _popen)
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web", "--port", "18020"]) == 0
    assert popen_kwargs[1]["env"]["VITE_API_PROXY"] == "http://127.0.0.1:18020"


def test_main_installs_web_dependencies_when_package_is_missing_or_lock_changes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "node_modules").mkdir()
    (web_dir / "package.json").write_text(
        json.dumps({"dependencies": {"openapi-fetch": "^0.17.0"}}),
        encoding="utf-8",
    )
    (web_dir / "package-lock.json").write_text("{}", encoding="utf-8")

    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> int:
        commands.append(command)
        (web_dir / "node_modules" / "openapi-fetch").mkdir(exist_ok=True)
        return 0

    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online.subprocess, "run", fake_run)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert commands == [["npm", "install"]]

    (web_dir / "package-lock.json").write_text('{"lockfileVersion": 3}', encoding="utf-8")
    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert commands == [["npm", "install"], ["npm", "install"]]
