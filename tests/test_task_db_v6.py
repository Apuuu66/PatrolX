"""v6 任务快照、KPI 最终结果与日聚合持久化边界测试。"""

from __future__ import annotations

import inspect
from dataclasses import asdict, replace
from datetime import UTC, date, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.db import (
    Base,
    InventoryChangeAudit,
    InventoryDevice,
    InventoryObservation,
    InventoryParseResult,
    TaskKpiMetricDailyAggregateV6,
    TaskKpiMetricResultV6,
    TaskKpiPointFile,
    TaskKpiPointGeneration,
    TaskKpiPointGenerationLock,
    TaskKpiPointReadLease,
    TaskKpiScopeItem,
    TaskKpiScopeSnapshot,
    TaskRecord,
    TaskRuleResult,
    TaskRuleScopeItem,
    TaskRuleScopeSnapshot,
    session_factory,
)
from app.services import task_db
from tests.baseline_helpers import setup_env

NOW = datetime(2026, 11, 5, 8, tzinfo=UTC)
LATER = datetime(2026, 11, 5, 9, tzinfo=UTC)
TASK_ID = "task-v6-db"
NETWORK_TYPE = "UMF"
DATA_DATE = date(2026, 11, 5)


def _task_record(task_id: str = TASK_ID) -> None:
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="local",
                status="completed",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={"product": NETWORK_TYPE},
                package_kind="inspection",
                stats={},
                created_at=NOW,
            )
        )
        session.commit()


def _rule_snapshot(task_id: str = TASK_ID) -> task_db.RuleScopeSnapshotData:
    return task_db.RuleScopeSnapshotData(
        task_id=task_id,
        network_element_type=NETWORK_TYPE,
        assignment_revision=3,
        registry_fingerprint="a" * 64,
        trigger="api",
        source="task_service",
        frozen_at=NOW,
        snapshot_state="frozen",
        items=(
            task_db.RuleScopeItemData(
                rule_code="kpi.measurement_units",
                rule_version="1.0.0",
                category="kpi",
                priority=1,
                execution_order=10,
                assignment_snapshot={"network_element_types": [NETWORK_TYPE]},
            ),
        ),
    )


def _kpi_snapshot(task_id: str = TASK_ID) -> task_db.KpiScopeSnapshotData:
    return task_db.KpiScopeSnapshotData(
        task_id=task_id,
        network_element_type=NETWORK_TYPE,
        team_focus_revision=2,
        config_fingerprint="b" * 64,
        data_date=DATA_DATE,
        frozen_at=NOW,
        snapshot_payload={"enabled_measurement_unit_ids": ["MU-1"]},
        items=(
            task_db.KpiScopeItemData(
                measurement_unit_id="MU-1",
                metric_resource_id="ME-SUCCESS-RATE",
                metric_kind="base",
                config_snapshot={
                    "name_zh": "媒体资源创建成功率",
                    "role": "base",
                    "raw_source_names": [
                        "Media Resource Creation Success Rate(%)",
                        "Media Resource Creation Requests Success Rate(%)",
                    ],
                },
                scope_status="ready",
            ),
            task_db.KpiScopeItemData(
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
                metric_kind="base",
                config_snapshot={"name_zh": "其他指标", "role": "base"},
                scope_status="ready",
            ),
        ),
    )


def _result(
    *,
    task_id: str = TASK_ID,
    measurement_unit_id: str = "MU-1",
    metric_resource_id: str = "ME-SUCCESS-RATE",
    source_rule_code: str | None = "kpi.measurement_units",
    fingerprint: str = "c" * 64,
    value: float | None = 98.5,
    published_at: datetime = NOW,
) -> task_db.KpiMetricResultData:
    return task_db.KpiMetricResultData(
        task_id=task_id,
        network_element_type=NETWORK_TYPE,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        source_rule_code=source_rule_code,
        decision="pass",
        special_state=None,
        yesterday_trend="stable",
        needs_attention_group=None,
        today_value=value,
        yesterday_value=97.9,
        change=0.6,
        unit="%",
        importance="P1",
        reason="来源成功率正常",
        effective_point_count=4,
        result_payload={"metric_role": "base", "formula": None},
        result_fingerprint=fingerprint,
        published_at=published_at,
    )


