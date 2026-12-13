"""统一运行时数据库启动初始化。"""

from __future__ import annotations

from app.models.db import init_db


def initialize_runtime_database() -> None:
    """初始化运行时数据库 schema。"""
    init_db()
