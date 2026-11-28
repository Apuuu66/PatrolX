"""在线启动命令测试。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.build.conftest import (
    FakeRunner,
    build,  # noqa: E402
    make_context,
)


def test_run_maps_existing_launcher(tmp_path: Path) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    assert build.cmd_run(context) == 0
    assert runner.commands() == [[str(build.venv_python(tmp_path)), "run_online.py"]]


def test_run_requires_backend_environment(tmp_path: Path) -> None:
    context = build.BuildContext(root=tmp_path, runner=FakeRunner())
    with pytest.raises(build.BuildError, match="python build.py install"):
        build.cmd_run(context)


def test_run_rebuilds_venv_when_install_date_is_stale(tmp_path: Path) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    state_path = tmp_path / ".venv" / build.VENV_STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["installed_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    state_path.write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "requirements-lock.txt").write_text("pytest==9.1.1\n", encoding="utf-8")
    old_marker = tmp_path / ".venv" / "old-environment"
    old_marker.touch()

    def recreate_venv(command: list[str], cwd: Path | None) -> int:
        if command[1:3] == ["-m", "venv"]:
            make_context(tmp_path, runner)
        return 0

    runner.callback = recreate_venv

    assert build.cmd_run(context) == 0
    assert not old_marker.exists()
    assert runner.commands()[-1] == [str(build.venv_python(tmp_path)), "run_online.py"]


def test_run_reuses_venv_refreshed_today(tmp_path: Path) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    state_path = tmp_path / ".venv" / build.VENV_STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["installed_at"] = datetime.now(UTC).isoformat()
    state_path.write_text(json.dumps(state), encoding="utf-8")

    assert build.cmd_run(context) == 0
    assert runner.commands() == [[str(build.venv_python(tmp_path)), "run_online.py"]]


def test_run_refuses_to_rebuild_current_venv_on_windows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(build, "IS_WINDOWS", True)
    context = make_context(tmp_path)
    state_path = tmp_path / ".venv" / build.VENV_STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["installed_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(build.sys, "executable", str(build.venv_python(tmp_path)))

    with pytest.raises(build.BuildError, match="系统 Python"):
        build.cmd_run(context)

    assert build.venv_python(tmp_path).exists()


def test_run_checks_npm_before_rebuilding_stale_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    state_path = tmp_path / ".venv" / build.VENV_STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["installed_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    state_path.write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "requirements-lock.txt").write_text("pytest==9.1.1\n", encoding="utf-8")
    old_marker = tmp_path / ".venv" / "old-environment"
    old_marker.touch()
    monkeypatch.setattr(build, "find_node_tool", lambda name: "")

    with pytest.raises(build.BuildError, match="Node.js"):
        build.cmd_run(context)

    assert old_marker.exists()


def test_main_forwards_launcher_options(monkeypatch: pytest.MonkeyPatch) -> None:
    forwarded: list[str] = []

    def capture(context: build.BuildContext, *, forward: list[str] | None = None) -> int:
        forwarded.extend(forward or [])
        return 0

    monkeypatch.setattr(build, "cmd_run", capture)

    assert build.main(["run", "--no-reload", "--port", "9000"]) == 0
    assert forwarded == ["--no-reload", "--port", "9000"]
