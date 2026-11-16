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
from sqlalchemy import event, func
from sqlalchemy.engine import Engine

from app.main import app
from app.models.db import (
    TaskKpiMetricResultV6,
    TaskKpiPointV6,
    TaskKpiScopeItem,
    TaskKpiScopeSnapshot,
    TaskRecord,
    session_factory,
)
from app.services.task_db import get_kpi_workbench_source_data
from tests.fixtures.kpi_v6_seed import KpiV6SeedState

KPI_POINT_INDEX_NAME = "ix_task_kpi_points_v6_task_net_measured_at"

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


def _latest_measured_at_queries(statements: list[str]) -> list[str]:
    """返回针对 KPI 点表读取最新测量时间的 SQL。"""
    matches: list[str] = []
    for statement in statements:
        normalized = " ".join(statement.lower().split())
        if "task_kpi_points_v6" not in normalized or "measured_at" not in normalized:
            continue
        if "max(" in normalized or ("order by" in normalized and "limit" in normalized):
            matches.append(statement)
    return matches


def _kpi_point_queries(statements: list[str]) -> list[str]:
    return [statement for statement in statements if "task_kpi_points_v6" in statement.lower()]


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
    """写入同设备历史候选任务，驱动真实技术分析读取链路。"""
    measured_at = datetime.combine(data_date, datetime.min.time(), tzinfo=UTC).replace(hour=8)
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
            TaskKpiPointV6(
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code="kpi.measurement_units",
                measurement_unit_id=measurement_unit_id,
                metric_resource_id=metric_resource_id,
                object_key="__all__",
                period_minutes=1440,
                measured_at=measured_at,
                value=value,
                source_file=f"{task_id}.zip",
                line_number=1,
                point_fingerprint=hashlib.sha256(
                    f"{task_id}:{measurement_unit_id}:{metric_resource_id}".encode()
                ).hexdigest(),
            )
        )
        session.commit()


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


def _seed_kpi_point(
    *,
    task_id: str,
    network_element_type: str,
    measured_at: datetime,
    fingerprint: str,
) -> None:
    """写入一条只需参与最新时间查询的合成 KPI 点。"""
    with session_factory() as session:
        session.add(
            TaskKpiPointV6(
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code="kpi.measurement_units",
                measurement_unit_id="MU_PERF",
                metric_resource_id="ME_PERF",
                object_key="__all__",
                period_minutes=1440,
                measured_at=measured_at,
                value=1.0,
                source_file=f"{task_id}.zip",
                line_number=1,
                point_fingerprint=hashlib.sha256(fingerprint.encode()).hexdigest(),
            )
        )
        session.commit()


def _index_columns(db_path: Path, index_name: str) -> list[str]:
    """读取 SQLite 指定索引的列顺序。"""
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(f"PRAGMA index_info({index_name})").fetchall()
    return [str(row[2]) for row in rows]


def _index_names(db_path: Path) -> list[str]:
    """返回 KPI 点表上的全部索引名。"""
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute("PRAGMA index_list(task_kpi_points_v6)").fetchall()
    return [str(row[1]) for row in rows]


def _kpi_point_snapshot(db_path: Path) -> tuple[int, str]:
    """返回 KPI 点行数与包含全部列值的内容指纹。"""
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute("SELECT * FROM task_kpi_points_v6 ORDER BY id").fetchall()
    return len(rows), hashlib.sha256(repr(rows).encode()).hexdigest()


def test_performance_fixture_uses_isolated_database(
    isolated_db: Path,
    kpi_v6_seed: KpiV6SeedState,
    tmp_path: Path,
) -> None:
    from app.core.config import settings

    assert settings.resolved(settings.sqlite_path) == isolated_db
    assert kpi_v6_seed.db_path == isolated_db
    assert isolated_db.is_relative_to(tmp_path)
    assert isolated_db != Path("data/patrolx.db").resolve()


def test_source_latest_measured_at_is_opt_in(kpi_v6_seed) -> None:
    default_source = get_kpi_workbench_source_data(kpi_v6_seed.umf.task_id)

    assert default_source is not None
    assert default_source.latest_measured_at is None

    summary_source = get_kpi_workbench_source_data(
        kpi_v6_seed.umf.task_id,
        include_latest_measured_at=True,
    )

    assert summary_source is not None
    assert summary_source.latest_measured_at == kpi_v6_seed.frozen_at


