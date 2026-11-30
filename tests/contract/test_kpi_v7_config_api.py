"""T032：KPI v7 配置 API 契约冻结。

只冻结静态 OpenAPI 与 Pydantic DTO 的配置子集；运行时挂载与深度 equality
分别由 T033 / T003B / T019C 负责。独立失败模式：对象缺少 ``display_name``、
绑定终态不是 confirmed/ignored 三元组语义、写操作未声明资源不存在。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from app.models.kpi_v7 import (
    KpiMeasurementBindingPatchV7,
    KpiMeasurementObjectV7,
    KpiMeasurementUnitPatchV7,
    KpiMetricDefinitionPatchV7,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"

_CONFIG_OPERATIONS: dict[tuple[str, str], str] = {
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
}

_WRITE_OPERATIONS = {
    "updateKpiMeasurementUnitV7",
    "updateKpiMetricDefinitionV7",
    "resolveKpiMeasurementBindingV7",
}

_RESPONSE_SCHEMA = {
    "listKpiMeasurementUnitsV7": "KpiMeasurementUnitPageV7",
    "getKpiMeasurementUnitV7": "KpiMeasurementUnitV7",
    "updateKpiMeasurementUnitV7": "KpiMeasurementUnitV7",
    "listKpiMeasurementObjectsV7": "KpiMeasurementObjectPageV7",
    "listKpiMetricDefinitionsV7": "KpiMetricDefinitionPageV7",
    "getKpiMetricDefinitionV7": "KpiMetricDefinitionV7",
    "updateKpiMetricDefinitionV7": "KpiMetricDefinitionV7",
    "listKpiMeasurementBindingsV7": "KpiMeasurementBindingPageV7",
    "getKpiMeasurementBindingV7": "KpiMeasurementBindingV7",
    "resolveKpiMeasurementBindingV7": "KpiMeasurementBindingV7",
}

_REQUEST_SCHEMA = {
    "updateKpiMeasurementUnitV7": "KpiMeasurementUnitPatchV7",
    "updateKpiMetricDefinitionV7": "KpiMetricDefinitionPatchV7",
    "resolveKpiMeasurementBindingV7": "KpiMeasurementBindingPatchV7",
}


def _spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _schema(spec: dict[str, Any], name: str) -> dict[str, Any]:
    return spec["components"]["schemas"][name]


def _operation(spec: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    return spec["paths"][path][method.lower()]


def test_config_operation_ids_and_schemas_are_frozen() -> None:
    spec = _spec()
    for (method, path), operation_id in _CONFIG_OPERATIONS.items():
        assert path in spec["paths"], f"缺少配置路径: {path}"
        operation = _operation(spec, method, path)
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"bearerAuth": []}]
        responses = operation["responses"]
        assert responses["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{_RESPONSE_SCHEMA[operation_id]}"
        }
        if operation_id in _WRITE_OPERATIONS:
            assert operation["requestBody"]["required"] is True
            assert operation["requestBody"]["content"]["application/json"]["schema"] == {
                "$ref": f"#/components/schemas/{_REQUEST_SCHEMA[operation_id]}"
            }
        else:
            assert "requestBody" not in operation


def test_config_write_operations_declare_not_found_and_conflict() -> None:
    spec = _spec()
    for operation_id in _WRITE_OPERATIONS:
        method, path = next(key for key, value in _CONFIG_OPERATIONS.items() if value == operation_id)
        responses = _operation(spec, method, path)["responses"]
        for status in ("400", "401", "403", "404", "409", "422"):
            assert status in responses, f"{operation_id} 缺少 {status} 响应"
            assert responses[status]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Error"}


def test_unit_and_object_dtos_match_openapi() -> None:
    spec = _spec()
    unit = _schema(spec, "KpiMeasurementUnitV7")
    expected_unit = {
        "measurement_unit_id",
        "measurement_unit_type",
        "name_zh",
        "name_en",
        "inspection_enabled",
        "metric_binding_count",
        "pending_binding_count",
        "conflict_binding_count",
        "revision",
        "created_at",
        "updated_at",
    }
    assert set(unit["properties"]) == expected_unit
    assert unit["additionalProperties"] is False
    assert set(unit["required"]) == expected_unit

    obj = _schema(spec, "KpiMeasurementObjectV7")
    expected_object = {
        "measurement_unit_id",
        "object_key",
        "display_name",
        "binding_count",
        "metric_count",
        "additional_tags",
        "lifecycle_state",
        "latest_seen_at",
        "origin_task_id",
        "origin_file",
    }
    assert set(obj["properties"]) == expected_object
    assert obj["additionalProperties"] is False
    assert set(obj["required"]) == expected_object - {
        "latest_seen_at",
        "origin_task_id",
        "origin_file",
    }
    assert obj["properties"]["display_name"]["minLength"] == 1

    for patch_name in ("KpiMeasurementUnitPatchV7", "KpiMetricDefinitionPatchV7"):
        patch = _schema(spec, patch_name)
        assert patch["additionalProperties"] is False
        assert set(patch["required"]) == {"expected_revision"}


def test_object_dto_rejects_missing_or_blank_display_name() -> None:
    payload = {
        "measurement_unit_id": "pod_unit",
        "object_key": "pod-a",
        "display_name": "Pod A",
        "binding_count": 1,
        "metric_count": 1,
        "additional_tags": [],
        "lifecycle_state": "pending",
    }
    assert KpiMeasurementObjectV7.model_validate(payload).display_name == "Pod A"
    for bad in (None, "", "   "):
        candidate = dict(payload)
        candidate["display_name"] = bad
        try:
            KpiMeasurementObjectV7.model_validate(candidate)  # type: ignore[arg-type]
        except ValidationError:
            continue
        raise AssertionError(f"display_name 未拒绝 {bad!r}")


def test_unit_and_metric_patch_boundaries() -> None:
    assert KpiMeasurementUnitPatchV7.model_validate({"expected_revision": 3}).expected_revision == 3
    for bad in ({"expected_revision": -1}, {"expected_revision": None}):
        try:
            KpiMeasurementUnitPatchV7.model_validate(bad)  # type: ignore[arg-type]
        except ValidationError:
            continue
        raise AssertionError(f"测量单元 patch 未拒绝 {bad!r}")

    metric_patch = KpiMetricDefinitionPatchV7.model_validate(
        {"expected_revision": 0, "primary_behavior": "cpu_guard", "tag_ids": ["tag-1"]}
    )
    assert metric_patch.primary_behavior == "cpu_guard"
    for bad_state in ("discovered", "active", "deleted"):
        try:
            KpiMetricDefinitionPatchV7.model_validate({"expected_revision": 0, "lifecycle_state": bad_state})
        except ValidationError:
            continue
        raise AssertionError(f"指标 patch 未拒绝生命周期状态 {bad_state!r}")
    for bad_tags in ([""], ["  "]):
        try:
            KpiMetricDefinitionPatchV7.model_validate({"expected_revision": 0, "tag_ids": bad_tags})
        except ValidationError:
            continue
        raise AssertionError(f"指标 patch 未拒绝标签 {bad_tags!r}")


def test_binding_patch_requires_terminal_state_and_reason() -> None:
    assert (
        KpiMeasurementBindingPatchV7.model_validate(
            {"expected_revision": 2, "state": "confirmed", "change_reason": "人工确认"}
        ).state
        == "confirmed"
    )
    for bad in (
        {"expected_revision": 2, "state": "discovered", "change_reason": "人工确认"},
        {"expected_revision": 2, "state": "confirmed", "change_reason": ""},
        {"expected_revision": 2, "state": "confirmed", "change_reason": "   "},
        {"expected_revision": 2, "change_reason": "人工确认"},
        {"state": "confirmed", "change_reason": "人工确认"},
    ):
        try:
            KpiMeasurementBindingPatchV7.model_validate(bad)  # type: ignore[arg-type]
        except ValidationError:
            continue
        raise AssertionError(f"绑定 patch 未拒绝 {bad!r}")
