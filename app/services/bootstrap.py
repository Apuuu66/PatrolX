"""统一运行时数据库启动初始化。"""

from __future__ import annotations

from app.models.db import init_db
from app.services.kpi_v8.presets import ensure_kpi_v8_presets


def initialize_runtime_database() -> None:
    """初始化 schema 后幂等加载外置 KPI v8 预置。"""
    init_db()
    from sqlalchemy import create_engine

    from app.core.config import settings

    engine = create_engine(f"sqlite:///{settings.resolved(settings.sqlite_path)}")
    try:
        ensure_kpi_v8_presets(engine)
    finally:
        engine.dispose()