def _aggregate(
    *,
    task_id: str = TASK_ID,
    source_rule_code: str = "kpi.measurement_units",
    measurement_unit_id: str = "MU-1",
    metric_resource_id: str = "ME-SUCCESS-RATE",
    object_key: str = "pod-a",
    period_minutes: int | None = 15,
    data_date: date = DATA_DATE,
    valid_count: int = 4,
    value_sum: float | None = 10.0,
    value_min: float | None = 1.0,
    value_max: float | None = 4.0,
    value_latest: float | None = 3.5,
    last_valid_at: datetime | None = NOW,
    created_at: datetime | None = NOW,
    updated_at: datetime | None = NOW,
) -> task_db.KpiDailyAggregateData:
    return task_db.KpiDailyAggregateData(
        task_id=task_id,
        network_element_type=NETWORK_TYPE,
        source_rule_code=source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
        data_date=data_date,
        raw_row_count=6,
        point_count=5,
        valid_count=valid_count,
        zero_value_count=1,
        empty_count=1,
        not_applicable_count=1,
        parse_error_count=1,
        non_finite_count=1,
        invalid_time_count=1,
        unreadable_count=1,
        has_unreadable=True,
        value_sum=value_sum,
        value_min=value_min,
        value_max=value_max,
        value_latest=value_latest,
        latest_point_order="2026-11-05T08:00:00+00:00",
        first_valid_at=NOW,
        last_valid_at=last_valid_at,
        numerator_sum=8.0,
        denominator_sum=10.0,
        numerator_count=4,
        denominator_count=4,
        paired_count=4,
        zero_denominator_count=1,
        both_zero_count=1,
        raw_value_sum=78.8,
        raw_value_weight_sum=1.0,
        raw_pair_count=4,
        source_files=("success.csv",),
        primary_source_file="success.csv",
        created_at=created_at,
        updated_at=updated_at,
    )


def _point_file(
    *,
    generation_id: str = "gen-point-0001",
    file_id: str | None = None,
    task_id: str = TASK_ID,
    source_rule_code: str = "kpi.measurement_units",
    measurement_unit_id: str = "MU-1",
    metric_resource_id: str = "ME-SUCCESS-RATE",
    data_date: date = DATA_DATE,
    relative_path: str | None = None,
    row_count: int = 2,
) -> task_db.KpiPointFileData:
    resolved_file_id = file_id or f"file-{generation_id}"
    return task_db.KpiPointFileData(
        file_id=resolved_file_id,
        generation_id=generation_id,
        task_id=task_id,
        network_element_type=NETWORK_TYPE,
        source_rule_code=source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        partition_key=f"{NETWORK_TYPE}/{source_rule_code}/{measurement_unit_id}/{metric_resource_id}/{data_date}",
        data_date=data_date,
        relative_path=relative_path or f"kpi/points/{generation_id}/{resolved_file_id}/part-00000.parquet",
        sha256="a" * 64,
        byte_count=256,
        row_count=row_count,
        row_group_count=1,
        min_measured_at=NOW,
        max_measured_at=LATER,
        min_object_key="pod-a",
        max_object_key="pod-a",
        created_at=NOW,
        purged_at=None,
    )


def _generation(
    *,
    generation_id: str = "gen-point-0001",
    task_id: str = TASK_ID,
    source_rule_code: str = "kpi.measurement_units",
    generation_seq: int = 1,
    manifest_digest: str = "d" * 64,
    files: tuple[task_db.KpiPointFileData, ...] | None = None,
    max_measured_at: datetime | None = LATER,
) -> task_db.KpiPointGenerationData:
    point_files = files if files is not None else (_point_file(generation_id=generation_id, task_id=task_id),)
    return task_db.KpiPointGenerationData(
        generation_id=generation_id,
        task_id=task_id,
        network_element_type=NETWORK_TYPE,
        source_rule_code=source_rule_code,
        owner_key=f"rule:{source_rule_code}",
        rule_version="1.0.0",
        generation_seq=generation_seq,
        status="validated",
        manifest_path=f"kpi/points/{generation_id}/manifest.json",
        manifest_digest=manifest_digest,
        schema_version=1,
        file_count=len(point_files),
        point_count=sum(point_file.row_count for point_file in point_files),
        byte_count=sum(point_file.byte_count for point_file in point_files),
        min_measured_at=(NOW if point_files else None),
        max_measured_at=(max_measured_at if point_files else None),
        failure_reason=None,
        files_purged_at=None,
        created_at=NOW,
        validated_at=NOW,
        activated_at=None,
        superseded_at=None,
        cleaned_at=None,
        files=point_files,
    )


