"""KPI v7 静态契约冻结测试（T001）。

只验证 ``docs/api/openapi.yaml`` 的 v7 部分、DTO 约束与 pending 清单；
运行时路由挂载与深度 equality 由 T019C 负责。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import ValidationError

from app.contract.export import validate_pending_manifest
from app.models.kpi_v7 import (
    KpiMeasurementBindingCreateV7,
    KpiMetricResultPageV7,
    KpiResultCountsV7,
    KpiResultLookupV7,
    KpiResultViewsV7,
    KpiTagRefV7,
    KpiUnitBundleRef,
)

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
    assert fields == {"prepared_relative_path", "bundle_schema", "size", "sha256", "row_count"}
    good = KpiUnitBundleRef(
        prepared_relative_path="prepared/kpi.measurement_units/bundle.json",
        size=10,
        sha256="0" * 64,
        row_count=1,
    )
    assert good.bundle_schema == "patrolx.kpi.unit-bundle/1"
    serialized = json.loads(good.model_dump_json(by_alias=True))
    assert serialized["schema"] == "patrolx.kpi.unit-bundle/1"
    assert "bundle_schema" not in serialized
    assert KpiUnitBundleRef.model_validate(serialized).bundle_schema == "patrolx.kpi.unit-bundle/1"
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


def test_v7_metric_result_page_dto_is_frozen() -> None:
    spec = _spec()
    schemas = spec["components"]["schemas"]
    page = schemas["KpiMetricResultPageV7"]
    expected_fields = {
        "schema_version",
        "task_id",
        "generation_id",
        "generated_at",
        "result_state",
        "state_reason",
        "config_snapshot",
        "measurement_units",
        "counts",
        "primary_behavior_counts",
        "views",
        "lookup",
        "result_shards",
        "shard_totals",
        "items",
        "page",
        "page_size",
        "total",
        "view",
        "view_total",
    }
    assert set(page["properties"]) == expected_fields
    assert page["additionalProperties"] is False
    assert set(page["required"]) == expected_fields - {"state_reason"}
    assert page["properties"]["counts"]["$ref"] == "#/components/schemas/KpiResultCountsV7"
    assert page["properties"]["views"]["$ref"] == "#/components/schemas/KpiResultViewsV7"
    assert page["properties"]["lookup"]["$ref"] == "#/components/schemas/KpiResultLookupV7"
    assert page["properties"]["view"]["$ref"] == "#/components/schemas/KpiResultViewV7Enum"
    assert set(KpiMetricResultPageV7.model_fields) == expected_fields

    counts = schemas["KpiResultCountsV7"]
    expected_counts = {
        "metric_results_total",
        "needs_attention_total",
        "team_focus_total",
        "all_metrics_total",
        "evidence_files_total",
    }
    assert set(counts["properties"]) == expected_counts
    assert counts["additionalProperties"] is False
    assert set(KpiResultCountsV7.model_fields) == expected_counts

    views = schemas["KpiResultViewsV7"]
    assert set(views["properties"]) == {"needs_attention", "team_focus", "all"}
    assert set(KpiResultViewsV7.model_fields) == {"needs_attention", "team_focus", "all"}

    lookup = schemas["KpiResultLookupV7"]
    assert lookup["properties"]["partition_count"]["const"] == 8
    assert KpiResultLookupV7.model_fields["partition_count"].annotation == Literal[8]

    for schema_name in (
        "KpiResultConfigSnapshotRefV7",
        "KpiResultMeasurementUnitV7",
        "KpiResultCountsV7",
        "KpiResultViewsV7",
        "KpiResultLookupShardRefV7",
        "KpiResultLookupPartitionV7",
        "KpiResultLookupV7",
        "KpiResultRowShardRefV7",
        "KpiResultShardTotalsV7",
    ):
        assert schema_name in schemas, f"缺少 v7 结果 DTO schema: {schema_name}"


def test_v7_metric_result_page_rejects_summary_counts_shape() -> None:
    base = {
        "schema_version": "patrolx.kpi.result/1",
        "task_id": "task_20260918_001",
        "generation_id": "g_20260918T100000Z_000000000001",
        "generated_at": "2026-09-18T10:00:00.000Z",
        "result_state": "ready",
        "state_reason": None,
        "config_snapshot": {"path": "config-snapshot.json", "size_bytes": 1, "sha256": "0" * 64},
        "measurement_units": [],
        "counts": {
            "metric_results_total": 0,
            "needs_attention_total": 0,
            "team_focus_total": 0,
            "all_metrics_total": 0,
            "evidence_files_total": 0,
        },
        "primary_behavior_counts": {
            "display_only": 0,
            "success_rate": 0,
            "failure_count": 0,
            "cpu_guard": 0,
            "memory_guard": 0,
        },
        "views": {
            "needs_attention": {"total": 0, "index_shards": []},
            "team_focus": {"total": 0, "index_shards": []},
            "all": {"total": 0, "index_shards": []},
        },
        "lookup": {"algorithm": "u32(result_id[3:11], 16) % partition_count", "partition_count": 8, "partitions": []},
        "result_shards": [],
        "shard_totals": {
            "row_count": 0,
            "row_shard_count": 0,
            "index_shard_count": 0,
            "shard_file_count": 0,
            "shard_size_bytes": 0,
            "max_shard_size_bytes": 0,
            "max_row_shard_rows": 0,
        },
        "items": [],
        "page": 1,
        "page_size": 50,
        "total": 0,
        "view": "all",
        "view_total": 0,
    }
    assert KpiMetricResultPageV7.model_validate(base).counts.all_metrics_total == 0
    leaked = dict(base)
    leaked["counts"] = {**base["counts"], "measurement_units_total": 1}
    try:
        KpiMetricResultPageV7.model_validate(leaked)
    except ValidationError:
        pass
    else:
        raise AssertionError("KpiMetricResultPageV7 未拒绝 summary counts 字段")


def test_pending_runtime_manifest_is_cleared_and_exact() -> None:
    spec = _spec()
    pending = json.loads(PENDING_PATH.read_text(encoding="utf-8"))
    assert set(pending) == {"operation_ids", "component_schemas", "reason", "cleared_by"}
    assert pending["operation_ids"] == []
    assert pending["component_schemas"] == []
    assert validate_pending_manifest(pending, spec) == []
    assert pending["reason"]
    assert pending["cleared_by"] == "T019C"
