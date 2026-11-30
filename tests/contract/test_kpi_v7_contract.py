"""KPI v7 静态契约冻结测试（T001）。

只验证 ``docs/api/openapi.yaml`` 的 v7 部分、DTO 约束与 pending 清单；
运行时路由挂载与深度 equality 由 T003B 负责。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from app.models.kpi_v7 import KpiMeasurementBindingCreateV7, KpiTagRefV7, KpiUnitBundleRef

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"
PENDING_PATH = ROOT / "tests" / "contract" / "pending_kpi_v7_runtime.json"

V7_OPERATIONS: dict[str, str] = {
    ("POST", "/api/v7/kpi/imports"): "createKpiImportV7",
    ("GET", "/api/v7/kpi/measurement-units"): "listKpiMeasurementUnitsV7",
    ("GET", "/api/v7/kpi/measurement-units/{measurement_unit_id}"): "getKpiMeasurementUnitV7",
    ("PATCH", "/api/v7/kpi/measurement-units/{measurement_unit_id}"): "updateKpiMeasurementUnitV7",
    ("GET", "/api/v7/kpi/measurement-units/{measurement_unit_id}/objects"): "listKpiMeasurementObjectsV7",
    ("GET", "/api/v7/kpi/metrics"): "listKpiMetricDefinitionsV7",
    ("GET", "/api/v7/kpi/metrics/{metric_definition_id}"): "getKpiMetricDefinitionV7",
    ("PATCH", "/api/v7/kpi/metrics/{metric_definition_id}"): "updateKpiMetricDefinitionV7",
    ("GET", "/api/v7/kpi/measurement-bindings"): "listKpiMeasurementBindingsV7",
    ("GET", "/api/v7/kpi/measurement-bindings/{binding_id}"): "getKpiMeasurementBindingV7",
    ("PATCH", "/api/v7/kpi/measurement-bindings/{binding_id}"): "resolveKpiMeasurementBindingV7",
    ("GET", "/api/v7/kpi/tags"): "listKpiTagsV7",
    ("POST", "/api/v7/kpi/tags"): "createKpiTagV7",
    ("PATCH", "/api/v7/kpi/tags/{tag_id}"): "updateKpiTagV7",
    ("DELETE", "/api/v7/kpi/tags/{tag_id}"): "deleteKpiTagV7",
    ("GET", "/api/v7/kpi/baselines"): "listKpiBaselinesV7",
    ("GET", "/api/v7/kpi/baselines/versions"): "listKpiBaselineVersionsV7",
    ("GET", "/api/v7/kpi/baselines/{baseline_id}"): "getKpiBaselineV7",
    ("PATCH", "/api/v7/kpi/baselines/{baseline_id}"): "updateKpiBaselineV7",
    ("GET", "/api/v7/kpi/audits"): "listKpiAuditsV7",
    ("GET", "/api/v7/kpi/tasks/{task_id}/summary"): "getKpiTaskSummaryV7",
    ("GET", "/api/v7/kpi/tasks/{task_id}/metrics"): "listKpiTaskMetricsV7",
    ("GET", "/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence"): "getKpiMetricEvidenceV7",
}


def _spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _operation(spec: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    return spec["paths"][path][method.lower()]


def test_v7_paths_and_operation_ids_are_frozen() -> None:
    spec = _spec()
    for (method, path), operation_id in V7_OPERATIONS.items():
        assert path in spec["paths"], f"缺少 v7 路径: {path}"
        operation = _operation(spec, method, path)
        assert operation["operationId"] == operation_id


def test_v7_tag_color_is_nullable_or_hex() -> None:
    schema = _spec()["components"]["schemas"]["KpiTagRefV7"]["properties"]["color"]
    assert schema["anyOf"][0]["type"] == "string"
    assert schema["anyOf"][0]["pattern"] == "^#[0-9A-Fa-f]{6}$"
    assert schema["anyOf"][1]["type"] == "null"
    assert KpiTagRefV7(tag_id="t", code="c", name="n", color=None).color is None
    assert KpiTagRefV7(tag_id="t", code="c", name="n", color="#1677FF").color == "#1677FF"
    for invalid in ("1677FF", "#FFF", "#GGGGGG", "red"):
        try:
            KpiTagRefV7(tag_id="t", code="c", name="n", color=invalid)  # type: ignore[arg-type]
        except ValidationError:
            continue
        raise AssertionError(f"非法颜色未被拒绝: {invalid}")


def test_v7_binding_identity_is_required_non_empty() -> None:
    payload = {
        "measurement_unit_id": "container_metric_unit",
        "object_key": "pod-a_container-a",
        "metric_definition_id": "md_cpu",
        "source_column": "CPU Usage(%)",
        "source_column_key": "cpu_usage",
        "source_path_patterns": [],
        "source": "discovered",
    }
    assert KpiMeasurementBindingCreateV7.model_validate(payload).metric_definition_id == "md_cpu"
    for field in ("measurement_unit_id", "object_key", "metric_definition_id"):
        for bad in ("", "   ", None):
            candidate = dict(payload)
            candidate[field] = bad
            try:
                KpiMeasurementBindingCreateV7.model_validate(candidate)
            except ValidationError:
                continue
            raise AssertionError(f"{field} 未拒绝 {bad!r}")


def test_v7_result_conflicts_are_declared() -> None:
    spec = _spec()
    for path in (
        "/api/v7/kpi/tasks/{task_id}/summary",
        "/api/v7/kpi/tasks/{task_id}/metrics",
        "/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence",
    ):
        responses = spec["paths"][path]["get"]["responses"]
        assert "409" in responses, f"{path} 缺少 409"
        assert "410" in responses, f"{path} 缺少 410"
    summary = spec["paths"]["/api/v7/kpi/tasks/{task_id}/summary"]["get"]["responses"]
    conflict_description = json.dumps(summary["409"], ensure_ascii=False)
    assert "kpi_result_not_ready" in conflict_description
    assert "kpi_result_busy" in conflict_description


def test_unit_bundle_ref_has_exactly_five_fields_and_safe_path() -> None:
    fields = set(KpiUnitBundleRef.model_fields)
    assert fields == {"prepared_relative_path", "schema", "size", "sha256", "row_count"}
    good = KpiUnitBundleRef(
        prepared_relative_path="prepared/kpi.measurement_units/bundle.json",
        size=10,
        sha256="0" * 64,
        row_count=1,
    )
    assert good.schema == "patrolx.kpi.unit-bundle/1"
    for bad_path in (
        "/etc/passwd",
        "../x",
        "prepared/../x",
        "prepared//x",
        "prepared/owner/../../x",
        "C:/x",
        "prepared/owner\\x",
    ):
        try:
            KpiUnitBundleRef(
                prepared_relative_path=bad_path,
                size=10,
                sha256="0" * 64,
                row_count=1,
            )
        except ValidationError:
            continue
        raise AssertionError(f"非法 prepared_relative_path 未拒绝: {bad_path}")
    try:
        KpiUnitBundleRef.model_validate(
            {
                "prepared_relative_path": "prepared/kpi.measurement_units/bundle.json",
                "schema": "patrolx.kpi.unit-bundle/1",
                "size": 10,
                "sha256": "0" * 64,
                "row_count": 1,
                "extra": "forbidden",
            }
        )
    except ValidationError:
        pass
    else:
        raise AssertionError("KpiUnitBundleRef 未拒绝额外字段")


def test_pending_runtime_manifest_is_exact() -> None:
    spec = _spec()
    pending = json.loads(PENDING_PATH.read_text(encoding="utf-8"))
    assert set(pending) == {"operation_ids", "component_schemas", "reason", "cleared_by"}
    operations = pending["operation_ids"]
    assert len(operations) == len(set(operations))
    assert set(operations) == set(V7_OPERATIONS.values())
    schemas = pending["component_schemas"]
    assert len(schemas) == len(set(schemas))
    known = set(spec["components"]["schemas"])
    assert set(schemas) <= known
    for item in [*operations, *schemas]:
        assert "*" not in item and "?" not in item and not item.endswith("/")
    assert pending["reason"]
    assert pending["cleared_by"] == "T019C"