def test_non_summary_reads_do_not_calculate_latest_measured_at(kpi_v6_seed) -> None:
    task_id = kpi_v6_seed.umf.task_id
    unit_id = kpi_v6_seed.umf.measurement_unit_id
    metric_id = "ME_MEDIA_CREATION_SUCCESS_RATE"
    device_id = "PERF-DEVICE-001"
    with session_factory() as session:
        current = session.get(TaskRecord, task_id)
        assert current is not None
        current.customer = {**current.customer, "device_id": device_id}
        session.commit()

    _seed_completed_history(
        task_id="KPI-PERF-HISTORY",
        network_element_type=kpi_v6_seed.umf.network_element_type,
        device_id=device_id,
        measurement_unit_id=unit_id,
        metric_resource_id=metric_id,
        data_date=kpi_v6_seed.frozen_at.date() - timedelta(days=1),
        completed_at=kpi_v6_seed.frozen_at - timedelta(days=1),
        value=61.0,
    )

    with _capture_sql() as summary_sql:
        summary = client.get(f"/api/v6/kpi/tasks/{task_id}/summary")
    assert summary.status_code == 200, summary.text
    assert _latest_measured_at_queries(summary_sql)

    with _capture_sql() as metrics_sql:
        metrics = client.get(f"/api/v6/kpi/tasks/{task_id}/metrics", params={"view": "team_focus"})
    assert metrics.status_code == 200, metrics.text
    assert _kpi_point_queries(metrics_sql) == []

    with _capture_sql() as focus_sql:
        focus = client.get(
            f"/api/v6/kpi/team-focus/{kpi_v6_seed.umf.network_element_type}",
            params={"task_id": task_id},
        )
    assert focus.status_code == 200, focus.text
    assert _kpi_point_queries(focus_sql) == []

    with _capture_sql() as evidence_sql:
        evidence = client.get(f"/api/v6/kpi/tasks/{task_id}/metrics/{unit_id}/{metric_id}/evidence")
    assert evidence.status_code == 200, evidence.text
    assert _latest_measured_at_queries(evidence_sql) == []

    with _capture_sql() as technical_sql:
        technical = client.get(f"/api/v6/kpi/tasks/{task_id}/metrics/{unit_id}/{metric_id}/technical-analysis")
    assert technical.status_code == 200, technical.text
    assert technical.json()["cross_task_history"]
    assert _latest_measured_at_queries(technical_sql) == []


def test_latest_measured_at_is_task_and_network_element_scoped(kpi_v6_seed) -> None:
    current_umf_latest = datetime(2026, 11, 9, 9, 30, tzinfo=UTC)
    current_csp_latest = datetime(2026, 11, 12, 10, 45, tzinfo=UTC)
    _seed_kpi_point(
        task_id=kpi_v6_seed.umf.task_id,
        network_element_type="UMF",
        measured_at=datetime(2026, 11, 6, 9, tzinfo=UTC),
        fingerprint="umf-earlier",
    )
    _seed_kpi_point(
        task_id=kpi_v6_seed.umf.task_id,
        network_element_type="UMF",
        measured_at=current_umf_latest,
        fingerprint="umf-latest",
    )
    _seed_kpi_point(
        task_id=kpi_v6_seed.umf.task_id,
        network_element_type="CSP",
        measured_at=datetime(2026, 11, 10, 11, tzinfo=UTC),
        fingerprint="umf-task-wrong-network-type",
    )
    _seed_kpi_point(
        task_id=kpi_v6_seed.csp.task_id,
        network_element_type="UMF",
        measured_at=datetime(2026, 11, 11, 11, tzinfo=UTC),
        fingerprint="csp-task-wrong-network-type",
    )
    _seed_kpi_point(
        task_id=kpi_v6_seed.csp.task_id,
        network_element_type="CSP",
        measured_at=current_csp_latest,
        fingerprint="csp-latest",
    )

    umf_source = get_kpi_workbench_source_data(
        kpi_v6_seed.umf.task_id,
        include_latest_measured_at=True,
    )
    csp_source = get_kpi_workbench_source_data(
        kpi_v6_seed.csp.task_id,
        include_latest_measured_at=True,
    )

    assert umf_source is not None
    assert csp_source is not None
    assert umf_source.latest_measured_at == current_umf_latest
    assert csp_source.latest_measured_at == current_csp_latest

    with session_factory() as session:
        umf_max = (
            session.query(func.max(TaskKpiPointV6.measured_at))
            .filter(
                TaskKpiPointV6.task_id == kpi_v6_seed.umf.task_id,
                TaskKpiPointV6.network_element_type == "UMF",
            )
            .scalar()
        )
        csp_max = (
            session.query(func.max(TaskKpiPointV6.measured_at))
            .filter(
                TaskKpiPointV6.task_id == kpi_v6_seed.csp.task_id,
                TaskKpiPointV6.network_element_type == "CSP",
            )
            .scalar()
        )

    assert umf_source.latest_measured_at == (umf_max if umf_max.tzinfo else umf_max.replace(tzinfo=UTC))
    assert csp_source.latest_measured_at == (csp_max if csp_max.tzinfo else csp_max.replace(tzinfo=UTC))


