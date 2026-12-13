"""046 KPI 长期资产表与预置标签种子测试。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models.db import (
    KpiMetric,
    KpiTag,
    KpiUnit,
    KpiUnitAlias,
    init_db,
    session_factory,
)


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "patrolx.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    init_db()
    return path


def test_kpi_asset_tables_are_created(isolated_db: Path) -> None:
    expected = {
        "kpi_units",
        "kpi_unit_aliases",
        "kpi_unit_audits",
        "kpi_unit_candidates",
        "kpi_metrics",
        "kpi_metric_thresholds",
        "kpi_threshold_audits",
        "kpi_tags",
        "kpi_metric_tags",
        "kpi_metric_name_lookup",
        "kpi_import_events",
    }
    engine_name = str(isolated_db)
    assert engine_name.endswith("patrolx.db")
    from app.models.db import runtime_sqlite_engine

    with runtime_sqlite_engine().connect() as conn:
        from sqlalchemy import inspect as sql_inspect

        tables = set(sql_inspect(conn).get_table_names())
    assert expected <= tables


def test_unit_name_alias_is_globally_unique(isolated_db: Path) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    with session_factory() as session:
        session.add(
            KpiUnit(
                unit_id="u-1",
                unit_code="pod_metric_unit",
                name_en="Pod Metric Unit",
                network_element_types=["UMF"],
                enabled=True,
                source="confirm",
                revision=1,
                created_by="local",
                updated_by="local",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiUnitAlias(
                alias_id="a-1",
                unit_id="u-1",
                name_raw="Pod Metric Unit",
                name_norm="pod metric unit",
                created_at=now,
            )
        )
        session.commit()
        session.add(
            KpiUnitAlias(
                alias_id="a-2",
                unit_id="u-1",
                name_raw="Pod Metric Unit",
                name_norm="pod metric unit",
                created_at=now,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_metric_identity_is_unit_and_normalized_column(isolated_db: Path) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    with session_factory() as session:
        session.add(
            KpiUnit(
                unit_id="u-1",
                unit_code="pod_metric_unit",
                name_en="Pod Metric Unit",
                network_element_types=["UMF"],
                enabled=True,
                source="confirm",
                revision=1,
                created_by="local",
                updated_by="local",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiMetric(
                metric_id="m-1",
                unit_id="u-1",
                column_name="CPU Usage(%)",
                column_norm="cpu_usage",
                display_name="CPU Usage(%)",
                ignored=False,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        session.commit()
        session.add(
            KpiMetric(
                metric_id="m-2",
                unit_id="u-1",
                column_name="CPU Usage (%)",
                column_norm="cpu_usage",
                display_name="CPU Usage (%)",
                ignored=False,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_preset_tags_are_seeded_idempotently(isolated_db: Path) -> None:
    with session_factory() as session:
        first = session.scalars(select(KpiTag).order_by(KpiTag.sort_order)).all()
        assert [(item.preset_key, item.name, item.color, item.sort_order) for item in first] == [
            ("team_focus", "团队关注", "#1677FF", 10),
            ("media", "媒体", "#13C2C2", 20),
            ("core_metric", "核心指标", "#722ED1", 30),
            ("on_call", "值班关注", "#FA8C16", 40),
        ]
        first[0].name = "管理员已改名"
        first[0].color = "#FF0000"
        session.commit()
    init_db()
    with session_factory() as session:
        modified = session.get(KpiTag, first[0].tag_id)
        assert modified is not None
        assert modified.name == "管理员已改名"
        assert modified.color == "#FF0000"
        assert session.scalar(select(KpiTag).where(KpiTag.preset_key == "team_focus")) is modified


def test_init_db_drops_legacy_tables_with_foreign_keys(isolated_db: Path) -> None:
    """互相引用的旧 KPI 表必须按破坏性迁移整组删除，不受外键约束阻塞。"""
    from sqlalchemy import create_engine, text

    engine = create_engine(f"sqlite:///{isolated_db}")
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=ON"))
        conn.execute(text("CREATE TABLE kpi_v7_measurement_units (unit_id TEXT PRIMARY KEY, name TEXT NOT NULL)"))
        conn.execute(
            text(
                "CREATE TABLE kpi_v7_metric_definitions ("
                "metric_id TEXT PRIMARY KEY, unit_id TEXT NOT NULL, "
                "FOREIGN KEY(unit_id) REFERENCES kpi_v7_measurement_units(unit_id))"
            )
        )
        conn.execute(text("INSERT INTO kpi_v7_measurement_units VALUES ('u-legacy', 'Legacy')"))
        conn.execute(text("INSERT INTO kpi_v7_metric_definitions VALUES ('m-legacy', 'u-legacy')"))
    engine.dispose()

    init_db()

    from app.models.db import runtime_sqlite_engine

    with runtime_sqlite_engine().connect() as conn:
        tables = set(conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).scalars())
        assert "kpi_v7_measurement_units" not in tables
        assert "kpi_v7_metric_definitions" not in tables
        assert "kpi_units" in tables
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
