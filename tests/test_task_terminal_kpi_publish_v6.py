"""任务终态必须发布当前现场生成的 v6 KPI 工作台结果与点 generation。"""

from __future__ import annotations

import json
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.config import settings
from app.models.db import (
    KpiMeasurementBinding,
    KpiMeasurementResource,
    TaskKpiMetricDailyAggregateV6,
    TaskKpiMetricResultV6,
    TaskKpiPointFile,
    TaskKpiPointGeneration,
    session_factory,
)
from app.services import task_db
from tests.baseline_helpers import assign_rules_to_network_element
from tests.fixtures import make_real_package as fixture_module


def _seed_legacy_runtime_catalog(seed, now: datetime) -> None:
    """补齐当前巡检器仍读取的 v5 执行目录，日健康与终态发布继续使用 v6 配置。"""
    with zipfile.ZipFile(seed.package_path) as archive:
        manifest = json.loads(archive.read(fixture_module.KPI_V6_WORKBENCH_MANIFEST_PATH))
    metrics = manifest["metrics"]

    def base_source_name(raw_name: str) -> str:
        return raw_name.split("(", 1)[0].strip()

    with session_factory() as session:
        session.add(
            KpiMeasurementResource(
                resource_id=seed.measurement_unit_id,
                kind="mu",
                name_zh=seed.measurement_unit_id,
                name_en="Media and Data Channel Call Statistics",
                filename_fragment="Call_Media",
                enabled=True,
                display_order=0,
                source="preset",
                created_at=now,
                updated_at=now,
            )
        )
        for display_order, metric in enumerate(metrics, start=1):
            raw_source_names = [str(name) for name in metric["raw_source_names"]]
            metric_id = str(metric["metric_resource_id"])
            session.add(
                KpiMeasurementResource(
                    resource_id=metric_id,
                    kind="me",
                    name_zh=base_source_name(raw_source_names[0]),
                    name_en=raw_source_names[0],
                    enabled=True,
                    display_order=display_order,
                    metric_group=str(metric.get("metric_group") or ""),
                    direction=metric.get("direction"),
                    importance="P1" if bool(metric.get("team_focus")) else "normal",
                    warning_threshold=metric.get("warning_threshold"),
                    critical_threshold=metric.get("critical_threshold"),
                    source="preset",
                    created_at=now,
                    updated_at=now,
                )
            )
            for raw_source_name in raw_source_names:
                session.add(
                    KpiMeasurementBinding(
                        metric_resource_id=metric_id,
                        measurement_unit_id=seed.measurement_unit_id,
                        raw_source_name=raw_source_name,
                        base_source_name=base_source_name(raw_source_name),
                        display_unit="%" if bool(metric.get("is_percentage")) else "times",
                        status="confirmed",
                        enabled=True,
                        task_id=seed.task_id,
                        source_file=str(manifest["source_file"]),
                        created_at=now,
                        updated_at=now,
                    )
                )
        session.commit()


def _run_terminal_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seed,
    *,
    network_element_type: str = "UMF",
    task_id: str = "task-terminal-kpi-v6",
    assign_kpi_rule: bool = True,
):
    from app.cli import run_task

    output = tmp_path / f"terminal-output-{task_id}"
    uploads = tmp_path / f"terminal-uploads-{task_id}"
    output.mkdir()
    uploads.mkdir()
    monkeypatch.setattr(settings, "output_dir", output)
    monkeypatch.setattr(settings, "uploads_dir", uploads)
    monkeypatch.chdir(tmp_path)
    if assign_kpi_rule:
        assign_rules_to_network_element(["kpi.measurement_units"], network_element_type)
    _seed_legacy_runtime_catalog(seed, datetime(2026, 11, 5, 8, tzinfo=UTC))
    task = run_task(
        seed.package_path,
        task_id=task_id,
        customer={"product": network_element_type},
    )
    return task, output


def _active_generations(task_id: str) -> list[TaskKpiPointGeneration]:
    with session_factory() as session:
        return (
            session.query(TaskKpiPointGeneration)
            .filter(
                TaskKpiPointGeneration.task_id == task_id,
                TaskKpiPointGeneration.status == "active",
            )
            .order_by(TaskKpiPointGeneration.source_rule_code)
            .all()
        )


def _point_files(task_id: str) -> list[TaskKpiPointFile]:
    with session_factory() as session:
        return session.query(TaskKpiPointFile).filter(TaskKpiPointFile.task_id == task_id).all()


def _daily_aggregate_dates(task_id: str) -> set[object]:
    with session_factory() as session:
        rows = (
            session.query(TaskKpiMetricDailyAggregateV6.data_date)
            .filter(
                TaskKpiMetricDailyAggregateV6.task_id == task_id,
                TaskKpiMetricDailyAggregateV6.source_rule_code == "kpi.measurement_units",
            )
            .all()
        )
    return {row[0] for row in rows}


