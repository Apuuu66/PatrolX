"""跨平台文件锁与 Windows 启动导入回归测试。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_kpi_lock_modules_import_when_fcntl_is_unavailable_on_windows() -> None:
    script = """
import os
import sys
import types

original_os_name = os.name
os.name = "nt"
msvcrt = types.ModuleType("msvcrt")
msvcrt.LK_NBLCK = 2
msvcrt.LK_UNLCK = 0
msvcrt.locking = lambda fd, mode, nbytes: None
sys.modules["msvcrt"] = msvcrt
import app.core.file_lock
assert app.core.file_lock.msvcrt is msvcrt

# 恢复真实解释器平台后导入其余依赖；锁后端的 Windows 选择已经完成。
sys.modules.pop("msvcrt")
os.name = original_os_name

class BlockUnixOnlyModules:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "fcntl":
            raise ModuleNotFoundError("No module named 'fcntl'", name="fcntl")
        return None

sys.meta_path.insert(0, BlockUnixOnlyModules())
import app.services.kpi_point_migration
import app.services.kpi_point_publish
print("OK")
"""
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_file_lock_supports_empty_lock_file(tmp_path: Path) -> None:
    from app.core import file_lock

    lock_path = tmp_path / "empty.lock"
    first = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    second = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    first_locked = False
    second_locked = False
    try:
        file_lock.acquire_file_lock(first)
        first_locked = True
        with pytest.raises(file_lock.FileLockBusyError):
            file_lock.acquire_file_lock(second)
        assert lock_path.stat().st_size == 0

        file_lock.release_file_lock(first)
        first_locked = False
        file_lock.acquire_file_lock(second)
        second_locked = True
        file_lock.release_file_lock(second)
        second_locked = False
    finally:
        if first_locked:
            file_lock.release_file_lock(first)
        if second_locked:
            file_lock.release_file_lock(second)
        os.close(second)
        os.close(first)