def _setup_kpi_scope() -> task_db.InspectionTask:
    _task_record()
    task_db.save_task_scope_snapshots(rule_snapshot=_rule_snapshot(), kpi_snapshot=_kpi_snapshot())
    task = task_db.get_task(TASK_ID)
    assert task is not None
    return task


def _aggregate_count(task_id: str = TASK_ID) -> int:
    with session_factory() as session:
        return int(
            session.query(TaskKpiMetricDailyAggregateV6)
            .filter(TaskKpiMetricDailyAggregateV6.task_id == task_id)
            .count()
        )


def _result_count(task_id: str = TASK_ID) -> int:
    with session_factory() as session:
        return int(session.query(TaskKpiMetricResultV6).filter(TaskKpiMetricResultV6.task_id == task_id).count())


def test_daily_aggregate_batch_upsert_preserves_identity_and_null_period(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    _task_record()
    first = _aggregate()
    task_db.upsert_kpi_daily_aggregates_v6(TASK_ID, [first])
    null_period = _aggregate(period_minutes=None, value_sum=5.0, value_latest=2.0)
    task_db.upsert_kpi_daily_aggregates_v6(TASK_ID, [null_period])
    updated = replace(first, value_sum=20.0, valid_count=5, created_at=LATER, updated_at=LATER)
    task_db.upsert_kpi_daily_aggregates_v6(TASK_ID, [updated])

    rows = task_db.list_kpi_daily_aggregates_v6(TASK_ID, network_element_type=NETWORK_TYPE)
    by_period = {row["period_minutes"]: row for row in rows}
    assert set(by_period) == {15, None}
    assert by_period[15]["value_sum"] == 20.0
    assert by_period[15]["valid_count"] == 5
    assert by_period[15]["created_at"] == NOW
    assert by_period[15]["updated_at"] == LATER
    assert by_period[None]["value_sum"] == 5.0
    assert by_period[15]["source_files"] == ["success.csv"]


def test_daily_aggregate_queries_filter_scope_and_date(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    _task_record()
    rows = [
        _aggregate(),
        _aggregate(object_key="pod-b", data_date=date(2026, 11, 6), value_sum=12.0),
        _aggregate(
            source_rule_code="rule.other",
            measurement_unit_id="MU-2",
            metric_resource_id="ME-OTHER",
            data_date=DATA_DATE,
        ),
    ]
    task_db.upsert_kpi_daily_aggregates_v6(TASK_ID, rows)

    filtered = task_db.list_kpi_daily_aggregates_v6(
        TASK_ID,
        network_element_type=NETWORK_TYPE,
        source_rule_code="kpi.measurement_units",
        measurement_unit_id="MU-1",
        metric_resource_id="ME-SUCCESS-RATE",
        object_key="pod-b",
        period_minutes=15,
        start_date=date(2026, 11, 6),
        end_date=date(2026, 11, 6),
    )

    assert len(filtered) == 1
    assert filtered[0]["data_date"] == date(2026, 11, 6)
    assert filtered[0]["value_sum"] == 12.0
    assert filtered[0]["numerator_sum"] == 8.0
    assert filtered[0]["denominator_sum"] == 10.0
    assert filtered[0]["paired_count"] == 4
    assert filtered[0]["raw_value_sum"] == 78.8
    assert filtered[0]["raw_value_weight_sum"] == 1.0
    assert task_db.list_kpi_daily_aggregates_v6(TASK_ID, network_element_type="CSP") == []


def test_daily_aggregate_recomputes_latest_mean_sum_max_and_min(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    _task_record()
    task_db.upsert_kpi_daily_aggregates_v6(TASK_ID, [_aggregate()])
    identity = {
        "network_element_type": NETWORK_TYPE,
        "source_rule_code": "kpi.measurement_units",
        "measurement_unit_id": "MU-1",
        "metric_resource_id": "ME-SUCCESS-RATE",
        "object_key": "pod-a",
        "period_minutes": 15,
        "data_date": DATA_DATE,
    }

    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="latest", **identity) == 3.5
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="mean", **identity) == 2.5
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="sum", **identity) == 10.0
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="max", **identity) == 4.0
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="min", **identity) == 1.0

    empty_identity = {**identity, "object_key": "empty"}
    task_db.upsert_kpi_daily_aggregates_v6(
        TASK_ID,
        [
            _aggregate(
                object_key="empty",
                valid_count=0,
                value_sum=0.0,
                value_min=None,
                value_max=None,
                value_latest=None,
                last_valid_at=None,
            )
        ],
    )
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="mean", **empty_identity) is None
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="sum", **empty_identity) is None
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="latest", **empty_identity) is None
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="max", **empty_identity) is None
    assert task_db.get_kpi_daily_aggregate_value_v6(TASK_ID, aggregation="min", **empty_identity) is None


