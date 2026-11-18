"""KPI 工作台大数据量读取路径的性能边界测试。"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.models.db import (
    TaskKpiMetricDailyAggregateV6,
    TaskKpiMetricResultV6,
    TaskKpiPointGeneration,
    TaskKpiScopeItem,
    TaskKpiScopeSnapshot,
    TaskRecord,
    session_factory,
)
from app.services.kpi_point_store import read_generation_evidence
from app.services.task_db import get_kpi_workbench_source_data
from tests.fixtures.kpi_v6_seed import KpiV6SeedState

ACTIVE_GENERATION_INDEX_NAME = "uq_task_kpi_point_generation_active_scope"
LEGACY_POINT_TABLES = ("task_kpi_points", "task_kpi_points_v6")

client = TestClient(app)


@contextmanager
def _capture_sql() -> Iterator[list[str]]:
    """捕获当前线程内所有 SQLAlchemy 引擎执行的 SQL。"""
    statements: list[str] = []

    def before_cursor_execute(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", before_cursor_execute)


def _legacy_point_queries(statements: list[str]) -> list[str]:
    """返回仍访问旧逐点表的 SQL，用于证明核心查询只读 SQLite 索引。"""
    return [statement for statement in statements if any(table in statement.lower() for table in LEGACY_POINT_TABLES)]


def _seed_task_snapshot(
    *,
    task_id: str,
    network_element_type: str | None,
    frozen_at: datetime,
) -> None:
    """为范围测试写入最小可读取任务与冻结快照。"""
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=f"{task_id} 性能范围任务",
                mode="online",
                status="completed",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={} if network_element_type is None else {"product": network_element_type},
                package_kind="inspection",
                rule_network_element_type=network_element_type,
                version="V6",
                stats={},
                created_at=frozen_at - timedelta(minutes=1),
                completed_at=frozen_at,
                last_run_at=frozen_at,
            )
        )
        session.add(
            TaskKpiScopeSnapshot(
                task_id=task_id,
                network_element_type=network_element_type,
                team_focus_revision=0,
                config_fingerprint=hashlib.sha256(task_id.encode()).hexdigest(),
                data_date=frozen_at.date(),
                frozen_at=frozen_at,
                snapshot_payload={},
            )
        )
        session.commit()


def _seed_completed_history(
    *,
    task_id: str,
    network_element_type: str,
    device_id: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    data_date: date,
    completed_at: datetime,
    value: float,
) -> None:
    """写入同设备历史候选任务、active generation 与日聚合。"""
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=f"{task_id} 性能历史任务",
                mode="online",
                status="completed",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={"product": network_element_type, "device_id": device_id},
                package_kind="inspection",
                rule_network_element_type=network_element_type,
                version="V5",
                stats={},
                created_at=completed_at,
                completed_at=completed_at,
                last_run_at=completed_at,
            )
        )
        session.add(
            TaskKpiScopeSnapshot(
                task_id=task_id,
                network_element_type=network_element_type,
                team_focus_revision=0,
                config_fingerprint=hashlib.sha256(task_id.encode()).hexdigest(),
                data_date=data_date,
                frozen_at=completed_at,
                snapshot_payload={"enabled_measurement_unit_ids": [measurement_unit_id], "metric_count": 1},
            )
        )
        session.add(
            TaskKpiScopeItem(
                task_id=task_id,
                network_element_type=network_element_type,
                measurement_unit_id=measurement_unit_id,
                metric_resource_id=metric_resource_id,
                metric_kind="base",
                config_snapshot={
                    "name_zh": metric_resource_id,
                    "role": "base",
                    "is_percentage": metric_resource_id.endswith("_RATE"),
                    "daily_aggregation": "latest",
                },
                scope_status="ready",
            )
        )
        session.add(
            TaskKpiMetricResultV6(
                task_id=task_id,
                network_element_type=network_element_type,
                measurement_unit_id=measurement_unit_id,
                metric_resource_id=metric_resource_id,
                source_rule_code="kpi.measurement_units",
                decision="pass",
                special_state=None,
                yesterday_trend="stable",
                needs_attention_group=None,
                today_value=value,
                yesterday_value=value,
                change=0,
                unit="%" if metric_resource_id.endswith("_RATE") else "times",
                importance="normal",
                reason="性能历史合成值",
                effective_point_count=1,
                result_payload={
                    "metric_role": "base",
                    "is_percentage": metric_resource_id.endswith("_RATE"),
                    "evidence_available": True,
                    "current_status": "normal",
                    "trend_status": "stable",
                },
                result_fingerprint=hashlib.sha256(f"{task_id}:result".encode()).hexdigest(),
                published_at=completed_at,
            )
        )
        session.add(
            TaskKpiPointGeneration(
                generation_id=f"gen-{task_id.lower()}",
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code="kpi.measurement_units",
                owner_key=f"{task_id}:kpi.measurement_units",
                rule_version="1.2.0",
                generation_seq=1,
                status="active",
                manifest_path=f"kpi/points/gen-{task_id.lower()}/manifest.json",
                manifest_digest=hashlib.sha256(f"{task_id}:manifest".encode()).hexdigest(),
                schema_version=1,
                file_count=0,
                point_count=1,
                byte_count=0,
                max_measured_at=datetime.combine(data_date, datetime.min.time(), tzinfo=UTC),
                created_at=completed_at,
                validated_at=completed_at,
                activated_at=completed_at,
            )
        )
        session.add(
            TaskKpiMetricDailyAggregateV6(
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code="kpi.measurement_units",
                measurement_unit_id=measurement_unit_id,
                metric_resource_id=metric_resource_id,
                object_key="__all__",
                period_minutes=1440,
                data_date=data_date,
                raw_row_count=1,
                point_count=1,
                valid_count=1,
                value_sum=value,
                value_min=value,
                value_max=value,
                value_latest=value,
                latest_point_order=datetime.combine(data_date, datetime.min.time(), tzinfo=UTC).isoformat(),
                source_files=[f"{task_id}.zip"],
                primary_source_file=f"{task_id}.zip",
                created_at=completed_at,
                updated_at=completed_at,
            )
        )
        session.commit()


def _seed_active_generation(
    *,
    task_id: str,
    network_element_type: str,
    measured_at: datetime,
    fingerprint: str,
    source_rule_code: str = "kpi.measurement_units",
) -> None:
    """写入一个只需参与最新时间查询的 active generation。"""
    with session_factory() as session:
        session.add(
            TaskKpiPointGeneration(
                generation_id=f"gen-{hashlib.sha256(fingerprint.encode()).hexdigest()[:32]}",
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code=source_rule_code,
                owner_key=f"{task_id}:{source_rule_code}",
                rule_version="1.2.0",
                generation_seq=1,
                status="active",
                manifest_path=f"kpi/points/{hashlib.sha256(fingerprint.encode()).hexdigest()[:32]}/manifest.json",
                manifest_digest=hashlib.sha256(fingerprint.encode()).hexdigest(),
                schema_version=1,
                file_count=0,
                point_count=1,
                byte_count=0,
                max_measured_at=measured_at,
                created_at=measured_at,
                validated_at=measured_at,
                activated_at=measured_at,
            )
        )
        session.commit()


def _index_columns(db_path: Path, index_name: str) -> list[str]:
    """读取 SQLite 指定索引的列顺序。"""
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(f"PRAGMA index_info({index_name})").fetchall()
    return [str(row[2]) for row in rows]


def _legacy_table_names(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN (?, ?)",
            LEGACY_POINT_TABLES,
        ).fetchall()
    return [str(row[0]) for row in rows]


def test_performance_fixture_uses_cloned_isolated_database(
    kpi_v6_seed: KpiV6SeedState,
    tmp_path: Path,
) -> None:
    from app.core.config import settings

    assert settings.resolved(settings.sqlite_path) == kpi_v6_seed.db_path
    assert kpi_v6_seed.db_path == tmp_path / "kpi-v6-seed" / "patrolx-v6.db"
    assert kpi_v6_seed.db_path.is_relative_to(tmp_path)
    assert kpi_v6_seed.db_path != Path("data/patrolx.db").resolve()


def test_source_latest_measured_at_is_opt_in(kpi_v6_seed) -> None:
    with session_factory() as session:
        snapshot = session.get(TaskKpiScopeSnapshot, kpi_v6_seed.umf.task_id)
        assert snapshot is not None
        snapshot.latest_measured_at = datetime(2030, 1, 1, tzinfo=UTC)
        session.commit()

    default_source = get_kpi_workbench_source_data(kpi_v6_seed.umf.task_id)

    assert default_source is not None
    assert default_source.latest_measured_at is None

    summary_source = get_kpi_workbench_source_data(
        kpi_v6_seed.umf.task_id,
        include_latest_measured_at=True,
    )

    assert summary_source is not None
    assert summary_source.latest_measured_at == datetime(2026, 11, 5, 8, 0, tzinfo=UTC)


def test_core_summary_reads_do_not_use_legacy_point_tables(kpi_v6_seed) -> None:
    task_id = kpi_v6_seed.umf.task_id
    with session_factory() as session:
        current = session.get(TaskRecord, task_id)
        assert current is not None
        current.customer = {**current.customer, "device_id": "PERF-DEVICE-001"}
        session.commit()

    with _capture_sql() as summary_sql:
        summary = client.get(f"/api/v6/kpi/tasks/{task_id}/summary")
    assert summary.status_code == 200, summary.text
    assert _legacy_point_queries(summary_sql) == []
    assert any("task_kpi_point_generations" in item.lower() for item in summary_sql)

    with _capture_sql() as metrics_sql:
        metrics = client.get(f"/api/v6/kpi/tasks/{task_id}/metrics", params={"view": "team_focus"})
    assert metrics.status_code == 200, metrics.text
    assert _legacy_point_queries(metrics_sql) == []

    with _capture_sql() as focus_sql:
        focus = client.get(
            f"/api/v6/kpi/team-focus/{kpi_v6_seed.umf.network_element_type}",
            params={"task_id": task_id},
        )
    assert focus.status_code == 200, focus.text
    assert _legacy_point_queries(focus_sql) == []


def test_evidence_is_read_on_demand_from_generation_files(kpi_v6_seed) -> None:
    task_id = kpi_v6_seed.umf.task_id
    generation_id = kpi_v6_seed.point_generation_ids[f"{task_id}:main"]
    task_root = kpi_v6_seed.point_task_roots[task_id]
    metric_id = "ME_MEDIA_CREATION_SUCCESS_RATE"

    evidence = read_generation_evidence(task_root, generation_id, metric_resource_id=metric_id)

    assert evidence.stats.selected_files == 7
    assert len(evidence.points) == 7
    assert evidence.points[-1]["value"] == 63.7
    assert all(point["metric_resource_id"] == metric_id for point in evidence.points)


def test_latest_measured_at_is_task_and_network_element_scoped(kpi_v6_seed) -> None:
    expected_latest = datetime(2026, 11, 9, 9, 30, tzinfo=UTC)
    _seed_active_generation(
        task_id=kpi_v6_seed.umf.task_id,
        network_element_type="UMF",
        measured_at=expected_latest,
        fingerprint="umf-latest",
        source_rule_code="kpi.measurement_units.perf_umf_latest",
    )
    _seed_active_generation(
        task_id=kpi_v6_seed.umf.task_id,
        network_element_type="CSP",
        measured_at=datetime(2026, 11, 8, 9, 30, tzinfo=UTC),
        fingerprint="csp-earlier",
        source_rule_code="kpi.measurement_units.perf_csp_earlier",
    )

    umf_source = get_kpi_workbench_source_data(kpi_v6_seed.umf.task_id, include_latest_measured_at=True)
    assert umf_source is not None
    assert umf_source.latest_measured_at == expected_latest


def test_latest_measured_at_with_no_network_element_type_uses_task_scope() -> None:
    task_id = "KPI-PERF-UNTYPED"
    expected_latest = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    _seed_task_snapshot(
        task_id=task_id,
        network_element_type=None,
        frozen_at=datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
    )
    _seed_active_generation(
        task_id=task_id,
        network_element_type="UMF",
        measured_at=datetime(2026, 11, 7, 12, 0, tzinfo=UTC),
        fingerprint="untyped-umf",
    )
    _seed_active_generation(
        task_id=task_id,
        network_element_type="CSP",
        measured_at=expected_latest,
        fingerprint="untyped-csp",
    )
    _seed_task_snapshot(
        task_id="KPI-PERF-UNTYPED-OTHER",
        network_element_type=None,
        frozen_at=datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
    )
    _seed_active_generation(
        task_id="KPI-PERF-UNTYPED-OTHER",
        network_element_type="CSP",
        measured_at=datetime(2026, 11, 10, 12, 0, tzinfo=UTC),
        fingerprint="untyped-other-task",
    )

    source = get_kpi_workbench_source_data(task_id, include_latest_measured_at=True)

    assert source is not None
    assert source.network_element_type is None
    assert source.latest_measured_at == expected_latest


def test_latest_measured_at_is_none_when_task_has_no_active_generation() -> None:
    task_id = "KPI-PERF-EMPTY"
    _seed_task_snapshot(
        task_id=task_id,
        network_element_type="UMF",
        frozen_at=datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
    )

    source = get_kpi_workbench_source_data(task_id, include_latest_measured_at=True)

    assert source is not None
    assert source.latest_measured_at is None


def test_active_generation_scope_is_unique_and_legacy_tables_are_absent(isolated_db: Path) -> None:
    task_id = "KPI-PERF-UNIQUE"
    frozen_at = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
    _seed_task_snapshot(task_id=task_id, network_element_type="UMF", frozen_at=frozen_at)
    _seed_active_generation(
        task_id=task_id,
        network_element_type="UMF",
        measured_at=frozen_at,
        fingerprint="active-first",
    )

    with pytest.raises(IntegrityError):
        _seed_active_generation(
            task_id=task_id,
            network_element_type="UMF",
            measured_at=frozen_at + timedelta(minutes=1),
            fingerprint="active-second",
        )

    assert _index_columns(isolated_db, ACTIVE_GENERATION_INDEX_NAME) == [
        "task_id",
        "network_element_type",
        "source_rule_code",
    ]
    assert _legacy_table_names(isolated_db) == []


def test_workbench_technical_history_uses_sqlite_aggregates_only(kpi_v6_seed) -> None:
    task_id = kpi_v6_seed.umf.task_id
    unit_id = kpi_v6_seed.umf.measurement_unit_id
    metric_id = "ME_MEDIA_CREATION_SUCCESS_RATE"
    _seed_completed_history(
        task_id="KPI-PERF-HISTORY",
        network_element_type=kpi_v6_seed.umf.network_element_type,
        device_id="PERF-DEVICE-001",
        measurement_unit_id=unit_id,
        metric_resource_id=metric_id,
        data_date=kpi_v6_seed.frozen_at.date() - timedelta(days=1),
        completed_at=kpi_v6_seed.frozen_at - timedelta(days=1),
        value=61.0,
    )
    with session_factory() as session:
        current = session.get(TaskRecord, task_id)
        assert current is not None
        current.customer = {**current.customer, "device_id": "PERF-DEVICE-001"}
        session.commit()

    with _capture_sql() as technical_sql:
        technical = client.get(f"/api/v6/kpi/tasks/{task_id}/metrics/{unit_id}/{metric_id}/technical-analysis")
    assert technical.status_code == 200, technical.text
    payload = technical.json()
    assert payload["point_data_available"] is True
    assert payload["cross_task_history"]
    assert _legacy_point_queries(technical_sql) == []


def test_workbench_technical_history_sql_count_is_constant(kpi_v6_seed) -> None:
    """技术分析候选任务增加时只能批量查询，不得逐任务产生 N+1 SQL。"""
    task_id = kpi_v6_seed.umf.task_id
    unit_id = kpi_v6_seed.umf.measurement_unit_id
    metric_id = "ME_MEDIA_CREATION_SUCCESS_RATE"
    device_id = "PERF-CONSTANT-SQL-DEVICE"
    with session_factory() as session:
        current = session.get(TaskRecord, task_id)
        assert current is not None
        current.customer = {**current.customer, "device_id": device_id}
        session.commit()

    def seed_candidate(index: int) -> None:
        completed_at = kpi_v6_seed.frozen_at - timedelta(days=index)
        _seed_completed_history(
            task_id=f"KPI-PERF-CONSTANT-SQL-{index}",
            network_element_type=kpi_v6_seed.umf.network_element_type,
            device_id=device_id,
            measurement_unit_id=unit_id,
            metric_resource_id=metric_id,
            data_date=completed_at.date(),
            completed_at=completed_at,
            value=60.0 + index,
        )

    def technical_sql_count() -> int:
        with _capture_sql() as statements:
            response = client.get(f"/api/v6/kpi/tasks/{task_id}/metrics/{unit_id}/{metric_id}/technical-analysis")
        assert response.status_code == 200, response.text
        return len(statements)

    seed_candidate(1)
    one_candidate_count = technical_sql_count()
    for index in range(2, 7):
        seed_candidate(index)
    six_candidate_count = technical_sql_count()

    assert six_candidate_count == one_candidate_count
