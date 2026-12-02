"""跨平台后端运行依赖契约测试。"""

from __future__ import annotations

import tomllib
from pathlib import Path


def test_windows_timezone_data_is_declared_and_locked() -> None:
    """KPI 解析使用 zoneinfo；Windows 缺少系统时区库，必须显式锁定 tzdata。"""
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = pyproject["project"]["dependencies"]
    lock = Path("requirements-lock.txt").read_text(encoding="utf-8").splitlines()

    assert any(dependency.casefold().startswith("tzdata") for dependency in dependencies)
    assert any(line.startswith("tzdata==") and "Windows" in line for line in lock)