def test_active_generation_query_reads_only_sqlite_scope_and_allows_empty_files(
    tmp_path,
    monkeypatch,
) -> None:
    setup_env(tmp_path, monkeypatch)
    _setup_kpi_scope()
    first_file = _point_file(file_id="file-a")
    second_file = _point_file(file_id="file-b")
    generation = replace(
        _generation(files=(second_file, first_file)),
        status="active",
        activated_at=NOW,
    )
    superseded = replace(
        _generation(generation_id="gen-superseded", generation_seq=2),
        status="superseded",
        superseded_at=LATER,
    )
    empty_generation = replace(
        _generation(
            generation_id="gen-empty",
            source_rule_code="rule.empty",
            generation_seq=1,
            manifest_digest="e" * 64,
            files=(),
        ),
        status="active",
        activated_at=NOW,
    )
    with session_factory() as session:
        for item in (generation, superseded, empty_generation):
            payload = asdict(item)
            payload.pop("files")
            session.add(TaskKpiPointGeneration(**payload))
        for point_file in generation.files:
            session.add(TaskKpiPointFile(**asdict(point_file)))
        session.commit()

    def fail_filesystem_access(path):
        raise AssertionError(f"active generation query must not access filesystem: {path}")

    with monkeypatch.context() as patch:
        patch.setattr("pathlib.Path.exists", fail_filesystem_access)
        patch.setattr("pathlib.Path.stat", fail_filesystem_access)

        active = task_db.get_active_kpi_point_generation_v6(
            TASK_ID,
            network_element_type=NETWORK_TYPE,
            source_rule_code="kpi.measurement_units",
        )
        empty = task_db.get_active_kpi_point_generation_v6(
            TASK_ID,
            network_element_type=NETWORK_TYPE,
            source_rule_code="rule.empty",
        )
        missing = task_db.get_active_kpi_point_generation_v6(
            TASK_ID,
            network_element_type=NETWORK_TYPE,
            source_rule_code="rule.missing",
        )
        active_sources = task_db.list_active_kpi_point_source_rules_v6(
            TASK_ID,
            network_element_type=NETWORK_TYPE,
        )

    assert active is not None
    assert active.generation_id == generation.generation_id
    assert [item.file_id for item in active.files] == ["file-a", "file-b"]
    assert empty is not None and empty.files == ()
    assert missing is None
    assert active_sources == frozenset({"kpi.measurement_units", "rule.empty"})


def test_v6_publish_atomically_activates_generation_files_results_and_aggregates(
    tmp_path,
    monkeypatch,
) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    generation = _generation(max_measured_at=LATER)

    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result()],
        daily_aggregates=[_aggregate(last_valid_at=NOW)],
        point_generations=[generation],
    )

    active = task_db.get_active_kpi_point_generation_v6(
        TASK_ID,
        network_element_type=NETWORK_TYPE,
        source_rule_code="kpi.measurement_units",
    )
    assert active is not None
    assert active.status == "active"
    assert active.generation_id == generation.generation_id
    assert active.files == generation.files
    assert _result_count() == 1
    assert _aggregate_count() == 1
    with session_factory() as session:
        snapshot = session.get(TaskKpiScopeSnapshot, TASK_ID)
        assert snapshot is not None
        assert task_db._as_utc(snapshot.latest_measured_at) == LATER