def test_completed_task_publishes_active_generation_and_daily_aggregates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    task, output = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    task_root = output / task.task_id

    assert task.status.value == "completed"
    assert len(task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF")) == 20

    active = _active_generations(task.task_id)
    assert len(active) == 1
    generation = active[0]
    assert generation.source_rule_code == "kpi.measurement_units"
    assert generation.point_count == 140
    assert generation.file_count > 0
    assert (task_root / generation.manifest_path).is_file()

    files = _point_files(task.task_id)
    assert len(files) == generation.file_count
    for point_file in files:
        path = task_root / point_file.relative_path
        assert path.is_file()
        assert path.stat().st_size == point_file.byte_count

    assert len(_daily_aggregate_dates(task.task_id)) == 7
    assert not hasattr(task_db, "list_kpi_points_v6")


def _copy_package_without_kpi(source: Path, destination: Path) -> Path:
    """保留固定夹具元数据，移除 PerfResult 归档以构造合法零点任务。"""
    with zipfile.ZipFile(source) as source_archive, zipfile.ZipFile(destination, "w") as target_archive:
        for info in source_archive.infolist():
            if info.filename.endswith("PerfResult_20261105000000.zip"):
                continue
            target_archive.writestr(info, source_archive.read(info))
    return destination


def test_zero_point_task_publishes_empty_active_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    package = _copy_package_without_kpi(
        kpi_v6_seed.umf.package_path,
        tmp_path / "KPI_V6_Workbench_20_Base_UMF_zero_points.zip",
    )
    task, output = _run_terminal_task(
        tmp_path,
        monkeypatch,
        replace(kpi_v6_seed.umf, package_path=package),
        task_id="task-terminal-kpi-v6-zero",
    )

    assert task.status.value == "completed"
    active = _active_generations(task.task_id)
    assert len(active) == 1
    generation = active[0]
    assert generation.source_rule_code == "kpi.measurement_units"
    assert generation.status == "active"
    assert generation.point_count == 0
    assert generation.file_count == 0
    metric_results = task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF")
    assert len(metric_results) == 20
    assert all(item["result_payload"]["evidence_available"] is True for item in metric_results)
    assert _point_files(task.task_id) == []
    assert (output / task.task_id / generation.manifest_path).is_file()

    rule_result = task_db.get_rule_result(task.task_id, "kpi.measurement_units")
    assert rule_result is not None
    assert rule_result.status.value == "skip"
    point_generation = rule_result.metadata["point_generation"]
    assert point_generation["generation_id"] == generation.generation_id
    assert point_generation["point_count"] == 0


def test_rule_rerun_generation_is_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    task, _ = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    main_active = _active_generations(task.task_id)
    assert len(main_active) == 1

    with session_factory() as session:
        session.add(
            TaskKpiPointGeneration(
                generation_id=f"{main_active[0].generation_id}-replay",
                task_id=task.task_id,
                network_element_type="UMF",
                source_rule_code="kpi.measurement_units_replay",
                owner_key=f"{task.task_id}:kpi.measurement_units_replay",
                rule_version="1.2.0",
                generation_seq=1,
                status="active",
                manifest_path="kpi/points/replay/manifest.json",
                manifest_digest="d" * 64,
                schema_version=1,
                file_count=0,
                point_count=0,
                byte_count=0,
                created_at=datetime.now(tz=UTC),
                validated_at=datetime.now(tz=UTC),
                activated_at=datetime.now(tz=UTC),
            )
        )
        session.commit()

    active = _active_generations(task.task_id)
    assert [item.source_rule_code for item in active] == [
        "kpi.measurement_units",
        "kpi.measurement_units_replay",
    ]
    assert _active_generations(task.task_id)[0].generation_id == main_active[0].generation_id


def test_zero_point_publish_creates_valid_empty_active_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    task, _ = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    with session_factory() as session:
        session.add(
            TaskKpiPointGeneration(
                generation_id="gen-empty-terminal",
                task_id=task.task_id,
                network_element_type="UMF",
                source_rule_code="kpi.measurement_units_evidence",
                owner_key=f"{task.task_id}:kpi.measurement_units_evidence",
                rule_version="1.2.0",
                generation_seq=1,
                status="active",
                manifest_path="kpi/points/empty/manifest.json",
                manifest_digest="0" * 64,
                schema_version=1,
                file_count=0,
                point_count=0,
                byte_count=0,
                created_at=datetime.now(tz=UTC),
                validated_at=datetime.now(tz=UTC),
                activated_at=datetime.now(tz=UTC),
            )
        )
        session.commit()

    active = [
        item for item in _active_generations(task.task_id) if item.source_rule_code == "kpi.measurement_units_evidence"
    ]
    assert len(active) == 1
    assert active[0].point_count == 0
    assert active[0].file_count == 0
    assert _point_files(task.task_id)


def test_removed_v5_mirror_does_not_block_v6_terminal_publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    assert not hasattr(task_db, "publish_kpi_from_scene")
    task, _ = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)

    assert task.status.value == "completed"
    assert len(task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF")) == 20


def test_v6_publish_failure_keeps_previous_active_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    from app.services import retention

    task, _ = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    before_active = _active_generations(task.task_id)
    assert before_active

    publish_calls: list[tuple[object, ...]] = []

    def fail_v6(*args, **kwargs):
        publish_calls.append(args)
        raise RuntimeError("v6 publish unavailable")

    retention_calls: list[dict[str, object]] = []
    monkeypatch.setattr(task_db, "publish_kpi_v6_snapshot", fail_v6)
    monkeypatch.setattr(retention, "cleanup_safely", lambda **kwargs: retention_calls.append(kwargs))
    task_service = pytest.importorskip("app.services.tasks").task_service
    task_service._publish_terminal(task)

    assert publish_calls
    assert retention_calls
    after_active = _active_generations(task.task_id)
    assert [item.generation_id for item in after_active] == [item.generation_id for item in before_active]


def test_task_service_terminal_publishes_active_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    from app.services.tasks import task_service

    task, _ = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    with session_factory() as session:
        session.query(TaskKpiMetricResultV6).filter(TaskKpiMetricResultV6.task_id == task.task_id).delete()
        session.query(TaskKpiPointFile).filter(TaskKpiPointFile.task_id == task.task_id).delete()
        session.query(TaskKpiPointGeneration).filter(TaskKpiPointGeneration.task_id == task.task_id).delete()
        session.commit()
    assert task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF") == []

    task_service._publish_terminal(task)

    assert len(task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF")) == 20
    assert _active_generations(task.task_id)


def test_repeated_terminal_publish_is_idempotent_for_active_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    from app.services.kpi_v6_terminal_publish import publish_kpi_v6_from_scene

    task, output = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    before = _active_generations(task.task_id)
    assert len(before) == 1

    assert publish_kpi_v6_from_scene(task, output=output) > 0
    assert publish_kpi_v6_from_scene(task, output=output) > 0

    after = _active_generations(task.task_id)
    assert [item.generation_id for item in after] == [item.generation_id for item in before]
    assert len(_point_files(task.task_id)) == after[0].file_count


def test_missing_csp_success_rate_source_publishes_null_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    task, _ = _run_terminal_task(
        tmp_path,
        monkeypatch,
        kpi_v6_seed.csp,
        network_element_type="CSP",
        task_id="task-terminal-kpi-v6-csp",
    )

    results = task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="CSP")
    success_rate = next(item for item in results if item["metric_resource_id"] == "ME_MEDIA_CREATION_SUCCESS_RATE")
    assert success_rate["today_value"] is None
    assert success_rate["yesterday_value"] is None
    assert success_rate["result_payload"]["metric_role"] == "base"
    assert success_rate["result_payload"]["formula"] is None


def test_terminal_publish_without_scope_is_a_safe_noop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    from app.models.db import TaskKpiScopeItem, TaskKpiScopeSnapshot
    from app.services.kpi_v6_terminal_publish import publish_kpi_v6_from_scene

    task, output = _run_terminal_task(tmp_path, monkeypatch, kpi_v6_seed.umf)
    with session_factory() as session:
        session.query(TaskKpiScopeItem).filter(TaskKpiScopeItem.task_id == task.task_id).delete()
        session.query(TaskKpiScopeSnapshot).filter(TaskKpiScopeSnapshot.task_id == task.task_id).delete()
        session.commit()

    assert publish_kpi_v6_from_scene(task, output=output) == 0
    assert len(task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF")) == 20


def test_terminal_publish_skips_kpi_rule_outside_frozen_rule_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kpi_v6_seed,
) -> None:
    from app.services.kpi_v6_terminal_publish import publish_kpi_v6_from_scene

    task, output = _run_terminal_task(
        tmp_path,
        monkeypatch,
        kpi_v6_seed.umf,
        task_id="task-terminal-kpi-v6-unassigned",
        assign_kpi_rule=False,
    )
    rule_snapshot = task_db.get_rule_scope_snapshot(task.task_id, network_element_type="UMF")
    kpi_snapshot = task_db.get_kpi_scope_snapshot(task.task_id, network_element_type="UMF")
    assert rule_snapshot is not None
    assert "kpi.measurement_units" not in {item.rule_code for item in rule_snapshot.items}
    assert kpi_snapshot is not None

    assert publish_kpi_v6_from_scene(task, output=output) == 0
    assert task_db.list_kpi_metric_results_v6(task.task_id, network_element_type="UMF") == []
    assert _active_generations(task.task_id) == []
