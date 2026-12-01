"""API 请求会话边界；路由层不直接依赖 SQLAlchemy。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TypeAlias

from sqlalchemy.orm import Session

from app.models.db import session_factory

DatabaseSession: TypeAlias = Session


def get_db_session() -> Iterator[DatabaseSession]:
    """为单次请求提供事务边界；异常时由调用方显式回滚。"""
    with session_factory() as session:
        yield session


__all__ = ["DatabaseSession", "get_db_session"]