def test_v6_incremental_publish_replaces_only_requested_generation_scope(
    tmp_path,
    monkeypatch,
) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    main = _generation(generation_id="gen-main", manifest_digest="1" * 64)
    other = _generation(
        generation_id="gen-other",
        source_rule_code="rule.other",
        manifest_digest="2" * 64,
        files=(
            _point_file(
                generation_id="gen-other",
                file_id="file-other",
                source_rule_code="rule.other",
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
            ),
        ),
    )
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[
            _result(fingerprint="1" * 64),
            _result(
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
                source_rule_code="rule.other",
                fingerprint="2" * 64,
            ),
        ],
        daily_aggregates=[
            _aggregate(),
            _aggregate(
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
                source_rule_code="rule.other",
            ),
        ],
        point_generations=[main, other],
    )
    replacement = _generation(
        generation_id="gen-main-v2",
        generation_seq=2,
        manifest_digest="3" * 64,
    )

    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result(fingerprint="3" * 64)],
        daily_aggregates=[_aggregate(value_sum=18.0)],
        point_generations=[replacement],
        replace_source_rule_codes={"kpi.measurement_units"},
    )

    main_active = task_db.get_active_kpi_point_generation_v6(
        TASK_ID,
        network_element_type=NETWORK_TYPE,
        source_rule_code="kpi.measurement_units",
    )
    other_active = task_db.get_active_kpi_point_generation_v6(
        TASK_ID,
        network_element_type=NETWORK_TYPE,
        source_rule_code="rule.other",
    )
    assert main_active is not None and main_active.generation_id == "gen-main-v2"
    assert other_active is not None and other_active.generation_id == "gen-other"


def test_v6_publish_reuses_active_generation_for_same_manifest_digest(
    tmp_path,
    monkeypatch,
) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    original = _generation(manifest_digest="4" * 64)
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result()],
        daily_aggregates=[_aggregate()],
        point_generations=[original],
    )
    duplicate = _generation(
        generation_id="gen-point-duplicate",
        generation_seq=2,
        manifest_digest=original.manifest_digest,
    )

    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result(fingerprint="9" * 64)],
        daily_aggregates=[_aggregate(value_sum=20.0)],
        point_generations=[duplicate],
        replace_source_rule_codes={"kpi.measurement_units"},
    )

    active = task_db.get_active_kpi_point_generation_v6(
        TASK_ID,
        network_element_type=NETWORK_TYPE,
        source_rule_code="kpi.measurement_units",
    )
    assert active is not None and active.generation_id == original.generation_id
    with session_factory() as session:
        assert session.get(TaskKpiPointGeneration, duplicate.generation_id) is None
        duplicate_file_count = (
            session.query(TaskKpiPointFile).filter(TaskKpiPointFile.generation_id == duplicate.generation_id).count()
        )
        assert duplicate_file_count == 0


def test_v6_publish_replaces_only_requested_source_rule_and_updates_latest(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    main = _generation(
        generation_id="gen-main",
        manifest_digest="1" * 64,
        max_measured_at=NOW,
    )
    other = _generation(
        generation_id="gen-other",
        source_rule_code="rule.other",
        manifest_digest="2" * 64,
        max_measured_at=LATER,
        files=(
            _point_file(
                generation_id="gen-other",
                file_id="file-other",
                source_rule_code="rule.other",
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
            ),
        ),
    )
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[
            _result(fingerprint="1" * 64, value=98.0),
            _result(
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
                source_rule_code="rule.other",
                fingerprint="2" * 64,
                value=7.0,
            ),
        ],
        daily_aggregates=[
            _aggregate(value_sum=10.0, last_valid_at=NOW),
            _aggregate(
                measurement_unit_id="MU-2",
                metric_resource_id="ME-OTHER",
                source_rule_code="rule.other",
                value_sum=7.0,
                last_valid_at=LATER,
            ),
        ],
        point_generations=[main, other],
    )

    replacement = _generation(
        generation_id="gen-main-v2",
        generation_seq=2,
        manifest_digest="3" * 64,
        max_measured_at=LATER,
    )
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result(fingerprint="3" * 64, value=99.0)],
        daily_aggregates=[_aggregate(value_sum=18.0, last_valid_at=LATER)],
        point_generations=[replacement],
        replace_source_rule_codes={"kpi.measurement_units"},
    )

    results = task_db.list_kpi_metric_results_v6(TASK_ID, network_element_type=NETWORK_TYPE)
    aggregates = task_db.list_kpi_daily_aggregates_v6(TASK_ID, network_element_type=NETWORK_TYPE)
    assert {(row["metric_resource_id"], row["today_value"]) for row in results} == {
        ("ME-SUCCESS-RATE", 99.0),
        ("ME-OTHER", 7.0),
    }
    assert {(row["source_rule_code"], row["value_sum"]) for row in aggregates} == {
        ("kpi.measurement_units", 18.0),
        ("rule.other", 7.0),
    }
    with session_factory() as session:
        snapshot = session.get(TaskKpiScopeSnapshot, TASK_ID)
        assert snapshot is not None
        assert task_db._as_utc(snapshot.latest_measured_at) == LATER


