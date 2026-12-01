"""质量门禁命令测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.core import run_lock
from tests.build.conftest import (
    FakeRunner,
    build,  # noqa: E402
    make_context,
)


def _clear_run_lock_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        run_lock.RUN_LOCK_FD_ENV,
        run_lock.RUN_LOCK_TOKEN_ENV,
        run_lock.RUN_LOCK_PATH_ENV,
    ):
        monkeypatch.delenv(key, raising=False)


def _outside_evidence_root(tmp_path: Path) -> Path:
    """假仓库位于 tmp_path；证据根必须放在其外部，避免被 fail-closed 拒绝。"""
    return tmp_path.parent / f"patrolx-evidence-{tmp_path.name}"


def _token_probe(seen: dict[str, str | None]) -> object:
    def callback(command: list[str], cwd: Path | None) -> int:
        seen["token"] = os.environ.get(run_lock.RUN_LOCK_TOKEN_ENV)
        seen["fd"] = os.environ.get(run_lock.RUN_LOCK_FD_ENV)
        seen["evidence_root"] = os.environ.get("PATROLX_EVIDENCE_ROOT")
        return 0

    return callback


def test_lint_runs_check_and_format(tmp_path: Path) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    assert build.cmd_lint(context) == 0
    python = str(build.venv_python(tmp_path))
    assert runner.commands() == [
        [python, "-m", "ruff", "check", "app", "tests"],
        [python, "-m", "ruff", "format", "--check", "app", "tests"],
    ]


def test_lint_failure_propagates(tmp_path: Path) -> None:
    context = make_context(tmp_path, FakeRunner(result=1))
    assert build.cmd_lint(context) == 1


def test_test_runs_pytest_and_excludes_performance_by_default(tmp_path: Path) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    assert build.cmd_test(context) == 0
    assert runner.commands() == [[str(build.venv_python(tmp_path)), "-m", "pytest", "--ignore=tests/performance"]]


def test_test_accepts_targeted_pytest_args(tmp_path: Path) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    assert build.cmd_test(context, targets=["tests/test_x.py", "-q"]) == 0
    assert runner.commands() == [
        [str(build.venv_python(tmp_path)), "-m", "pytest", "--ignore=tests/performance", "tests/test_x.py", "-q"]
    ]


def test_main_forwards_targeted_test_args_after_double_dash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = FakeRunner()
    context = make_context(tmp_path, runner)
    monkeypatch.setattr(build, "BuildContext", lambda: context)

    assert build.main(["test", "--", "tests/test_x.py", "-q"]) == 0
    assert runner.commands() == [
        [str(build.venv_python(tmp_path)), "-m", "pytest", "--ignore=tests/performance", "tests/test_x.py", "-q"]
    ]


def test_test_rejects_explicit_performance_target(tmp_path: Path) -> None:
    context = make_context(tmp_path, FakeRunner())

    with pytest.raises(build.BuildError, match="perf-backend"):
        build.cmd_test(context, targets=["./tests/performance/test_x.py"])


def test_test_failure_propagates(tmp_path: Path) -> None:
    context = make_context(tmp_path, FakeRunner(result=2))
    assert build.cmd_test(context) == 2


def test_verify_holds_run_lock_and_exports_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_verify(context) == 0

    assert seen["token"] and len(seen["token"]) == 64
    assert seen["fd"] and seen["fd"].isdigit()
    assert os.environ.get(run_lock.RUN_LOCK_TOKEN_ENV) is None
    assert runner.commands() == [[str(build.venv_python(tmp_path)), "-m", "app.cli", "run", "--product", "UMF"]]


def test_verify_one_holds_run_lock_and_exports_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_verify_one(context, rule="kpi.measurement_units") == 0

    assert seen["token"] and len(seen["token"]) == 64
    assert seen["fd"] and seen["fd"].isdigit()
    assert os.environ.get(run_lock.RUN_LOCK_TOKEN_ENV) is None


def test_e2e_holds_run_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    evidence_root = _outside_evidence_root(tmp_path)
    monkeypatch.setenv("PATROLX_EVIDENCE_ROOT", str(evidence_root))
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_e2e(context) == 0

    assert seen["token"] and len(seen["token"]) == 64
    assert seen["evidence_root"] == str(evidence_root.resolve())
    assert os.environ.get(run_lock.RUN_LOCK_TOKEN_ENV) is None
    assert runner.commands() == [["npm", "run", "e2e"]]


def test_e2e_requires_evidence_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.delenv("PATROLX_EVIDENCE_ROOT", raising=False)
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with pytest.raises(build.BuildError, match="PATROLX_EVIDENCE_ROOT"):
        build.cmd_e2e(context)

    assert runner.commands() == []


def test_e2e_rejects_evidence_root_inside_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    monkeypatch.setenv(
        "PATROLX_EVIDENCE_ROOT",
        str(tmp_path / "web" / "e2e" / "evidence-inside-repo"),
    )
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with pytest.raises(build.BuildError, match="仓库外"):
        build.cmd_e2e(context)

    assert runner.commands() == []


def test_e2e_rejects_dot_tmp_evidence_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    monkeypatch.setenv("PATROLX_EVIDENCE_ROOT", str(tmp_path / "evidence" / ".tmp"))
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with pytest.raises(build.BuildError, match=r"\.tmp"):
        build.cmd_e2e(context)

    assert runner.commands() == []


def test_e2e_reuses_inherited_lock_without_self_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path.parent / f"locks-{tmp_path.name}"))
    monkeypatch.setenv("PATROLX_EVIDENCE_ROOT", str(_outside_evidence_root(tmp_path)))
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, str(parent.fd))
        monkeypatch.setenv(run_lock.RUN_LOCK_TOKEN_ENV, parent.token)
        monkeypatch.setenv(run_lock.RUN_LOCK_PATH_ENV, str(parent.path))

        assert build.cmd_e2e(context) == 0
        assert runner.commands() == [["npm", "run", "e2e"]]

        with pytest.raises(run_lock.RunLockBusyError):
            run_lock.acquire_run_lock(tmp_path)


def test_heavy_command_reuses_inherited_lock_without_self_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path.parent / f"locks-{tmp_path.name}"))
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, str(parent.fd))
        monkeypatch.setenv(run_lock.RUN_LOCK_TOKEN_ENV, parent.token)
        monkeypatch.setenv(run_lock.RUN_LOCK_PATH_ENV, str(parent.path))

        assert build.cmd_verify(context) == 0
        assert runner.commands() == [[str(build.venv_python(tmp_path)), "-m", "app.cli", "run", "--product", "UMF"]]

        with pytest.raises(run_lock.RunLockBusyError):
            run_lock.acquire_run_lock(tmp_path)


def test_invalid_inherited_lock_fails_closed_before_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, "999999")
    monkeypatch.setenv(run_lock.RUN_LOCK_TOKEN_ENV, "0" * 64)
    monkeypatch.setenv(run_lock.RUN_LOCK_PATH_ENV, str(run_lock.run_lock_path(tmp_path)))
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with pytest.raises(build.BuildError, match="运行锁"):
        build.cmd_verify(context)

    assert runner.commands() == []


def test_run_lock_check_uses_outside_lock_and_not_dependency_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path.parent / f"locks-{tmp_path.name}"))
    context = build.BuildContext(root=tmp_path, runner=FakeRunner())

    assert build.cmd_run_lock(context, check=True) == 0

    output = capsys.readouterr().out
    lock_path = run_lock.run_lock_path(tmp_path)
    assert "运行锁校验通过" in output
    assert lock_path.exists()
    assert tmp_path not in lock_path.parents
    assert "requirements-lock" not in output
    assert not (tmp_path / "requirements-lock.txt").exists()


def test_run_lock_check_fails_when_busy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path.parent / f"locks-{tmp_path.name}"))
    context = build.BuildContext(root=tmp_path, runner=FakeRunner())

    with run_lock.acquire_run_lock(tmp_path):
        with pytest.raises(build.BuildError, match="运行锁"):
            build.cmd_run_lock(context, check=True)


def test_perf_backend_requires_explicit_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(build.PERF_FLAG_ENV, raising=False)
    context = make_context(tmp_path, FakeRunner())

    with pytest.raises(build.BuildError, match="PATROLX_RUN_PERF"):
        build.cmd_perf_backend(context)


def test_perf_backend_holds_lock_and_runs_backend_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setenv(build.PERF_FLAG_ENV, "1")
    evidence_root = _outside_evidence_root(tmp_path)
    monkeypatch.setenv("PATROLX_EVIDENCE_ROOT", str(evidence_root))
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_perf_backend(context) == 0

    assert seen["evidence_root"] == str(evidence_root.resolve())

    assert seen["token"] and len(seen["token"]) == 64
    assert runner.commands() == [
        [str(build.venv_python(tmp_path)), "-m", "pytest", "tests/performance/test_kpi_v7_backend_perf.py"]
    ]


def test_perf_web_requires_explicit_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(build.PERF_FLAG_ENV, raising=False)
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    context = make_context(tmp_path, FakeRunner())

    with pytest.raises(build.BuildError, match="PATROLX_RUN_PERF"):
        build.cmd_perf_web(context)


def test_perf_web_requires_evidence_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setenv(build.PERF_FLAG_ENV, "1")
    monkeypatch.delenv("PATROLX_EVIDENCE_ROOT", raising=False)
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with pytest.raises(build.BuildError, match="PATROLX_EVIDENCE_ROOT"):
        build.cmd_perf_web(context)

    assert runner.commands() == []


def test_perf_web_holds_lock_and_runs_frontend_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setenv(build.PERF_FLAG_ENV, "1")
    monkeypatch.setattr(build, "find_node_tool", lambda name: name)
    evidence_root = _outside_evidence_root(tmp_path)
    monkeypatch.setenv("PATROLX_EVIDENCE_ROOT", str(evidence_root))
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_perf_web(context) == 0

    assert seen["evidence_root"] == str(evidence_root.resolve())

    assert seen["token"] and len(seen["token"]) == 64
    assert runner.commands() == [["npx", "playwright", "test", "--config", "playwright.perf.config.ts"]]


def test_test_does_not_hold_run_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_test(context) == 0

    assert seen["token"] is None


def test_default_runner_passes_run_lock_fd_to_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from tests.build.conftest import PROJECT_ROOT

    _clear_run_lock_env(monkeypatch)
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path.parent / f"locks-{tmp_path.name}"))

    with run_lock.acquire_run_lock(tmp_path) as parent:
        monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, str(parent.fd))
        monkeypatch.setenv(run_lock.RUN_LOCK_TOKEN_ENV, parent.token)
        monkeypatch.setenv(run_lock.RUN_LOCK_PATH_ENV, str(parent.path))
        script = (
            "from pathlib import Path\n"
            "from app.core import run_lock\n"
            f"child = run_lock.validate_inherited_run_lock(Path({str(tmp_path)!r}))\n"
            f"assert child.token == {parent.token!r}\n"
        )

        assert build.default_runner([sys.executable, "-c", script], PROJECT_ROOT) == 0


def test_contract_holds_run_lock_and_exports_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_run_lock_env(monkeypatch)
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    assert build.cmd_contract(context) == 0

    assert seen["token"] and len(seen["token"]) == 64
    assert seen["fd"] and seen["fd"].isdigit()
    assert os.environ.get(run_lock.RUN_LOCK_TOKEN_ENV) is None
    assert runner.commands() == [[str(build.venv_python(tmp_path)), "-m", "app.contract.export"]]


def test_contract_reuses_inherited_run_lock_without_self_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path.parent / f"locks-{tmp_path.name}"))
    seen: dict[str, str | None] = {}
    runner = FakeRunner(callback=_token_probe(seen))
    context = make_context(tmp_path, runner)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, str(parent.fd))
        monkeypatch.setenv(run_lock.RUN_LOCK_TOKEN_ENV, parent.token)
        monkeypatch.setenv(run_lock.RUN_LOCK_PATH_ENV, str(parent.path))

        assert build.cmd_contract(context) == 0

    assert seen["token"] == parent.token


def test_contract_fails_closed_with_invalid_inherited_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_run_lock_env(monkeypatch)
    monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, "999999")
    monkeypatch.setenv(run_lock.RUN_LOCK_TOKEN_ENV, "0" * 64)
    monkeypatch.setenv(run_lock.RUN_LOCK_PATH_ENV, str(run_lock.run_lock_path(tmp_path)))
    runner = FakeRunner()
    context = make_context(tmp_path, runner)

    with pytest.raises(build.BuildError, match="运行锁"):
        build.cmd_contract(context)

    assert runner.commands() == []
