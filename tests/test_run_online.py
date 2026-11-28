"""在线启动脚本的跨平台命令测试。"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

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


def _write_standard_venv(
    root: Path,
    *,
    lock_sha256: str | None = None,
    installed_at: datetime | None = None,
) -> None:
    python = venv_python(root)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.touch()
    venv_dir = root / ".venv"
    (venv_dir / "pyvenv.cfg").write_text(
        "version = 3.12.0\ninclude-system-site-packages = false\n",
        encoding="utf-8",
    )
    recorded_lock = lock_sha256 if lock_sha256 is not None else hashlib.sha256(b"").hexdigest()
    installed_at = installed_at or datetime.now(UTC)
    state = {
        "python": "3.12",
        "lock_sha256": recorded_lock,
        "installed_at": installed_at.isoformat(),
    }
    (venv_dir / ".patrolx-build-state.json").write_text(json.dumps(state) + "\n", encoding="utf-8")


def test_main_builds_web_before_starting_default_preview(monkeypatch) -> None:
    import run_online

    commands: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_python", lambda root: Path(".venv/bin/python"))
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
            {"cwd": run_online.ROOT / "web", "check": True},
        )
    ]


def test_main_skips_web_build_when_dev_server_is_explicit(monkeypatch) -> None:
    import run_online

    commands: list[list[str]] = []
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_python", lambda root: Path(".venv/bin/python"))
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "run", lambda command, **kwargs: commands.append(command))
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert commands == []


def test_main_installs_missing_venv_with_locked_dependencies(tmp_path: Path, monkeypatch) -> None:
    import run_online

    installs: list[Path] = []

    def install(context: object) -> int:
        root = context.root  # type: ignore[attr-defined]
        installs.append(root)
        _write_standard_venv(root)
        return 0

    monkeypatch.setattr(run_online.build, "cmd_install", install)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert installs == [tmp_path]


def test_main_reinstalls_venv_with_stale_lock_state(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path, lock_sha256="stale")
    installs: list[Path] = []

    def install(context: object) -> int:
        root = context.root  # type: ignore[attr-defined]
        installs.append(root)
        _write_standard_venv(root)
        return 0

    monkeypatch.setattr(run_online.build, "cmd_install", install)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert installs == [tmp_path]


def test_main_reinstalls_venv_without_install_marker(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    (tmp_path / ".venv" / ".patrolx-build-state.json").unlink()
    installs: list[Path] = []

    def install(context: object) -> int:
        root = context.root  # type: ignore[attr-defined]
        installs.append(root)
        _write_standard_venv(root)
        return 0

    monkeypatch.setattr(run_online.build, "cmd_install", install)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert installs == [tmp_path]


def test_main_rejects_venv_with_system_site_packages(tmp_path: Path, monkeypatch, capsys) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    (tmp_path / ".venv" / "pyvenv.cfg").write_text(
        "version = 3.12.0\ninclude-system-site-packages = true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 1
    assert "宿主机全局依赖" in capsys.readouterr().err


def test_main_reuses_fully_validated_venv(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)

    def unexpected_install(context: object) -> int:
        raise AssertionError("有效 venv 不应重新安装")

    monkeypatch.setattr(run_online.build, "cmd_install", unexpected_install)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0


def test_main_rebuilds_legacy_venv_without_install_date(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(tmp_path)
    state_path = tmp_path / ".venv" / ".patrolx-build-state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state.pop("installed_at")
    state_path.write_text(json.dumps(state), encoding="utf-8")
    installs: list[Path] = []

    def install(context: object) -> int:
        root = context.root  # type: ignore[attr-defined]
        assert not (root / ".venv").exists()
        installs.append(root)
        _write_standard_venv(root)
        return 0

    monkeypatch.setattr(run_online.build, "cmd_install", install)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert installs == [tmp_path]


def test_main_rebuilds_valid_venv_on_first_run_of_day(tmp_path: Path, monkeypatch) -> None:
    import run_online

    _write_standard_venv(
        tmp_path,
        installed_at=datetime.now(UTC) - timedelta(days=1),
    )
    old_marker = tmp_path / ".venv" / "old-environment"
    old_marker.touch()
    installs: list[Path] = []

    def install(context: object) -> int:
        root = context.root  # type: ignore[attr-defined]
        assert not (root / ".venv").exists(), "每日重建前必须删除旧 .venv"
        installs.append(root)
        _write_standard_venv(root)
        return 0

    monkeypatch.setattr(run_online.build, "cmd_install", install)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)
    monkeypatch.setattr(run_online.subprocess, "Popen", lambda *args, **kwargs: _FakeProcess())
    monkeypatch.setattr(run_online, "_wait_any", lambda processes: 0)

    assert run_online.main(["--no-reload", "--dev-web"]) == 0
    assert installs == [tmp_path]
    assert not old_marker.exists()


def test_main_reports_daily_rebuild_failure_without_restoring_venv(tmp_path: Path, monkeypatch, capsys) -> None:
    import run_online

    _write_standard_venv(
        tmp_path,
        installed_at=datetime.now(UTC) - timedelta(days=1),
    )

    def install(context: object) -> int:
        root = context.root  # type: ignore[attr-defined]
        assert not (root / ".venv").exists()
        raise run_online.build.BuildError("模拟安装失败")

    monkeypatch.setattr(run_online.build, "cmd_install", install)
    monkeypatch.setattr(run_online, "ROOT", tmp_path)
    monkeypatch.setattr(run_online, "_find_npm", lambda: "npm")
    monkeypatch.setattr(run_online, "_prepare_web", lambda root, npm: None)

    assert run_online.main(["--no-reload", "--dev-web"]) == 1
    assert "每日重建 .venv 失败" in capsys.readouterr().err
    assert not (tmp_path / ".venv").exists()