def test_v6_publish_rolls_back_results_aggregates_and_latest_on_constraint_error(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    original = _aggregate(value_sum=10.0, last_valid_at=NOW)
    original_generation = _generation(
        generation_id="gen-original",
        manifest_digest="6" * 64,
        max_measured_at=NOW,
    )
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result(value=98.5)],
        daily_aggregates=[original],
        point_generations=[original_generation],
    )

    duplicated_results = [
        _result(fingerprint="4" * 64, value=1.0),
        _result(fingerprint="5" * 64, value=2.0),
    ]
    candidate_generation = _generation(
        generation_id="gen-candidate",
        generation_seq=2,
        manifest_digest="7" * 64,
        max_measured_at=LATER,
    )
    with pytest.raises(IntegrityError):
        task_db.publish_kpi_v6_snapshot(
            task,
            metric_results=duplicated_results,
            daily_aggregates=[replace(original, value_sum=99.0, last_valid_at=LATER, updated_at=LATER)],
            point_generations=[candidate_generation],
        )

    results = task_db.list_kpi_metric_results_v6(TASK_ID, network_element_type=NETWORK_TYPE)
    aggregates = task_db.list_kpi_daily_aggregates_v6(TASK_ID, network_element_type=NETWORK_TYPE)
    assert [row["today_value"] for row in results] == [98.5]
    assert [row["value_sum"] for row in aggregates] == [10.0]
    assert aggregates[0]["last_valid_at"] == NOW
    active = task_db.get_active_kpi_point_generation_v6(
        TASK_ID,
        network_element_type=NETWORK_TYPE,
        source_rule_code="kpi.measurement_units",
    )
    assert active is not None and active.generation_id == original_generation.generation_id
    with session_factory() as session:
        assert session.get(TaskKpiPointGeneration, candidate_generation.generation_id) is None
        assert (
            session.query(TaskKpiPointFile)
            .filter(TaskKpiPointFile.generation_id == candidate_generation.generation_id)
            .count()
            == 0
        )
    with session_factory() as session:
        snapshot = session.get(TaskKpiScopeSnapshot, TASK_ID)
        assert snapshot is not None
        assert task_db._as_utc(snapshot.latest_measured_at) == NOW


@pytest.mark.parametrize("invalid_kind", ["result", "aggregate"])
def test_v6_publish_rejects_scope_mismatch_without_changing_existing_rows(
    tmp_path,
    monkeypatch,
    invalid_kind: str,
) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    task_db.publish_kpi_v6_snapshot(task, metric_results=[_result(value=98.5)], daily_aggregates=[_aggregate()])

    results = [_result(fingerprint="6" * 64, value=1.0)]
    aggregates = [_aggregate(value_sum=1.0)]
    if invalid_kind == "result":
        results = [_result(metric_resource_id="ME-NOT-IN-SCOPE", fingerprint="7" * 64, value=1.0)]
    else:
        aggregates = [
            _aggregate(
                metric_resource_id="ME-NOT-IN-SCOPE",
                value_sum=1.0,
            )
        ]

    with pytest.raises(task_db.KpiV6DataError) as exc_info:
        task_db.publish_kpi_v6_snapshot(task, metric_results=results, daily_aggregates=aggregates)

    expected_code = "kpi_result_scope_mismatch" if invalid_kind == "result" else "kpi_daily_aggregate_scope_mismatch"
    assert exc_info.value.code == expected_code
    assert _result_count() == 1
    assert _aggregate_count() == 1
    assert task_db.list_kpi_metric_results_v6(TASK_ID, network_element_type=NETWORK_TYPE)[0]["today_value"] == 98.5