def test_latest_measured_at_with_no_network_element_type_uses_task_scope() -> None:
    task_id = "KPI-PERF-UNTYPED"
    expected_latest = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
    _seed_task_snapshot(
        task_id=task_id,
        network_element_type=None,
        frozen_at=datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
    )
    _seed_kpi_point(
        task_id=task_id,
        network_element_type="UMF",
        measured_at=datetime(2026, 11, 7, 12, 0, tzinfo=UTC),
        fingerprint="untyped-umf",
    )
    _seed_kpi_point(
        task_id=task_id,
        network_element_type="CSP",
        measured_at=expected_latest,
        fingerprint="untyped-csp",
    )
    _seed_kpi_point(
        task_id="KPI-PERF-UNTYPED-OTHER",
        network_element_type="CSP",
        measured_at=datetime(2026, 11, 10, 12, 0, tzinfo=UTC),
        fingerprint="untyped-other-task",
    )

    source = get_kpi_workbench_source_data(task_id, include_latest_measured_at=True)

    assert source is not None
    assert source.network_element_type is None
    assert source.latest_measured_at == expected_latest


def test_latest_measured_at_is_none_when_task_has_no_kpi_points() -> None:
    task_id = "KPI-PERF-EMPTY"
    _seed_task_snapshot(
        task_id=task_id,
        network_element_type="UMF",
        frozen_at=datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
    )

    source = get_kpi_workbench_source_data(task_id, include_latest_measured_at=True)

    assert source is not None
    assert source.latest_measured_at is None


def test_latest_measured_at_query_uses_dedicated_index_without_temp_sort(
    isolated_db: Path,
    kpi_v6_seed,
) -> None:
    with _capture_sql() as statements:
        source = get_kpi_workbench_source_data(
            kpi_v6_seed.umf.task_id,
            include_latest_measured_at=True,
        )

    assert source is not None
    latest_queries = _latest_measured_at_queries(statements)
    assert len(latest_queries) == 1
    normalized_query = " ".join(latest_queries[0].lower().split())
    assert "max(" not in normalized_query
    assert "order by task_kpi_points_v6.measured_at desc" in normalized_query
    assert "limit" in normalized_query

    with sqlite3.connect(isolated_db) as connection:
        rows = connection.execute(
            """
            EXPLAIN QUERY PLAN
            SELECT measured_at
            FROM task_kpi_points_v6
            WHERE task_id = ? AND network_element_type = ?
            ORDER BY measured_at DESC
            LIMIT 1
            """,
            (kpi_v6_seed.umf.task_id, kpi_v6_seed.umf.network_element_type),
        ).fetchall()

    plan = "\n".join(str(row[3]) for row in rows)
    assert KPI_POINT_INDEX_NAME in plan
    assert "USE TEMP B-TREE FOR ORDER BY" not in plan.upper()


def test_new_database_has_dedicated_kpi_point_index(isolated_db: Path) -> None:
    assert _index_columns(isolated_db, KPI_POINT_INDEX_NAME) == [
        "task_id",
        "network_element_type",
        "measured_at",
    ]


def test_init_db_backfills_missing_index_idempotently_without_changing_kpi_points(
    isolated_db: Path,
    kpi_v6_seed,
) -> None:
    from app.models.db import init_db

    before = _kpi_point_snapshot(isolated_db)
    assert before[0] > 0
    with sqlite3.connect(isolated_db) as connection:
        connection.execute(f"DROP INDEX {KPI_POINT_INDEX_NAME}")
    assert _index_columns(isolated_db, KPI_POINT_INDEX_NAME) == []

    init_db()
    init_db()

    assert _index_columns(isolated_db, KPI_POINT_INDEX_NAME) == [
        "task_id",
        "network_element_type",
        "measured_at",
    ]
    assert _index_names(isolated_db).count(KPI_POINT_INDEX_NAME) == 1
    assert _kpi_point_snapshot(isolated_db) == before


def test_init_db_raises_index_ddl_failure_and_retries_after_recovery(
    isolated_db: Path,
) -> None:
    from app.models.db import init_db

    with sqlite3.connect(isolated_db) as connection:
        connection.execute(f"DROP INDEX {KPI_POINT_INDEX_NAME}")

    def fail_index_ddl(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        normalized = " ".join(statement.upper().split())
        if f"CREATE INDEX IF NOT EXISTS {KPI_POINT_INDEX_NAME.upper()}" in normalized:
            raise RuntimeError("synthetic index ddl failure")

    event.listen(Engine, "before_cursor_execute", fail_index_ddl)
    try:
        with pytest.raises(RuntimeError, match="synthetic index ddl failure"):
            init_db()
    finally:
        event.remove(Engine, "before_cursor_execute", fail_index_ddl)

    assert _index_columns(isolated_db, KPI_POINT_INDEX_NAME) == []

    init_db()

    assert _index_columns(isolated_db, KPI_POINT_INDEX_NAME) == [
        "task_id",
        "network_element_type",
        "measured_at",
    ]
