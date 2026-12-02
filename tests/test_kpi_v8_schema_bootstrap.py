"""KPI v8 数据库初始化测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import inspect

from app.models.db import ensure_kpi_v8_schema, init_db

V8_TABLES = {
    "kpi_v8_resources",
    "kpi_v8_unit_fragments",
    "kpi_v8_metric_aliases",
    "kpi_v8_discovered_metrics",
    "kpi_v8_column_ignores",
    "kpi_v8_import_events",
    "kpi_v8_audits",
    "kpi_v8_settings",
    "kpi_v8_threshold_configs",
    "kpi_v8_baselines",
}


def _tables(path: Path, prefix: str) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if row[0].startswith(prefix)
        }


@pytest.fixture
def v8_db(isolated_db: Path) -> Path:
    return isolated_db


def test_ensure_kpi_v8_schema_contains_exactly_ten_tables(v8_db: Path) -> None:
    engine = __import__("sqlalchemy").create_engine(f"sqlite:///{v8_db}")
    try:
        ensure_kpi_v8_schema(engine)
        ensure_kpi_v8_schema(engine)
        assert _tables(v8_db, "kpi_v8_") == V8_TABLES
        assert inspector_table_names(engine, "kpi_v7_") == 11
    finally:
        engine.dispose()


def inspector_table_names(engine, prefix: str) -> int:
    inspector = inspect(engine)
    return sum(name.startswith(prefix) for name in inspector.get_table_names())


def test_init_db_installs_v8_without_v7_regression(tmp_path, monkeypatch) -> None:
    from app.core.config import settings

    path = tmp_path / "bootstrap.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    init_db()
    assert _tables(path, "kpi_v7_") == {
        "kpi_v7_measurement_units",
        "kpi_v7_measurement_objects",
        "kpi_v7_metric_definitions",
        "kpi_v7_metric_bindings",
        "kpi_v7_tag_definitions",
        "kpi_v7_metric_tags",
        "kpi_v7_baselines",
        "kpi_v7_baseline_revisions",
        "kpi_v7_config_audits",
        "kpi_v7_idempotency_records",
        "kpi_v7_task_publication_states",
    }
    assert _tables(path, "kpi_v8_") == V8_TABLES
