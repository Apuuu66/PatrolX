"""043 KPI 点文件存储的 191 万点性能与迁移空间基准。"""

from __future__ import annotations

import csv
import hashlib
import os
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

import app.models.db as db_module
from app.core.config import settings
from app.main import app
from app.models.db import (
    KpiTeamFocusItem,
    KpiTeamFocusRevision,
    KpiV6MeasurementUnit,
    TaskKpiMetricDailyAggregateV6,
    TaskKpiMetricResultV6,
    TaskKpiScopeItem,
    TaskKpiScopeSnapshot,
    TaskRecord,
    TaskRuleScopeItem,
    session_factory,
)
from app.services.kpi_point_migration import inventory_ledger_digest
from app.services.kpi_point_store import (
    build_point_generation,
    iter_generation_points,
    read_generation_evidence,
)
from tests.fixtures.kpi_v6_seed import _activate_generation
from tests.test_kpi_point_migration import (
    LEDGER_TABLES,
    _bootstrap_current_schema,
    _create_legacy_point_tables,
    _seed_inventory,
)
from tests.test_kpi_workbench_performance import (
    _capture_sql,
    _legacy_point_queries,
    _seed_completed_history,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("PATROLX_RUN_PERF") != "1",
    reason="大基准仅在 PATROLX_RUN_PERF=1 时运行",
)

METRIC_COUNT = 75
OBJECT_COUNT = 51
POINT_COUNT = 500
EXPECTED_POINT_COUNT = METRIC_COUNT * OBJECT_COUNT * POINT_COUNT
TASK_ID = "KPI-PERF-1912500"
NETWORK_ELEMENT_TYPE = "UMF"
MEASUREMENT_UNIT_ID = "MU_PERF_1912500"
SOURCE_RULE_CODE = "kpi.measurement_units"
METRIC_IDS = tuple(f"ME_PERF_{index:03d}" for index in range(METRIC_COUNT))
START_AT = datetime(2026, 11, 1, 0, 0, tzinfo=timezone(timedelta(hours=8)))
FROZEN_AT = datetime(2026, 11, 2, 16, 0, tzinfo=UTC)
DATA_DATE = date(2026, 11, 2)
SOURCE_IDENTIFIER = "Performance Measurement Results/PerfResult_20261101000000.csv"
LEGACY_TABLES = ("task_kpi_points", "task_kpi_points_v6")


@dataclass(frozen=True, slots=True)
class RepresentativeRuntime:
    """大任务基准所需的隔离数据库、输出根和点 generation 身份。"""

    root: Path
    task_id: str
    task_root: Path
    generation_id: str
    measurement_unit_id: str
    metric_resource_id: str


def _alias_groups() -> dict[str, list[str]]:
    """每个指标使用固定的中文别名列，覆盖 alias_groups 的真实匹配路径。"""
    return {metric_id: [f"性能指标{index:03d}"] for index, metric_id in enumerate(METRIC_IDS)}


def _write_representative_csv(task_root: Path) -> Path:
    """生成 25,500 行 × 75 指标列的固定合成 CSV。"""
    aliases = _alias_groups()
    path = task_root / SOURCE_IDENTIFIER
    path.parent.mkdir(parents=True, exist_ok=True)
    metric_columns = [aliases[metric_id][0] for metric_id in METRIC_IDS]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["设备类型：UMF"])
        writer.writerow(["测量单元名称：191 万点性能测量单元"])
        writer.writerow(["container", "测量开始时间", "测量结束时间", "周期(分钟)", *metric_columns])
        for object_index in range(OBJECT_COUNT):
            object_key = f"OBJ-{object_index:03d}"
            for point_index in range(POINT_COUNT):
                measured_at = START_AT + timedelta(minutes=5 * point_index)
                measured_text = measured_at.isoformat()
                row_index = object_index * POINT_COUNT + point_index
                values = [
                    f"{((row_index + metric_index * 17) % 10_000) / 100:.2f}" for metric_index in range(METRIC_COUNT)
                ]
                writer.writerow([object_key, measured_text, measured_text, "5", *values])
    return path


