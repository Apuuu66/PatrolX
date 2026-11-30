"""为 v7 E2E 真实上传 smoke 预置 KPI 配置与规则归属。

T004A2 只负责测试夹具准备，不修改应用启动脚本或公共 launcher。脚本读取
合成包内的 ``KPI/v7-fixture-manifest.json``，按稳定 ID 幂等写入测量对象、
指标定义、已确认绑定、基线和规则归属；上传、执行与发布仍走真实链路。

其中 ``physical_memory_usage`` 显式映射为 ``memory_guard``，让代表性内存趋势
场景在结果页可见；其余行为沿用 fixture 声明。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FIXTURE_MANIFEST_PATH = "KPI/v7-fixture-manifest.json"
RULE_CODE = "kpi.measurement_units"
NETWORK_ELEMENT_TYPE = "UMF"
MEMORY_TREND_METRIC = "physical_memory_usage"

_METRIC_BEHAVIORS: dict[str, str] = {
    "cpu_max_usage": "cpu_guard",
    "success_rate": "success_rate",
    "failure_count": "failure_count",
    "physical_memory_usage": "memory_guard",
    "session_count": "display_only",
}


def _digest_id(prefix: str, value: str) -> str:
    return f"{prefix}_{hashlib.sha256(value.encode()).hexdigest()[:24]}"


def _glob_to_regex(pattern: str) -> str:
    """把 fixture 的 glob 声明转换为 selector 要求的 ``re.fullmatch`` 正则。"""

    parts: list[str] = []
    for char in pattern:
        if char == "*":
            parts.append("[^/]+")
        elif char == "?":
            parts.append("[^/]")
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def _read_fixture_manifest(package: Path) -> dict[str, Any]:
    with zipfile.ZipFile(package) as archive:
        payload = archive.read(FIXTURE_MANIFEST_PATH)
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("fixture manifest 必须是对象")
    return data


def _as_list(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(f"fixture manifest 缺少合法的 {key}")
    return value


def _seed_database(database: Path, package: Path) -> dict[str, int]:
    """写入 v7 配置；必须在导入 app 模块前设置 SQLite 路径。"""

    os.environ["PATROLX_SQLITE_PATH"] = str(database)
    from app.models.db import (
        KpiRuleAssignmentGlobalState,
        KpiRuleNetworkAssignment,
        KpiV7Baseline,
        KpiV7MeasurementBinding,
        KpiV7MeasurementObject,
        KpiV7MeasurementUnit,
        KpiV7MetricDefinition,
        session_factory,
    )
    from app.services.kpi_v7.discovery import metric_definition_id_for, normalize_source_column

    fixture = _read_fixture_manifest(package)
    metric_specs = _as_list(fixture, "metric_definitions")
    object_specs = _as_list(fixture, "objects")
    binding_specs = _as_list(fixture, "bindings")
    baseline_specs = _as_list(fixture, "baselines")

    now = datetime.now(UTC)
    created: dict[str, int] = {
        name: 0 for name in ("units", "objects", "metrics", "bindings", "baselines", "assignments")
    }
    metric_by_id: dict[str, dict[str, Any]] = {str(item["metric_id"]): item for item in metric_specs}
    metric_definition_ids: dict[str, str] = {}
    for metric_id, spec in metric_by_id.items():
        source_column = str(spec["source_column"])
        metric_definition_ids[metric_id] = metric_definition_id_for(source_column)

    object_units = {str(item["object_key"]): str(item["measurement_unit_id"]) for item in object_specs}
    with session_factory() as session:
        for unit_spec in _as_list(fixture, "measurement_units"):
            unit_id = str(unit_spec["measurement_unit_id"])
            unit = session.get(KpiV7MeasurementUnit, unit_id)
            display_name = str(unit_spec["display_name"])
            if unit is None:
                session.add(
                    KpiV7MeasurementUnit(
                        measurement_unit_id=unit_id,
                        unit_type=str(unit_spec["measurement_unit_type"]),
                        name_zh=display_name,
                        name_en=display_name,
                        inspection_enabled=True,
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                created["units"] += 1
            else:
                unit.name_zh = display_name
                unit.name_en = display_name
                unit.inspection_enabled = True
                unit.updated_at = now
        session.flush()

        for object_spec in object_specs:
            unit_id = str(object_spec["measurement_unit_id"])
            object_key = str(object_spec["object_key"])
            existing = session.get(KpiV7MeasurementObject, (unit_id, object_key))
            if existing is None:
                session.add(
                    KpiV7MeasurementObject(
                        measurement_unit_id=unit_id,
                        object_key=object_key,
                        display_name=object_key,
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                created["objects"] += 1
            else:
                existing.display_name = object_key
                existing.revision = 1
                existing.updated_at = now
        session.flush()

        for metric_id, spec in metric_by_id.items():
            metric_definition_id = metric_definition_ids[metric_id]
            source_column = str(spec["source_column"])
            behavior = _METRIC_BEHAVIORS.get(metric_id, str(spec.get("behavior", "display_only")))
            existing = session.get(KpiV7MetricDefinition, metric_definition_id)
            unit_code = str(spec.get("unit") or "unknown")
            if unit_code == "%":
                unit_code = "percent"
            elif unit_code == "count":
                unit_code = "count"
            else:
                unit_code = "unknown"
            if existing is None:
                session.add(
                    KpiV7MetricDefinition(
                        metric_definition_id=metric_definition_id,
                        metric_id=metric_id,
                        name_zh=metric_id,
                        name_en=metric_id,
                        unit_code=unit_code,
                        display_unit=str(spec.get("unit") or None),
                        primary_behavior=behavior,
                        lifecycle_state="confirmed",
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                created["metrics"] += 1
            else:
                existing.primary_behavior = behavior
                existing.lifecycle_state = "confirmed"
                existing.revision = 1
                existing.updated_at = now
        session.flush()

        for binding_spec in binding_specs:
            unit_id = str(binding_spec["measurement_unit_id"])
            object_key = str(binding_spec["object_key"])
            patterns = [_glob_to_regex(str(pattern)) for pattern in binding_spec.get("source_path_patterns", [])]
            for metric_id in binding_spec.get("metric_ids", []):
                metric_definition_id = metric_definition_ids[str(metric_id)]
                source_column = str(metric_by_id[str(metric_id)]["source_column"])
                binding_id = _digest_id(
                    "binding",
                    f"kpi-v7-binding:{unit_id}\0{object_key}\0{metric_definition_id}",
                )
                existing = session.get(KpiV7MeasurementBinding, binding_id)
                if existing is None:
                    session.add(
                        KpiV7MeasurementBinding(
                            binding_id=binding_id,
                            measurement_unit_id=unit_id,
                            object_key=object_key,
                            metric_definition_id=metric_definition_id,
                            source_column=source_column,
                            source_column_key=normalize_source_column(source_column),
                            source_path_patterns=patterns,
                            state="confirmed",
                            source="preset",
                            revision=1,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    created["bindings"] += 1
                else:
                    existing.state = "confirmed"
                    existing.source_path_patterns = patterns
                    existing.revision = 1
                    existing.updated_at = now
        session.flush()

        for baseline_spec in baseline_specs:
            metric_id = str(baseline_spec["metric_id"])
            object_key = str(baseline_spec["object_key"])
            unit_id = object_units[object_key]
            metric_definition_id = metric_definition_ids[metric_id]
            baseline_id = _digest_id(
                "baseline",
                f"kpi-v7-baseline:{unit_id}\0{object_key}\0{metric_definition_id}",
            )
            value = baseline_spec.get("value")
            baseline_value = float(value) if value is not None else None
            revision = int(baseline_spec.get("revision", 1))
            existing = session.get(KpiV7Baseline, baseline_id)
            if existing is None:
                session.add(
                    KpiV7Baseline(
                        baseline_id=baseline_id,
                        version_key="UNVERSIONED",
                        measurement_unit_id=unit_id,
                        object_key=object_key,
                        metric_definition_id=metric_definition_id,
                        baseline_value=baseline_value,
                        state="active" if baseline_value is not None else "no_baseline",
                        source="preset",
                        revision=revision,
                        created_at=now,
                        updated_at=now,
                    )
                )
                created["baselines"] += 1
            else:
                existing.baseline_value = baseline_value
                existing.state = "active" if baseline_value is not None else "no_baseline"
                existing.revision = revision
                existing.updated_at = now
        session.flush()

        assignment = session.query(KpiRuleNetworkAssignment).filter_by(rule_code=RULE_CODE).first()
        if assignment is None:
            session.add(
                KpiRuleNetworkAssignment(
                    rule_code=RULE_CODE,
                    network_element_type=NETWORK_ELEMENT_TYPE,
                    rule_revision=7,
                    created_at=now,
                    updated_at=now,
                )
            )
            created["assignments"] += 1
        else:
            assignment.network_element_type = NETWORK_ELEMENT_TYPE
            assignment.updated_at = now
        if session.get(KpiRuleAssignmentGlobalState, 1) is None:
            session.add(KpiRuleAssignmentGlobalState(id=1, revision=0, updated_at=now))
        session.commit()

    return created


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="预置 KPI v7 E2E 配置")
    parser.add_argument("--database", type=Path, required=True, help="E2E SQLite 数据库路径")
    parser.add_argument("--package", type=Path, required=True, help="合成 KPI v7 上传包")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    counts = _seed_database(args.database, args.package)
    json.dump(counts, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
