"""KPI v7 限域发现：只登记已选中 CSV 中出现的未知对象、指标和绑定候选。

discovery 只消费 parser 的 ``ParsedTask``，不接触任务 manifest、catalog 或
范围外文件；未知测量单元只记冲突，不写入配置。confirmed 绑定及其身份永
不被候选覆盖。新发现的 CPU 指标身份同时创建 ``no_baseline`` 基线身份。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import (
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
)
from app.services.kpi_v7.config_snapshot import FIXED_UNIT_IDS, validate_config_snapshot
from app.services.kpi_v7.parser import ParsedTask

_METADATA_COLUMNS: frozenset[str] = frozenset(
    {
        "Namespace",
        "Pod Name",
        "Container Name",
        "StarTime",
        "EndTime",
        "Period(Minute)",
        "Reliability",
        "Cause",
    }
)
_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_SELECTED_CSV_NAME = re.compile(
    r"^(?:[^_/]+_)?(?P<unit>pod_metric_unit|container_metric_unit|call_session_api_statistics)_(?P<period>\d+)_(?P<volume>0)_\d{12}\.csv$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DiscoveryConflict:
    """发现阶段的稳定冲突记录；不写入配置资产。"""

    relative_path: str
    measurement_unit_id: str
    reason: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    """任务发现结果；只包含本次新建的候选与冲突。"""

    objects_created: tuple[str, ...] = ()
    metrics_created: tuple[str, ...] = ()
    bindings_created: tuple[str, ...] = ()
    baselines_created: tuple[str, ...] = ()
    conflicts: tuple[DiscoveryConflict, ...] = ()

    @property
    def has_conflicts(self) -> bool:
        return bool(self.conflicts)


def normalize_source_column(value: str) -> str:
    """规范化来源列名，用于同一指标的冲突检测。"""

    text = unicodedata.normalize("NFKC", value).strip().lower()
    return _NON_ALNUM.sub("_", text).strip("_")


def metric_definition_id_for(source_column: str) -> str:
    digest = hashlib.sha256(f"kpi-v7-metric:{normalize_source_column(source_column)}".encode()).hexdigest()
    return f"metric_{digest[:24]}"


def _metric_behavior(source_column: str) -> str:
    lowered = source_column.lower()
    if "cpu" in lowered:
        return "cpu_guard"
    if "success rate" in lowered or "成功率" in source_column:
        return "success_rate"
    if "failure count" in lowered or "失败" in source_column:
        return "failure_count"
    if "memory" in lowered or "内存" in source_column:
        return "memory_guard"
    return "display_only"


def _metric_unit_code(source_column: str) -> str:
    if "%" in source_column:
        return "percent"
    lowered = source_column.lower()
    if "count" in lowered or "次数" in source_column:
        return "count"
    if "byte" in lowered:
        return "bytes"
    return "unknown"


def _display_name(unit_id: str, namespace: str, pod: str, container: str) -> str:
    if unit_id == "container_metric_unit" and container:
        return f"{pod}/{container}" if pod else container
    return pod or namespace or "未命名对象"


def _binding_patterns(unit_id: str, period_minutes: int | None) -> list[str]:
    period = period_minutes if period_minutes is not None else r"\d+"
    return [rf"(?i)kpi/(?:[^/]+_)?{unit_id}_{period}_0_\d{{12}}\.csv"]


def _snapshot_identities(snapshot: dict[str, Any]) -> tuple[set[tuple[str, str]], set[tuple[str, str, str]]]:
    objects: set[tuple[str, str]] = set()
    bindings: set[tuple[str, str, str]] = set()
    for unit in snapshot.get("measurement_units", []):
        unit_id = str(unit["measurement_unit_id"])
        for obj in unit.get("objects", []):
            objects.add((unit_id, str(obj["object_key"])))
        for binding in unit.get("bindings", []):
            source_column = str(binding.get("source_column", ""))
            bindings.add((unit_id, str(binding["object_key"]), normalize_source_column(source_column)))
    return objects, bindings


def _existing_metric_ids(session: Session) -> set[str]:
    return set(session.scalars(select(KpiV7MetricDefinition.metric_definition_id)))


def _existing_binding_identities(session: Session) -> set[tuple[str, str, str]]:
    rows = session.execute(
        select(
            KpiV7MeasurementBinding.measurement_unit_id,
            KpiV7MeasurementBinding.object_key,
            KpiV7MeasurementBinding.source_column_key,
        )
    )
    return {(str(unit), str(key), normalize_source_column(str(column))) for unit, key, column in rows}


def _existing_baseline_identities(session: Session) -> set[tuple[str, str, str, str]]:
    rows = session.execute(
        select(
            KpiV7Baseline.version_key,
            KpiV7Baseline.measurement_unit_id,
            KpiV7Baseline.object_key,
            KpiV7Baseline.metric_definition_id,
        )
    )
    return {(str(version), str(unit), str(key), str(metric)) for version, unit, key, metric in rows}


def discover_task_candidates(
    session: Session,
    *,
    task_id: str,
    snapshot: dict[str, Any],
    parsed: ParsedTask,
    version_key: str | None = None,
) -> DiscoveryResult:
    """只扫描 ``parsed.files`` 中的已选中文件并登记候选；不提交事务。"""

    validate_config_snapshot(snapshot)
    now = datetime.now(UTC)
    normalized_version = (version_key or "").strip() or "UNVERSIONED"
    _, snapshot_bindings = _snapshot_identities(snapshot)
    existing_metrics = _existing_metric_ids(session)
    existing_bindings = _existing_binding_identities(session)
    existing_baselines = _existing_baseline_identities(session)

    objects_created: list[str] = []
    metrics_created: list[str] = []
    bindings_created: list[str] = []
    baselines_created: list[str] = []
    conflicts: list[DiscoveryConflict] = []
    seen_objects: set[tuple[str, str]] = set()
    seen_bindings: set[tuple[str, str, str]] = set()

    for file in parsed.files:
        unit_id = file.measurement_unit_id
        if unit_id not in FIXED_UNIT_IDS:
            conflicts.append(
                DiscoveryConflict(
                    relative_path=file.relative_path,
                    measurement_unit_id=unit_id,
                    reason="unknown_measurement_unit",
                )
            )
            continue
        matched_name = _SELECTED_CSV_NAME.fullmatch(PurePosixPath(file.relative_path).name)
        if matched_name is None or matched_name.group("unit").lower() != unit_id:
            conflicts.append(
                DiscoveryConflict(
                    relative_path=file.relative_path,
                    measurement_unit_id=unit_id,
                    reason="out_of_scope_csv",
                )
            )
            continue

        for row in file.rows:
            object_key = row.object_key
            identity = (unit_id, object_key)
            if identity not in seen_objects:
                seen_objects.add(identity)
                exists = session.get(
                    KpiV7MeasurementObject,
                    {"measurement_unit_id": unit_id, "object_key": object_key},
                )
                if exists is None:
                    session.add(
                        KpiV7MeasurementObject(
                            measurement_unit_id=unit_id,
                            object_key=object_key,
                            display_name=_display_name(unit_id, row.namespace, row.pod_name, row.container_name),
                            source="discovered",
                            origin_task_id=task_id,
                            origin_file=file.relative_path,
                            last_seen_at=now,
                            revision=0,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    session.flush()
                    objects_created.append(f"{unit_id}/{object_key}")

            for column in file.columns:
                if column in _METADATA_COLUMNS:
                    continue
                raw_value = row.value(column)
                if raw_value is None:
                    continue
                binding_identity = (unit_id, object_key, normalize_source_column(column))
                if binding_identity in snapshot_bindings:
                    continue
                if binding_identity in existing_bindings or binding_identity in seen_bindings:
                    continue

                metric_definition_id = metric_definition_id_for(column)
                if metric_definition_id not in existing_metrics:
                    session.add(
                        KpiV7MetricDefinition(
                            metric_definition_id=metric_definition_id,
                            metric_id=column,
                            name_zh=column,
                            name_en=column,
                            unit_code=_metric_unit_code(column),
                            display_unit="%" if "%" in column else None,
                            primary_behavior=_metric_behavior(column),
                            lifecycle_state="pending",
                            source="discovered",
                            origin_task_id=task_id,
                            origin_file=file.relative_path,
                            revision=0,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    session.flush()
                    existing_metrics.add(metric_definition_id)
                    metrics_created.append(metric_definition_id)

                binding_id = (
                    "binding_"
                    + hashlib.sha256(
                        f"{unit_id}\0{object_key}\0{metric_definition_id}\0discovery".encode()
                    ).hexdigest()[:24]
                )
                session.add(
                    KpiV7MeasurementBinding(
                        binding_id=binding_id,
                        measurement_unit_id=unit_id,
                        object_key=object_key,
                        metric_definition_id=metric_definition_id,
                        source_column=column,
                        source_column_key=normalize_source_column(column),
                        source_path_patterns=_binding_patterns(unit_id, file.period_minutes),
                        state="candidate",
                        source="discovered",
                        origin_task_id=task_id,
                        origin_file=file.relative_path,
                        last_seen_at=now,
                        revision=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.flush()
                existing_bindings.add(binding_identity)
                seen_bindings.add(binding_identity)
                bindings_created.append(binding_id)

                if _metric_behavior(column) == "cpu_guard":
                    baseline_identity = (normalized_version, unit_id, object_key, metric_definition_id)
                    if baseline_identity not in existing_baselines:
                        session.add(
                            KpiV7Baseline(
                                baseline_id="baseline_"
                                + hashlib.sha256(
                                    f"{normalized_version}\0{unit_id}\0{object_key}\0{metric_definition_id}".encode()
                                ).hexdigest()[:24],
                                version_key=normalized_version,
                                measurement_unit_id=unit_id,
                                object_key=object_key,
                                metric_definition_id=metric_definition_id,
                                baseline_value=None,
                                state="no_baseline",
                                source="discovered",
                                origin_task_id=task_id,
                                origin_file=file.relative_path,
                                last_source_task_id=task_id,
                                revision=0,
                                created_at=now,
                                updated_at=now,
                            )
                        )
                        session.flush()
                        existing_baselines.add(baseline_identity)
                        baselines_created.append(f"{unit_id}/{object_key}/{metric_definition_id}")

    return DiscoveryResult(
        objects_created=tuple(objects_created),
        metrics_created=tuple(metrics_created),
        bindings_created=tuple(bindings_created),
        baselines_created=tuple(baselines_created),
        conflicts=tuple(conflicts),
    )


__all__ = [
    "DiscoveryConflict",
    "DiscoveryResult",
    "discover_task_candidates",
    "metric_definition_id_for",
    "normalize_source_column",
]
