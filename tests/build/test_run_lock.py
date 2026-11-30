"""T003A 仓库外进程级运行锁测试。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.core import run_lock
from tests.build.conftest import PROJECT_ROOT, build  # noqa: E402


def _lock_dir(tmp_path: Path) -> Path:
    return tmp_path.parent / f"patrolx-run-locks-{tmp_path.name}"


def _configure_lock_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    lock_dir = _lock_dir(tmp_path)
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(lock_dir))
    return lock_dir


def _child_env(parent: run_lock.RunLockHandle) -> dict[str, str]:
    env = dict(os.environ)
    env.update(parent.env())
    return env


def test_lock_path_is_outside_repo_and_not_dependency_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    path = run_lock.run_lock_path(tmp_path)

    assert tmp_path not in path.parents
    assert path != build.lock_path(tmp_path)
    assert path.name != build.lock_path(tmp_path).name


def test_lock_file_inside_repository_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path))

    with pytest.raises(run_lock.RunLockError, match="仓库外"):
        run_lock.run_lock_path(tmp_path)
    with pytest.raises(run_lock.RunLockError, match="仓库外"):
        run_lock.acquire_run_lock(tmp_path)


def test_second_acquire_is_immediate_and_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    with run_lock.acquire_run_lock(tmp_path) as first:
        assert first.token
        assert first.path.read_text(encoding="utf-8").find(first.token) >= 0
        started = time.monotonic()
        with pytest.raises(run_lock.RunLockBusyError):
            run_lock.acquire_run_lock(tmp_path)
        assert time.monotonic() - started < 1.0

    with run_lock.acquire_run_lock(tmp_path):
        pass


def test_second_build_process_fails_immediately(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {run_lock.RUN_LOCK_FD_ENV, run_lock.RUN_LOCK_TOKEN_ENV, run_lock.RUN_LOCK_PATH_ENV}
    }

    with run_lock.acquire_run_lock(PROJECT_ROOT):
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, "build.py", "run-lock", "--check"],
            cwd=PROJECT_ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        elapsed = time.monotonic() - started

    assert result.returncode != 0
    assert elapsed < 5.0
    assert "运行锁" in result.stderr


def test_acquire_failure_does_not_run_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    def fail_acquire(fd: int) -> None:
        raise OSError(5, "injected lock failure")

    monkeypatch.setattr(run_lock, "acquire_file_lock", fail_acquire)
    ran = False

    with pytest.raises(run_lock.RunLockError, match="加锁失败"):
        with run_lock.run_lock(tmp_path):
            ran = True

    assert ran is False


def test_inherited_token_and_fd_are_validated_in_child_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        script = f"""
from pathlib import Path
from app.core import run_lock
root = Path({str(tmp_path)!r})
child = run_lock.validate_inherited_run_lock(root)
assert child.token == {parent.token!r}
with run_lock.run_lock(root) as nested:
    assert nested.token == {parent.token!r}
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            env=_child_env(parent),
            pass_fds=(parent.fd,),
            check=False,
            capture_output=True,
            text=True,
        )

    assert result.returncode == 0, result.stderr


def test_inherited_wrong_token_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        env = _child_env(parent)
        env[run_lock.RUN_LOCK_TOKEN_ENV] = "0" * 64
        script = f"""
from pathlib import Path
from app.core import run_lock
run_lock.validate_inherited_run_lock(Path({str(tmp_path)!r}))
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            env=env,
            pass_fds=(parent.fd,),
            check=False,
            capture_output=True,
            text=True,
        )

    assert result.returncode != 0
    assert "令牌" in result.stderr


def test_inherited_invalid_fd_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        env = _child_env(parent)
        env[run_lock.RUN_LOCK_FD_ENV] = "999999"
        script = f"""
from pathlib import Path
from app.core import run_lock
run_lock.validate_inherited_run_lock(Path({str(tmp_path)!r}))
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            env=env,
            pass_fds=(parent.fd,),
            check=False,
            capture_output=True,
            text=True,
        )

    assert result.returncode != 0
    assert "FD" in result.stderr or "文件描述符" in result.stderr


def test_partial_inherited_env_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)
    monkeypatch.setenv(run_lock.RUN_LOCK_FD_ENV, "3")
    monkeypatch.delenv(run_lock.RUN_LOCK_TOKEN_ENV, raising=False)
    monkeypatch.delenv(run_lock.RUN_LOCK_PATH_ENV, raising=False)
    ran = False

    with pytest.raises(run_lock.RunLockError, match="不完整"):
        with run_lock.run_lock(tmp_path):
            ran = True

    assert ran is False


def test_inherited_release_does_not_release_parent_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_lock_dir(monkeypatch, tmp_path)

    with run_lock.acquire_run_lock(tmp_path) as parent:
        script = f"""
from pathlib import Path
from app.core import run_lock
child = run_lock.validate_inherited_run_lock(Path({str(tmp_path)!r}))
child.release()
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            env=_child_env(parent),
            pass_fds=(parent.fd,),
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr

        with pytest.raises(run_lock.RunLockBusyError):
            run_lock.acquire_run_lock(tmp_path)