def _seed_representative_database(generation: Any, task_root: Path) -> None:
    """写入任务、75 指标、关注项、代表性日聚合和 active generation 索引。"""
    focus_count = 10
    focus_groups = ("failure", "warning", "trend_degraded", "unjudgeable", "needs_config")
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=TASK_ID,
                name="191 万点 KPI 性能任务",
                mode="online",
                status="completed",
                trigger="api",
                package_file="perf-1912500.zip",
                customer={"product": NETWORK_ELEMENT_TYPE, "device_id": "PERF-DEVICE-1912500"},
                package_kind="inspection",
                rule_network_element_type=NETWORK_ELEMENT_TYPE,
                version="V6",
                stats={},
                created_at=FROZEN_AT - timedelta(minutes=30),
                completed_at=FROZEN_AT,
                last_run_at=FROZEN_AT,
            )
        )
        session.add(
            TaskKpiScopeSnapshot(
                task_id=TASK_ID,
                network_element_type=NETWORK_ELEMENT_TYPE,
                team_focus_revision=1,
                config_fingerprint=hashlib.sha256(TASK_ID.encode()).hexdigest(),
                data_date=DATA_DATE,
                frozen_at=FROZEN_AT,
                snapshot_payload={
                    "enabled_measurement_unit_ids": [MEASUREMENT_UNIT_ID],
                    "metric_count": METRIC_COUNT,
                    "team_focus_count": focus_count,
                },
            )
        )
        session.add(
            KpiV6MeasurementUnit(
                network_element_type=NETWORK_ELEMENT_TYPE,
                measurement_unit_id=MEASUREMENT_UNIT_ID,
                name_zh="191 万点性能测量单元",
                name_en="191M Point Performance Unit",
                inspection_enabled=True,
                revision=1,
                config_fingerprint=hashlib.sha256(MEASUREMENT_UNIT_ID.encode()).hexdigest(),
                source="preset",
                origin_task_id=TASK_ID,
                created_at=FROZEN_AT,
                updated_at=FROZEN_AT,
            )
        )
        focus_revision = session.get(KpiTeamFocusRevision, NETWORK_ELEMENT_TYPE)
        if focus_revision is None:
            session.add(
                KpiTeamFocusRevision(
                    network_element_type=NETWORK_ELEMENT_TYPE,
                    revision=1,
                    updated_at=FROZEN_AT,
                )
            )
        else:
            focus_revision.revision = 1
            focus_revision.updated_at = FROZEN_AT
        session.add(
            TaskRuleScopeItem(
                task_id=TASK_ID,
                rule_code=SOURCE_RULE_CODE,
                rule_version="1.3.0",
                category="kpi",
                priority=1,
                execution_order=20,
                assignment_snapshot={"network_element_types": [NETWORK_ELEMENT_TYPE]},
            )
        )
        for index, metric_id in enumerate(METRIC_IDS):
            is_focus = index < focus_count
            group = focus_groups[index % len(focus_groups)] if is_focus else None
            current_status = {
                "failure": "fail",
                "warning": "warn",
                "trend_degraded": "warn",
                "unjudgeable": "unable_to_judge",
                "needs_config": "pending_config",
            }.get(group, "normal")
            config_snapshot = {
                "name_zh": f"性能指标 {index:03d}",
                "name_en": f"Performance Metric {index:03d}",
                "role": "base",
                "is_percentage": index % 3 == 0,
                "raw_source_names": _alias_groups()[metric_id],
                "metric_group": f"GROUP-{index % 5}",
                "direction": "higher_better",
                "display_order": index,
                "daily_aggregation": "latest",
            }
            session.add(
                TaskKpiScopeItem(
                    task_id=TASK_ID,
                    network_element_type=NETWORK_ELEMENT_TYPE,
                    measurement_unit_id=MEASUREMENT_UNIT_ID,
                    metric_resource_id=metric_id,
                    metric_kind="base",
                    config_snapshot=config_snapshot,
                    scope_status="ready",
                )
            )
            if is_focus:
                session.add(
                    KpiTeamFocusItem(
                        network_element_type=NETWORK_ELEMENT_TYPE,
                        measurement_unit_id=MEASUREMENT_UNIT_ID,
                        metric_resource_id=metric_id,
                        added_by="perf-test",
                        added_at=FROZEN_AT,
                    )
                )
            session.add(
                TaskKpiMetricResultV6(
                    task_id=TASK_ID,
                    network_element_type=NETWORK_ELEMENT_TYPE,
                    measurement_unit_id=MEASUREMENT_UNIT_ID,
                    metric_resource_id=metric_id,
                    source_rule_code=SOURCE_RULE_CODE,
                    decision="pass" if group is None or group == "trend_degraded" else current_status,
                    special_state=None,
                    yesterday_trend="stable",
                    needs_attention_group=group,
                    today_value=50.0 + index,
                    yesterday_value=49.0 + index,
                    change=1.0,
                    unit="%" if index % 3 == 0 else "times",
                    importance="P1" if is_focus else "normal",
                    reason="191 万点性能测试结果",
                    effective_point_count=OBJECT_COUNT * POINT_COUNT,
                    result_payload={
                        "metric_role": "base",
                        "is_percentage": index % 3 == 0,
                        "evidence_available": True,
                        "current_status": current_status,
                        "trend_status": "stable",
                    },
                    result_fingerprint=hashlib.sha256(f"{TASK_ID}:{metric_id}".encode()).hexdigest(),
                    published_at=FROZEN_AT,
                )
            )
            for aggregate_date in (DATA_DATE - timedelta(days=1), DATA_DATE):
                session.add(
                    TaskKpiMetricDailyAggregateV6(
                        task_id=TASK_ID,
                        network_element_type=NETWORK_ELEMENT_TYPE,
                        source_rule_code=SOURCE_RULE_CODE,
                        measurement_unit_id=MEASUREMENT_UNIT_ID,
                        metric_resource_id=metric_id,
                        object_key="__all__",
                        period_minutes=1440,
                        data_date=aggregate_date,
                        raw_row_count=OBJECT_COUNT * 288,
                        point_count=OBJECT_COUNT * 288,
                        valid_count=OBJECT_COUNT * 288,
                        value_sum=(50.0 + index) * OBJECT_COUNT * 288,
                        value_min=50.0 + index,
                        value_max=50.0 + index,
                        value_latest=50.0 + index,
                        latest_point_order=datetime.combine(
                            aggregate_date,
                            datetime.min.time(),
                            tzinfo=UTC,
                        ).isoformat(),
                        source_files=[SOURCE_IDENTIFIER],
                        primary_source_file=SOURCE_IDENTIFIER,
                        created_at=FROZEN_AT,
                        updated_at=FROZEN_AT,
                    )
                )
        session.flush()
        _activate_generation(session, task_root, generation, frozen_at=FROZEN_AT)
        session.commit()


