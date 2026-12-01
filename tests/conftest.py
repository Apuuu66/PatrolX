"""pytest 全局测试环境。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="patrolx-test-"))
os.environ["PATROLX_OUTPUT_DIR"] = str(_TMP / "output")
os.environ["PATROLX_UPLOADS_DIR"] = str(_TMP / "uploads")
os.environ["PATROLX_SQLITE_PATH"] = str(_TMP / "patrolx.db")
os.environ["PATROLX_CONFIG_DIR"] = "deploy/config"


@pytest.fixture(autouse=True)
def _admin_auth_override() -> None:
    """集成测试默认管理员；认证链路由 tests/test_auth.py 单独覆盖。"""
    from app.main import app
    from app.models.db import AuthSession
    from app.services.auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token="integration-test-token",
        username="integration-admin",
        role="admin",
    )
    yield
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture(autouse=True)
def _wait_for_background_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试结束先等待后台任务收尾，再恢复运行目录和 SQLite 的 monkeypatch。"""
    from tests.baseline_helpers import wait_for_task_service_idle

    yield
    wait_for_task_service_idle()


@pytest.fixture(scope="session", autouse=True)
def _initialize_test_database() -> None:
    """共享测试库只需初始化一次；各用例自行清理业务数据。"""
    from app.models.db import init_db

    init_db()


@pytest.fixture(autouse=True)
def _clean_rule_states() -> None:
    """每个用例开始前清空共享库中的规则归属状态。"""
    with sqlite3.connect(_TMP / "patrolx.db", timeout=30) as connection:
        connection.execute("DELETE FROM rule_states")


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """为单条测试切换到独立 SQLite，并完成 v7 建表与迁移。"""
    from app.core.config import settings
    from app.models.db import init_db

    path = tmp_path / "patrolx-v7.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    init_db()
    return path