def test_v6_publish_without_snapshot_requires_rebuild(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    _task_record()
    task = task_db.get_task(TASK_ID)
    assert task is not None

    with pytest.raises(task_db.KpiV6DataError) as exc_info:
        task_db.publish_kpi_v6_snapshot(task, metric_results=[], daily_aggregates=[])

    assert exc_info.value.code == "task_result_requires_rebuild"
    assert exc_info.value.status_code == 409


def test_workbench_latest_measured_at_only_reads_snapshot_when_requested(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    generation = _generation(max_measured_at=LATER)
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=[_result()],
        daily_aggregates=[_aggregate(last_valid_at=LATER)],
        point_generations=[generation],
    )

    without_latest = task_db.get_kpi_workbench_source_data(TASK_ID)
    with_latest = task_db.get_kpi_workbench_source_data(TASK_ID, include_latest_measured_at=True)

    assert without_latest is not None and without_latest.latest_measured_at is None
    assert with_latest is not None and with_latest.latest_measured_at == LATER


def test_delete_task_data_removes_derived_rows_but_preserves_inventory_ledgers(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task = _setup_kpi_scope()
    task_db.publish_snapshot(task, rule_results=[])
    with session_factory() as session:
        session.add(
            TaskKpiMetricResultV6(
                task_id=TASK_ID,
                network_element_type=NETWORK_TYPE,
                measurement_unit_id="MU-1",
                metric_resource_id="ME-SUCCESS-RATE",
                source_rule_code="kpi.measurement_units",
                decision="pass",
                special_state=None,
                yesterday_trend=None,
                needs_attention_group=None,
                today_value=98.5,
                yesterday_value=None,
                change=None,
                unit="%",
                importance="P1",
                reason="正常",
                effective_point_count=1,
                result_payload={},
                result_fingerprint="8" * 64,
                published_at=NOW,
            )
        )
        session.add(
            TaskKpiMetricDailyAggregateV6(
                task_id=TASK_ID,
                network_element_type=NETWORK_TYPE,
                source_rule_code="kpi.measurement_units",
                measurement_unit_id="MU-1",
                metric_resource_id="ME-SUCCESS-RATE",
                object_key="pod-a",
                period_minutes=15,
                data_date=DATA_DATE,
                raw_row_count=1,
                point_count=1,
                valid_count=1,
                value_sum=98.5,
                value_min=98.5,
                value_max=98.5,
                value_latest=98.5,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            TaskKpiPointGeneration(
                generation_id="gen-task-v6-db",
                task_id=TASK_ID,
                network_element_type=NETWORK_TYPE,
                source_rule_code="kpi.measurement_units",
                owner_key="rule:kpi.measurement_units",
                rule_version="1.0.0",
                generation_seq=1,
                status="active",
                manifest_path="kpi/points/gen-task-v6-db/manifest.json",
                manifest_digest="9" * 64,
                schema_version=1,
                created_at=NOW,
            )
        )
        session.add(
            TaskKpiPointFile(
                file_id="file-task-v6-db",
                generation_id="gen-task-v6-db",
                task_id=TASK_ID,
                network_element_type=NETWORK_TYPE,
                source_rule_code="kpi.measurement_units",
                measurement_unit_id="MU-1",
                metric_resource_id="ME-SUCCESS-RATE",
                partition_key="UMF/kpi.measurement_units/MU-1/ME-SUCCESS-RATE/2026-11-05",
                data_date=DATA_DATE,
                relative_path="kpi/points/gen-task-v6-db/part-0.parquet",
                sha256="a" * 64,
                byte_count=128,
                row_count=1,
                row_group_count=1,
                created_at=NOW,
            )
        )
        session.add(
            TaskKpiPointGenerationLock(
                scope_key="scope-task-v6-db",
                owner_token="owner",
                acquired_at=NOW,
                heartbeat_at=NOW,
                expires_at=LATER,
                task_id=TASK_ID,
                network_element_type=NETWORK_TYPE,
                source_rule_code="kpi.measurement_units",
            )
        )
        session.add(
            TaskKpiPointReadLease(
                lease_id="lease-task-v6-db",
                generation_id="gen-task-v6-db",
                task_id=TASK_ID,
                owner_token="reader",
                acquired_at=NOW,
                heartbeat_at=NOW,
                expires_at=LATER,
            )
        )
        session.add(
            InventoryDevice(
                device_id="device-v6-db",
                device_key="device-key",
                province="北京",
                current_device_name="设备 A",
                current_site_key="site-a",
                current_operator="移动",
                current_version_task_id=TASK_ID,
                first_seen_at=NOW,
                last_seen_at=NOW,
                latest_task_id=TASK_ID,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            InventoryObservation(
                observation_id="observation-v6-db",
                task_id=TASK_ID,
                device_id="device-v6-db",
                province="北京",
                operator="移动",
                site_key="site-a",
                observed_at=NOW,
                version_status="known",
                device_name="设备 A",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            InventoryParseResult(
                task_id=TASK_ID,
                package_kind="inspection",
                status="completed",
                parser_id="inventory",
                parser_version="1.0.0",
                site_status="ready",
                site_source="task",
                device_status="ready",
                version_status="known",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            InventoryChangeAudit(
                audit_id="audit-v6-db",
                task_id=TASK_ID,
                device_id="device-v6-db",
                action="observed",
                after_snapshot={},
                changed_at=NOW,
            )
        )
        session.commit()

    with session_factory() as session:
        task_db.delete_task_data(session, TASK_ID)
        session.commit()

    with session_factory() as session:
        assert session.get(TaskRecord, TASK_ID) is None
        assert session.get(TaskKpiScopeSnapshot, TASK_ID) is None
        assert session.get(TaskRuleScopeSnapshot, TASK_ID) is None
        assert session.query(TaskKpiScopeItem).filter(TaskKpiScopeItem.task_id == TASK_ID).count() == 0
        assert session.query(TaskRuleScopeItem).filter(TaskRuleScopeItem.task_id == TASK_ID).count() == 0
        assert session.query(TaskRuleResult).filter(TaskRuleResult.task_id == TASK_ID).count() == 0
        assert session.query(TaskKpiMetricResultV6).filter(TaskKpiMetricResultV6.task_id == TASK_ID).count() == 0
        assert (
            session.query(TaskKpiMetricDailyAggregateV6)
            .filter(TaskKpiMetricDailyAggregateV6.task_id == TASK_ID)
            .count()
            == 0
        )
        assert session.query(TaskKpiPointGeneration).filter(TaskKpiPointGeneration.task_id == TASK_ID).count() == 0
        assert session.query(TaskKpiPointFile).filter(TaskKpiPointFile.task_id == TASK_ID).count() == 0
        assert (
            session.query(TaskKpiPointGenerationLock).filter(TaskKpiPointGenerationLock.task_id == TASK_ID).count() == 0
        )
        assert session.query(TaskKpiPointReadLease).filter(TaskKpiPointReadLease.task_id == TASK_ID).count() == 0
        assert session.query(InventoryDevice).filter(InventoryDevice.latest_task_id == TASK_ID).count() == 1
        assert session.query(InventoryObservation).filter(InventoryObservation.task_id == TASK_ID).count() == 1
        assert session.query(InventoryParseResult).filter(InventoryParseResult.task_id == TASK_ID).count() == 1
        assert session.query(InventoryChangeAudit).filter(InventoryChangeAudit.task_id == TASK_ID).count() == 1


def test_inventory_task_ids_are_plain_strings_without_task_foreign_keys() -> None:
    columns = (
        InventoryDevice.__table__.c.current_version_task_id,
        InventoryDevice.__table__.c.latest_task_id,
        InventoryObservation.__table__.c.task_id,
        InventoryParseResult.__table__.c.task_id,
        InventoryChangeAudit.__table__.c.task_id,
    )
    assert all(not column.foreign_keys for column in columns)


def test_legacy_point_apis_tables_and_signatures_are_removed() -> None:
    legacy_names = (
        "KpiPointData",
        "_kpi_row_values",
        "_kpi_insert_batches",
        "list_kpi_points",
        "list_kpi_points_for_metric",
        "list_kpi_points_v6",
        "_read_kpi_index",
        "publish_kpi_from_scene",
    )
    assert all(not hasattr(task_db, name) for name in legacy_names)
    assert "task_kpi_points" not in Base.metadata.tables
    assert "task_kpi_points_v6" not in Base.metadata.tables
    assert "metric_points" not in inspect.signature(task_db.publish_kpi_v6_snapshot).parameters
    assert "daily_aggregates" in inspect.signature(task_db.publish_kpi_v6_snapshot).parameters
    assert "kpi_points" not in inspect.signature(task_db.publish_snapshot).parameters
    assert "include_kpi" not in inspect.signature(task_db.publish_from_scene).parameters