@pytest.fixture(scope="module")
def representative_runtime(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RepresentativeRuntime]:
    """只构造一次 191 万点隔离现场，测试结束后恢复全局运行目录。"""
    root = tmp_path_factory.mktemp("kpi-point-store-perf")
    previous_sqlite_path = settings.sqlite_path
    previous_output_dir = settings.output_dir
    settings.sqlite_path = root / "patrolx.db"
    settings.output_dir = root / "output"
    try:
        db_module.init_db()
        task_root = settings.output / TASK_ID
        csv_path = _write_representative_csv(task_root)
        generation = build_point_generation(
            task_root,
            task_id=TASK_ID,
            network_element_type=NETWORK_ELEMENT_TYPE,
            source_rule_code=SOURCE_RULE_CODE,
            rule_version="1.3.0",
            measurement_unit_id=MEASUREMENT_UNIT_ID,
            measurement_unit_name="191 万点性能测量单元",
            csv_files={SOURCE_IDENTIFIER: csv_path},
            alias_groups=_alias_groups(),
            generation_id="gen-kpi-perf-1912500",
            created_at=FROZEN_AT,
        )
        assert generation.point_count == EXPECTED_POINT_COUNT
        _seed_representative_database(generation, task_root)
        yield RepresentativeRuntime(
            root=root,
            task_id=TASK_ID,
            task_root=task_root,
            generation_id=generation.generation_id,
            measurement_unit_id=MEASUREMENT_UNIT_ID,
            metric_resource_id=METRIC_IDS[0],
        )
    finally:
        settings.sqlite_path = previous_sqlite_path
        settings.output_dir = previous_output_dir


