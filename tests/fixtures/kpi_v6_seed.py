"""可复用的 v6 KPI 合成任务与数据库现场。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.services.kpi_point_store import PointGeneration, build_point_generation, iter_generation_points


@dataclass(frozen=True, slots=True)
class KpiV6TaskSeed:
    """一种网元类型的 v6 合成任务快照。"""

    task_id: str
    network_element_type: str
    package_path: Path
    measurement_unit_id: str
    metric_resource_ids: tuple[str, ...]
    team_focus_metric_resource_ids: tuple[str, ...]
    team_focus_revision: int
    stale_team_focus_revision: int
    config_fingerprint: str
    data_date: date


@dataclass(frozen=True, slots=True)
class KpiV6SeedState:
    """服务与 API 测试可直接复用的 v6 合成数据库状态。"""

    db_path: Path
    umf: KpiV6TaskSeed
    csp: KpiV6TaskSeed
    evidence_failure_metric_resource_id: str
    empty_evidence_metric_resource_id: str
    frozen_at: datetime
    point_task_roots: Mapping[str, Path]
    point_generations: Mapping[str, PointGeneration]
    point_generation_ids: Mapping[str, str]


SOURCE_FILE_NAME = "PerfResult_20261105000000.csv"
SOURCE_FILE = f"Performance Measurement Results/{SOURCE_FILE_NAME}"


def _metric_alias_groups(metrics: Sequence[Mapping[str, object]]) -> dict[str, list[str]]:
    """从合成 manifest 恢复点存储所需的指标别名映射。"""

    return {str(metric["metric_resource_id"]): [str(name) for name in metric["raw_source_names"]] for metric in metrics}


def _write_point_csv(
    root: Path,
    metrics: Sequence[Mapping[str, object]],
    alias_groups: Mapping[str, Sequence[str]],
    *,
    network_element_type: str,
    measurement_unit_name: str,
    zero_metric_id: str,
) -> Path:
    """生成固定 7 日、逐日多点、包含零值的多指标 CSV。"""

    columns = ["container", "测量开始时间", "测量结束时间", "周期(分钟)"]
    for metric in metrics:
        columns.extend(alias_groups[str(metric["metric_resource_id"])])
    lines = [io.StringIO(newline="")]
    writer = csv.writer(lines[0], lineterminator="\n")
    writer.writerow([f"设备类型：{network_element_type}"])
    writer.writerow([f"测量单元名称：{measurement_unit_name}"])
    writer.writerow(columns)
    for days_ago in range(6, -1, -1):
        measured_at = datetime(2026, 11, 5, 8, tzinfo=UTC) - timedelta(days=days_ago)
        measured_at_text = f"{measured_at.strftime('%Y-%m-%d %H:%M:%S')}+00:00"
        row = ["__all__", measured_at_text, measured_at_text, "1440"]
        for metric in metrics:
            metric_id = str(metric["metric_resource_id"])
            value = _metric_value(metric, None)
            if metric_id == zero_metric_id and days_ago == 3:
                value = 0.0
            aliases = alias_groups[metric_id]
            row.extend([("" if value is None else str(value)), *[""] * (len(aliases) - 1)])
        writer.writerow(row)
    path = root / "kpi" / SOURCE_FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(lines[0].getvalue(), encoding="utf-8-sig")
    return path


def _activate_generation(
    session: Any,
    task_root: Path,
    generation: PointGeneration,
    *,
    frozen_at: datetime,
    status: str = "active",
) -> Any:
    """把点存储 helper 生成的 generation 写入 SQLite 索引。"""

    from app.models.db import TaskKpiPointFile, TaskKpiPointGeneration

    row = TaskKpiPointGeneration(
        generation_id=generation.generation_id,
        task_id=generation.task_id,
        network_element_type=generation.network_element_type,
        source_rule_code=generation.source_rule_code,
        owner_key=f"{generation.task_id}:{generation.source_rule_code}",
        rule_version=generation.rule_version,
        generation_seq=1,
        status=status,
        manifest_path=generation.manifest_path,
        manifest_digest=generation.manifest_digest,
        schema_version=generation.schema_version,
        file_count=generation.file_count,
        point_count=generation.point_count,
        byte_count=generation.byte_count,
        min_measured_at=datetime.fromisoformat(generation.min_measured_at) if generation.min_measured_at else None,
        max_measured_at=datetime.fromisoformat(generation.max_measured_at) if generation.max_measured_at else None,
        created_at=datetime.fromisoformat(generation.created_at),
        validated_at=frozen_at,
        activated_at=frozen_at if status == "active" else None,
    )
    session.add(row)
    for point_file in generation.files:
        session.add(
            TaskKpiPointFile(
                file_id=point_file.file_id,
                generation_id=generation.generation_id,
                task_id=generation.task_id,
                network_element_type=generation.network_element_type,
                source_rule_code=generation.source_rule_code,
                measurement_unit_id=str(point_file.partition["measurement_unit_id"]),
                metric_resource_id=str(point_file.partition["metric_resource_id"]),
                partition_key="|".join(point_file.partition.values()),
                data_date=date.fromisoformat(point_file.partition["data_date"]),
                relative_path=point_file.relative_path,
                sha256=point_file.sha256,
                byte_count=point_file.byte_count,
                row_count=point_file.row_count,
                row_group_count=point_file.row_group_count,
                min_measured_at=(
                    datetime.fromisoformat(point_file.min_measured_at) if point_file.min_measured_at else None
                ),
                max_measured_at=(
                    datetime.fromisoformat(point_file.max_measured_at) if point_file.max_measured_at else None
                ),
                min_object_key=point_file.min_object_key,
                max_object_key=point_file.max_object_key,
                created_at=frozen_at,
            )
        )
    return row


def _seed_point_daily_aggregates(
    session: Any,
    task_root: Path,
    generation: PointGeneration,
    *,
    measurement_unit_id: str,
    frozen_at: datetime,
) -> None:
    """将 generation 中固定合成点固化为唯一点级统计日聚合行。"""

    from app.models.db import TaskKpiMetricDailyAggregateV6

    grouped: dict[tuple[str, date], dict[str, object]] = {}
    for point in iter_generation_points(task_root, generation.generation_id):
        key = (str(point["metric_resource_id"]), str(point["data_date"]))
        value = point.get("value")
        item = grouped.setdefault(
            key,
            {
                "raw_row_count": 0,
                "point_count": 0,
                "valid_count": 0,
                "zero_value_count": 0,
                "empty_count": 0,
                "value_sum": 0.0,
                "value_min": None,
                "value_max": None,
                "value_latest": None,
                "latest_point_order": None,
            },
        )
        item["raw_row_count"] = int(item["raw_row_count"]) + 1
        item["point_count"] = int(item["point_count"]) + 1
        if value is None:
            item["empty_count"] = int(item["empty_count"]) + 1
            continue
        numeric = float(value)
        item["valid_count"] = int(item["valid_count"]) + 1
        item["zero_value_count"] = int(item["zero_value_count"]) + (numeric == 0)
        item["value_sum"] = float(item["value_sum"]) + numeric
        item["value_min"] = numeric if item["value_min"] is None else min(float(item["value_min"]), numeric)
        item["value_max"] = numeric if item["value_max"] is None else max(float(item["value_max"]), numeric)
        item["value_latest"] = numeric
        item["latest_point_order"] = str(point["measured_at"])
    for (metric_id, data_date), item in sorted(grouped.items()):
        session.add(
            TaskKpiMetricDailyAggregateV6(
                task_id=generation.task_id,
                network_element_type=generation.network_element_type,
                source_rule_code=generation.source_rule_code,
                measurement_unit_id=measurement_unit_id,
                metric_resource_id=metric_id,
                object_key="__all__",
                period_minutes=1440,
                data_date=date.fromisoformat(data_date),
                source_files=[SOURCE_FILE],
                primary_source_file=SOURCE_FILE,
                created_at=frozen_at,
                updated_at=frozen_at,
                **item,
            )
        )


def _read_manifest(package: Path) -> dict[str, object]:
    from tests.fixtures import make_real_package as fixture_module

    with zipfile.ZipFile(package) as archive:
        payload = json.loads(archive.read(fixture_module.KPI_V6_WORKBENCH_MANIFEST_PATH))
    assert isinstance(payload, dict)
    return payload


def seed_kpi_v6_database(
    db_path: Path,
    *,
    seed_root: Path,
    task_output_root: Path,
) -> KpiV6SeedState:
    from app.models.db import (
        KpiTeamFocusItem,
        KpiTeamFocusRevision,
        KpiV6MeasurementBinding,
        KpiV6MeasurementResource,
        KpiV6MeasurementUnit,
        KpiV6MetricMaintenanceConfig,
        TaskKpiMetricResultV6,
        TaskKpiScopeItem,
        TaskKpiScopeSnapshot,
        TaskRecord,
        TaskRuleScopeItem,
        TaskRuleScopeSnapshot,
        session_factory,
    )
    from tests.fixtures import make_real_package as fixture_module

    frozen_at = datetime(2026, 11, 5, 8, 0, tzinfo=UTC)
    data_date = date(2026, 11, 5)
    task_specs = (
        ("KPI-V6-UMF-TASK", "UMF", 4),
        ("KPI-V6-CSP-TASK", "CSP", 7),
    )
    task_seeds: dict[str, KpiV6TaskSeed] = {}
    manifests: dict[str, dict[str, object]] = {}

    for task_id, network_element_type, revision in task_specs:
        package_path = fixture_module.build_kpi_v6_workbench_fixture(
            seed_root / network_element_type.lower(),
            network_element_type=network_element_type,
        )
        manifest = _read_manifest(package_path)
        metrics = manifest["metrics"]
        assert isinstance(metrics, list)
        measurement_unit_id = str(metrics[0]["measurement_unit_id"])
        metric_ids = tuple(str(item["metric_resource_id"]) for item in metrics)
        focus_metric_ids = tuple(str(item["metric_resource_id"]) for item in metrics if bool(item.get("team_focus")))
        task_seeds[network_element_type] = KpiV6TaskSeed(
            task_id=task_id,
            network_element_type=network_element_type,
            package_path=package_path,
            measurement_unit_id=measurement_unit_id,
            metric_resource_ids=metric_ids,
            team_focus_metric_resource_ids=focus_metric_ids,
            team_focus_revision=revision,
            stale_team_focus_revision=revision - 1,
            config_fingerprint=hashlib.sha256(f"{network_element_type}:{','.join(metric_ids)}".encode()).hexdigest(),
            data_date=data_date,
        )
        manifests[network_element_type] = manifest

    umf_manifest = manifests["UMF"]
    umf_metrics = umf_manifest["metrics"]
    assert isinstance(umf_metrics, list)
    empty_evidence_metric_id = "ME_AV_TERMINATION_UPDATE_REQUESTS"
    assert empty_evidence_metric_id in {str(item["metric_resource_id"]) for item in umf_metrics}
    evidence_failure_metric_id = next(
        str(item["metric_resource_id"])
        for item in umf_metrics
        if item.get("team_focus") and item.get("expected_needs_attention_group") == "unjudgeable"
    )

    point_task_roots: dict[str, Path] = {}
    point_generations: dict[str, PointGeneration] = {}
    point_generation_ids: dict[str, str] = {}
    for task_seed in task_seeds.values():
        metrics = manifests[task_seed.network_element_type]["metrics"]
        assert isinstance(metrics, list)
        alias_groups = _metric_alias_groups(metrics)
        task_root = task_output_root / task_seed.task_id
        csv_path = _write_point_csv(
            task_root,
            metrics,
            alias_groups,
            network_element_type=task_seed.network_element_type,
            measurement_unit_name="媒体与数据通道呼叫统计",
            zero_metric_id="ME_MEDIA_CREATION_REQUESTS",
        )
        main_generation = build_point_generation(
            task_root,
            task_id=task_seed.task_id,
            network_element_type=task_seed.network_element_type,
            source_rule_code="kpi.measurement_units",
            rule_version="1.2.0",
            measurement_unit_id=task_seed.measurement_unit_id,
            measurement_unit_name="媒体与数据通道呼叫统计",
            csv_files={SOURCE_FILE: csv_path},
            alias_groups=alias_groups,
            generation_id=f"gen-{task_seed.task_id.lower()}-main",
            created_at=frozen_at,
        )
        point_task_roots[task_seed.task_id] = task_root
        point_generation_ids[f"{task_seed.task_id}:main"] = main_generation.generation_id
        point_generations[main_generation.generation_id] = main_generation
        if task_seed.network_element_type == "UMF":
            empty_generation = build_point_generation(
                task_root,
                task_id=task_seed.task_id,
                network_element_type="UMF",
                source_rule_code="kpi.measurement_units_evidence",
                rule_version="1.2.0",
                measurement_unit_id=task_seed.measurement_unit_id,
                measurement_unit_name="媒体与数据通道呼叫统计",
                csv_files={},
                alias_groups={"ME_EVIDENCE_EMPTY": ["value"]},
                generation_id=f"gen-{task_seed.task_id.lower()}-empty",
                created_at=frozen_at,
            )
            point_generation_ids[f"{task_seed.task_id}:empty"] = empty_generation.generation_id
            point_generations[empty_generation.generation_id] = empty_generation

    with session_factory() as session:
        for task_seed in task_seeds.values():
            manifest = manifests[task_seed.network_element_type]
            metrics = manifest["metrics"]
            assert isinstance(metrics, list)
            session.add(
                TaskRecord(
                    task_id=task_seed.task_id,
                    name=f"{task_seed.network_element_type} v6 合成任务",
                    mode="online",
                    status="completed",
                    trigger="api",
                    package_file=task_seed.package_path.name,
                    customer={"product": task_seed.network_element_type},
                    package_kind="inspection",
                    rule_network_element_type=task_seed.network_element_type,
                    version="V6",
                    stats={},
                    created_at=frozen_at - timedelta(minutes=30),
                    completed_at=frozen_at,
                    last_run_at=frozen_at,
                    package_checksum=hashlib.sha256(task_seed.package_path.read_bytes()).hexdigest(),
                )
            )
            focus_revision = session.get(KpiTeamFocusRevision, task_seed.network_element_type)
            if focus_revision is None:
                focus_revision = KpiTeamFocusRevision(
                    network_element_type=task_seed.network_element_type,
                    revision=task_seed.team_focus_revision,
                    updated_at=frozen_at,
                )
                session.add(focus_revision)
            else:
                focus_revision.revision = task_seed.team_focus_revision
                focus_revision.updated_at = frozen_at

            session.add(
                KpiV6MeasurementUnit(
                    network_element_type=task_seed.network_element_type,
                    measurement_unit_id=task_seed.measurement_unit_id,
                    name_zh="媒体与数据通道呼叫统计",
                    name_en="Media and Data Channel Call Statistics",
                    inspection_enabled=True,
                    revision=2,
                    config_fingerprint=task_seed.config_fingerprint,
                    source="preset",
                    origin_task_id=task_seed.task_id,
                    created_at=frozen_at,
                    updated_at=frozen_at,
                )
            )
            session.add(
                TaskKpiScopeSnapshot(
                    task_id=task_seed.task_id,
                    network_element_type=task_seed.network_element_type,
                    team_focus_revision=task_seed.team_focus_revision,
                    config_fingerprint=task_seed.config_fingerprint,
                    data_date=task_seed.data_date,
                    frozen_at=frozen_at,
                    snapshot_payload={
                        "enabled_measurement_unit_ids": [task_seed.measurement_unit_id],
                        "metric_count": 20,
                        "team_focus_count": 10,
                    },
                )
            )
            session.add(
                TaskRuleScopeSnapshot(
                    task_id=task_seed.task_id,
                    network_element_type=task_seed.network_element_type,
                    assignment_revision=11,
                    registry_fingerprint="f" * 64,
                    trigger="api",
                    source="task_service",
                    frozen_at=frozen_at,
                    snapshot_state="frozen",
                )
            )
            session.add(
                TaskRuleScopeItem(
                    task_id=task_seed.task_id,
                    rule_code="kpi.measurement_units",
                    rule_version="1.2.0",
                    category="kpi",
                    priority=1,
                    execution_order=20,
                    assignment_snapshot={"network_element_types": [task_seed.network_element_type]},
                )
            )

            focus_ids = set(task_seed.team_focus_metric_resource_ids)
            for display_order, metric in enumerate(metrics):
                metric_id = str(metric["metric_resource_id"])
                raw_source_names = tuple(str(name) for name in metric["raw_source_names"])
                is_percentage = bool(metric.get("is_percentage", False))
                is_team_focus = metric_id in focus_ids
                config_snapshot = {
                    "name_zh": metric["name_zh"],
                    "name_en": raw_source_names[0],
                    "role": "base",
                    "is_percentage": is_percentage,
                    "raw_source_names": list(raw_source_names),
                    "metric_group": metric.get("metric_group"),
                    "direction": metric.get("direction"),
                    "warning_threshold": metric.get("warning_threshold"),
                    "critical_threshold": metric.get("critical_threshold"),
                    "display_order": display_order,
                }
                session.add(
                    KpiV6MeasurementResource(
                        network_element_type=task_seed.network_element_type,
                        resource_id=metric_id,
                        kind="me",
                        name_zh=str(metric["name_zh"]),
                        name_en=raw_source_names[0],
                        display_order=display_order,
                        metric_group=str(metric.get("metric_group") or ""),
                        direction=metric.get("direction"),
                        importance="P1" if is_team_focus else "normal",
                        warning_threshold=metric.get("warning_threshold"),
                        critical_threshold=metric.get("critical_threshold"),
                        source="preset",
                        origin_task_id=task_seed.task_id,
                        legacy_source_key=f"{task_seed.network_element_type}:{metric_id}",
                        created_at=frozen_at,
                        updated_at=frozen_at,
                    )
                )
                session.add(
                    KpiV6MetricMaintenanceConfig(
                        network_element_type=task_seed.network_element_type,
                        measurement_unit_id=task_seed.measurement_unit_id,
                        metric_resource_id=metric_id,
                        role="base",
                        direction=metric.get("direction"),
                        warning_threshold=metric.get("warning_threshold"),
                        critical_threshold=metric.get("critical_threshold"),
                        daily_aggregation="latest",
                        is_percentage=is_percentage,
                        zero_semantics="unknown",
                        consistency_tolerance=0.2,
                        object_match_mode="exact",
                        legacy_source_key=f"{task_seed.network_element_type}:maintenance:{metric_id}",
                        created_at=frozen_at,
                        updated_at=frozen_at,
                    )
                )
                for raw_source_name in raw_source_names:
                    session.add(
                        KpiV6MeasurementBinding(
                            network_element_type=task_seed.network_element_type,
                            measurement_unit_id=task_seed.measurement_unit_id,
                            raw_source_name=raw_source_name,
                            base_source_name=raw_source_name,
                            metric_resource_id=metric_id,
                            display_unit="%" if is_percentage else "times",
                            binding_state="confirmed",
                            source_file="PerfResult_20261105000000.zip",
                            origin_task_id=task_seed.task_id,
                            revision=1,
                            legacy_source_key=(
                                f"{task_seed.network_element_type}:binding:{metric_id}:{raw_source_name}"
                            ),
                            created_at=frozen_at,
                            updated_at=frozen_at,
                        )
                    )
                if is_team_focus:
                    session.add(
                        KpiTeamFocusItem(
                            network_element_type=task_seed.network_element_type,
                            measurement_unit_id=task_seed.measurement_unit_id,
                            metric_resource_id=metric_id,
                            added_by="synthetic-fixture",
                            added_at=frozen_at,
                        )
                    )
                session.add(
                    TaskKpiScopeItem(
                        task_id=task_seed.task_id,
                        network_element_type=task_seed.network_element_type,
                        measurement_unit_id=task_seed.measurement_unit_id,
                        metric_resource_id=metric_id,
                        metric_kind="base",
                        config_snapshot=config_snapshot,
                        scope_status="ready",
                    )
                )

                attention_group = (
                    str(metric["expected_needs_attention_group"])
                    if is_team_focus and metric.get("expected_needs_attention_group")
                    else None
                )
                is_evidence_failure = (
                    task_seed.network_element_type == "UMF" and metric_id == evidence_failure_metric_id
                )
                decision, special_state, yesterday_trend = _metric_state(attention_group)
                today_value = _metric_value(metric, attention_group)
                yesterday_value = _metric_yesterday_value(metric, today_value)
                result_payload = {
                    "metric_role": "base",
                    "is_percentage": is_percentage,
                    "evidence_available": not is_evidence_failure,
                    "missing_reason": "合成证据不可读" if is_evidence_failure else None,
                    "raw_source_names": list(raw_source_names),
                    "source_file": "PerfResult_20261105000000.zip",
                    "threshold_source": "custom" if metric.get("warning_threshold") is not None else "missing",
                    "current_status": _current_status(attention_group),
                    "trend_status": _trend_status(attention_group),
                    "configuration_state": "incomplete" if attention_group == "needs_config" else "ready",
                }
                result_source_rule_code = "kpi.measurement_units"
                if task_seed.network_element_type == "UMF" and metric_id == evidence_failure_metric_id:
                    result_source_rule_code = "kpi.evidence_missing"
                elif task_seed.network_element_type == "UMF" and metric_id == empty_evidence_metric_id:
                    result_source_rule_code = "kpi.measurement_units_evidence"
                session.add(
                    TaskKpiMetricResultV6(
                        task_id=task_seed.task_id,
                        network_element_type=task_seed.network_element_type,
                        measurement_unit_id=task_seed.measurement_unit_id,
                        metric_resource_id=metric_id,
                        source_rule_code=result_source_rule_code,
                        decision=decision,
                        special_state=special_state,
                        yesterday_trend=yesterday_trend,
                        needs_attention_group=attention_group,
                        today_value=None if is_evidence_failure else today_value,
                        yesterday_value=yesterday_value,
                        change=(
                            round(float(today_value) - float(yesterday_value), 6)
                            if today_value is not None and yesterday_value is not None and not is_evidence_failure
                            else None
                        ),
                        unit="%" if is_percentage else "times",
                        importance="P1" if is_team_focus else "normal",
                        reason=("合成证据不可读" if is_evidence_failure else _reason(attention_group)),
                        effective_point_count=0 if is_evidence_failure else 7,
                        result_payload=result_payload,
                        result_fingerprint=hashlib.sha256(f"{task_seed.task_id}:{metric_id}".encode()).hexdigest(),
                        published_at=frozen_at,
                    )
                )
                if is_evidence_failure:
                    continue
            for generation in point_generations.values():
                if generation.task_id != task_seed.task_id:
                    continue
                _activate_generation(session, point_task_roots[task_seed.task_id], generation, frozen_at=frozen_at)
                if generation.source_rule_code == "kpi.measurement_units":
                    _seed_point_daily_aggregates(
                        session,
                        point_task_roots[task_seed.task_id],
                        generation,
                        measurement_unit_id=task_seed.measurement_unit_id,
                        frozen_at=frozen_at,
                    )
        session.commit()

    return KpiV6SeedState(
        db_path=db_path,
        umf=task_seeds["UMF"],
        csp=task_seeds["CSP"],
        evidence_failure_metric_resource_id=evidence_failure_metric_id,
        empty_evidence_metric_resource_id=empty_evidence_metric_id,
        frozen_at=frozen_at,
        point_task_roots=point_task_roots,
        point_generations=point_generations,
        point_generation_ids=point_generation_ids,
    )


def clone_kpi_v6_seed(golden: KpiV6SeedState, destination_root: Path) -> KpiV6SeedState:
    """复制完整 golden 现场并重映射公开路径，确保每个用例可独立读写。"""

    source_root = golden.db_path.parent
    destination_root = destination_root.resolve()
    if destination_root.exists():
        raise FileExistsError(f"目标 golden 副本已存在: {destination_root}")

    def remap(path: Path) -> Path:
        try:
            relative = path.relative_to(source_root)
        except ValueError as exc:
            raise ValueError(f"golden 路径不在快照根目录内: {path}") from exc
        return destination_root / relative

    shutil.copytree(source_root, destination_root)
    return KpiV6SeedState(
        db_path=remap(golden.db_path),
        umf=replace(golden.umf, package_path=remap(golden.umf.package_path)),
        csp=replace(golden.csp, package_path=remap(golden.csp.package_path)),
        evidence_failure_metric_resource_id=golden.evidence_failure_metric_resource_id,
        empty_evidence_metric_resource_id=golden.empty_evidence_metric_resource_id,
        frozen_at=golden.frozen_at,
        point_task_roots={task_id: remap(path) for task_id, path in golden.point_task_roots.items()},
        point_generations=golden.point_generations,
        point_generation_ids=golden.point_generation_ids,
    )


def _metric_state(group: str | None) -> tuple[str, str | None, str]:
    if group == "failure":
        return "fail", None, "worsened"
    if group == "warning":
        return "warn", None, "observe"
    if group == "trend_degraded":
        return "pass", None, "worsened"
    if group == "unjudgeable":
        return "error", "no_data", "no_baseline"
    if group == "needs_config":
        return "skip", None, "no_baseline"
    return "pass", None, "stable"


def _current_status(group: str | None) -> str:
    return {
        "failure": "fail",
        "warning": "warn",
        "trend_degraded": "normal",
        "unjudgeable": "unable_to_judge",
        "needs_config": "pending_config",
    }.get(group, "normal")


def _trend_status(group: str | None) -> str:
    return {
        "trend_degraded": "worsened",
        "warning": "observe",
        "unjudgeable": "no_baseline",
        "needs_config": "no_baseline",
    }.get(group, "stable")


def _reason(group: str | None) -> str:
    return {
        "failure": "超过严重阈值",
        "warning": "接近告警阈值",
        "trend_degraded": "较昨日恶化",
        "unjudgeable": "缺少可判定数据",
        "needs_config": "阈值尚未配置",
    }.get(group, "表现稳定")


def _metric_value(metric: dict[str, object], group: str | None) -> float | None:
    if group == "unjudgeable":
        return None
    if group == "needs_config":
        return 12.0
    if metric.get("metric_resource_id") == "ME_MEDIA_CREATION_SUCCESS_RATE":
        return 63.7
    warning = metric.get("warning_threshold")
    critical = metric.get("critical_threshold")
    if isinstance(critical, (int, float)):
        return float(critical)
    if isinstance(warning, (int, float)):
        return float(warning) - 1.0
    return 64.5


def _metric_yesterday_value(metric: dict[str, object], today_value: float | None) -> float | None:
    if metric.get("metric_resource_id") == "ME_MEDIA_CREATION_SUCCESS_RATE":
        return 75.0
    return today_value