def _point_table_rows(path: Path) -> int:
    """返回旧逐点表总行数；旧表不存在时结果必须为 0。"""
    with sqlite3.connect(path) as connection:
        names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN (?, ?)",
                LEGACY_TABLES,
            ).fetchall()
        }
        return sum(int(connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]) for name in names)


def _technical_sql_count(task_id: str, measurement_unit_id: str, metric_resource_id: str) -> int:
    client = TestClient(app)
    with _capture_sql() as statements:
        response = client.get(
            f"/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/technical-analysis"
        )
    assert response.status_code == 200, response.text
    return len(statements)


def test_representative_1912500_points_keep_core_queries_fast_and_scan_budget(
    representative_runtime: RepresentativeRuntime,
) -> None:
    """191 万点只落 Parquet；核心页面、证据预算和技术分析保持规模无关。"""
    with sqlite3.connect(settings.sqlite_path) as connection:
        tables = {
            str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
    assert not set(LEGACY_TABLES) & tables
    assert _point_table_rows(settings.sqlite_path) == 0

    client = TestClient(app)
    summary_started = time.perf_counter()
    summary_response = client.get(f"/api/v6/kpi/tasks/{representative_runtime.task_id}/summary")
    summary_elapsed = time.perf_counter() - summary_started
    assert summary_response.status_code == 200, summary_response.text
    assert summary_response.json()["counts"]["all_metric_count"] == METRIC_COUNT
    assert summary_elapsed < 2.0

    metrics_started = time.perf_counter()
    metrics_response = client.get(
        f"/api/v6/kpi/tasks/{representative_runtime.task_id}/metrics",
        params={"view": "all", "page_size": METRIC_COUNT},
    )
    metrics_elapsed = time.perf_counter() - metrics_started
    assert metrics_response.status_code == 200, metrics_response.text
    assert metrics_response.json()["total"] == METRIC_COUNT
    assert metrics_elapsed < 2.0

    evidence_started = time.perf_counter()
    evidence = read_generation_evidence(
        representative_runtime.task_root,
        representative_runtime.generation_id,
        measurement_unit_id=representative_runtime.measurement_unit_id,
        metric_resource_id=representative_runtime.metric_resource_id,
        data_date_from=DATA_DATE - timedelta(days=1),
        data_date_to=DATA_DATE,
        enforce_budget=True,
    )
    evidence_elapsed = time.perf_counter() - evidence_started
    assert len(evidence.points) == OBJECT_COUNT * POINT_COUNT
    assert evidence.stats.scanned_rows <= evidence.stats.required_rows * 1.10
    assert evidence_elapsed < 3.0

    streamed_count = sum(
        1
        for _ in iter_generation_points(
            representative_runtime.task_root,
            representative_runtime.generation_id,
        )
    )
    assert streamed_count == EXPECTED_POINT_COUNT

    for index in range(1, 3):
        completed_at = FROZEN_AT - timedelta(days=index)
        _seed_completed_history(
            task_id=f"KPI-PERF-HISTORY-{index:02d}",
            network_element_type=NETWORK_ELEMENT_TYPE,
            device_id="PERF-DEVICE-1912500",
            measurement_unit_id=representative_runtime.measurement_unit_id,
            metric_resource_id=representative_runtime.metric_resource_id,
            data_date=completed_at.date(),
            completed_at=completed_at,
            value=60.0 + index,
        )
    first_count = _technical_sql_count(
        representative_runtime.task_id,
        representative_runtime.measurement_unit_id,
        representative_runtime.metric_resource_id,
    )
    for index in range(3, 14):
        completed_at = FROZEN_AT - timedelta(days=index)
        _seed_completed_history(
            task_id=f"KPI-PERF-HISTORY-{index:02d}",
            network_element_type=NETWORK_ELEMENT_TYPE,
            device_id="PERF-DEVICE-1912500",
            measurement_unit_id=representative_runtime.measurement_unit_id,
            metric_resource_id=representative_runtime.metric_resource_id,
            data_date=completed_at.date(),
            completed_at=completed_at,
            value=60.0 + index,
        )
    final_count = _technical_sql_count(
        representative_runtime.task_id,
        representative_runtime.measurement_unit_id,
        representative_runtime.metric_resource_id,
    )
    assert final_count == first_count

    with _capture_sql() as technical_sql:
        technical_response = client.get(
            f"/api/v6/kpi/tasks/{representative_runtime.task_id}/metrics/"
            f"{representative_runtime.measurement_unit_id}/{representative_runtime.metric_resource_id}/technical-analysis"
        )
    assert technical_response.status_code == 200, technical_response.text
    assert _legacy_point_queries(technical_sql) == []
    assert technical_response.json()["point_data_available"] is True


def _insert_legacy_points(path: Path, row_count: int) -> None:
    """向旧 v6 逐点表写入代表性行，制造需要 VACUUM 回收的真实空间。"""
    statement = """
        INSERT INTO task_kpi_points_v6 (
            task_id,
            network_element_type,
            source_rule_code,
            measurement_unit_id,
            metric_resource_id,
            object_key,
            period_minutes,
            measured_at,
            value,
            source_file,
            line_number,
            point_fingerprint
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """

    def rows() -> Iterator[tuple[object, ...]]:
        for index in range(row_count):
            yield (
                TASK_ID,
                NETWORK_ELEMENT_TYPE,
                SOURCE_RULE_CODE,
                MEASUREMENT_UNIT_ID,
                METRIC_IDS[index % METRIC_COUNT],
                f"OBJ-{(index // POINT_COUNT) % OBJECT_COUNT:03d}",
                5,
                "2026-11-01 00:00:00",
                float(index % 10_000) / 100.0,
                SOURCE_IDENTIFIER,
                index,
                f"{index:064x}",
            )

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA temp_store=MEMORY")
        connection.executemany(statement, rows())
        connection.commit()


def _database_bytes(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return path.stat().st_size


def _freelist_count(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("PRAGMA freelist_count").fetchone()[0])


def test_representative_legacy_database_reclaims_space_and_preserves_ledgers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """代表性升级库删除旧逐点表后体积下降至少 70%，台账行与摘要完全不变。"""
    path = tmp_path / "representative-upgrade.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    _bootstrap_current_schema(path)
    _seed_inventory(path)
    _create_legacy_point_tables(path)
    _insert_legacy_points(path, EXPECTED_POINT_COUNT)

    before_bytes = _database_bytes(path)
    before_counts, before_digest = inventory_ledger_digest(path)
    assert sum(before_counts[table] for table in LEDGER_TABLES) > 0

    db_module.init_db()

    after_bytes = _database_bytes(path)
    after_counts, after_digest = inventory_ledger_digest(path)
    engine = db_module._create_sqlite_engine(path)
    try:
        table_names = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    assert not set(LEGACY_TABLES) & table_names
    assert after_bytes <= before_bytes * 0.30
    assert _freelist_count(path) == 0
    assert after_counts == before_counts
    assert after_digest == before_digest
