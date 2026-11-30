"""T038：KPI v7 基线 API 契约冻结。

只冻结静态 OpenAPI 与 Pydantic DTO；运行时挂载由 T019C 负责。独立失败
模式：清空基线的 ``baseline_value=null`` 契约、乐观锁字段缺失、越界值。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from app.models.kpi_v7 import KpiBaselinePatchV7, KpiBaselineV7

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"

_OPERATIONS: dict[tuple[str, str], str] = {
    ("GET", "/api/v7/kpi/baselines"): "listKpiBaselinesV7",
    ("GET", "/api/v7/kpi/baselines/versions"): "listKpiBaselineVersionsV7",
    ("GET", "/api/v7/kpi/baselines/{baseline_id}"): "getKpiBaselineV7",
    ("PATCH", "/api/v7/kpi/baselines/{baseline_id}"): "updateKpiBaselineV7",
}


def _spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _schema(name: str) -> dict[str, Any]:
    return _spec()["components"]["schemas"][name]


def test_baseline_operation_ids_security_and_schemas() -> None:
    spec = _spec()
    expected_response = {
        "listKpiBaselinesV7": "KpiBaselinePageV7",
        "listKpiBaselineVersionsV7": "KpiBaselineVersionPageV7",
        "getKpiBaselineV7": "KpiBaselineV7",
        "updateKpiBaselineV7": "KpiBaselineV7",
    }
    for (method, path), operation_id in _OPERATIONS.items():
        operation = spec["paths"][path][method.lower()]
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"bearerAuth": []}]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{expected_response[operation_id]}"
        }
    patch = spec["paths"]["/api/v7/kpi/baselines/{baseline_id}"]["patch"]
    assert patch["requestBody"]["required"] is True
    assert patch["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/KpiBaselinePatchV7"
    }
    for status in ("400", "401", "403", "404", "409", "422"):
        assert patch["responses"][status]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/Error"
        }


def test_baseline_list_parameters_are_frozen() -> None:
    operation = _spec()["paths"]["/api/v7/kpi/baselines"]["get"]
    params = {item["name"]: item for item in operation["parameters"]}
    assert set(params) == {
        "version",
        "measurement_unit_id",
        "metric_definition_id",
        "state",
        "task_id",
        "compare_version",
        "search",
        "page",
        "page_size",
    }
    assert params["state"]["schema"] == {"$ref": "#/components/schemas/KpiBaselineStateV7"}
    assert params["page"]["schema"]["default"] == 1
    assert params["page_size"]["schema"]["maximum"] == 200
    assert params["page_size"]["schema"]["default"] == 50


def test_baseline_dto_fields_match_openapi_and_allow_clear() -> None:
    dto = _schema("KpiBaselineV7")
    expected = {
        "baseline_id",
        "version",
        "measurement_unit_id",
        "measurement_unit_name",
        "measurement_unit_type",
        "object_key",
        "metric_definition_id",
        "metric_id",
        "metric_name_zh",
        "primary_behavior",
        "baseline_value",
        "unit_code",
        "display_unit",
        "state",
        "source",
        "first_seen_task_id",
        "first_seen_at",
        "last_edited_by",
        "last_edited_at",
        "revision",
        "task_context",
        "comparison",
        "created_at",
        "updated_at",
    }
    assert set(dto["properties"]) == expected
    assert dto["additionalProperties"] is False
    assert set(dto["required"]) == expected - {
        "primary_behavior",
        "baseline_value",
        "unit_code",
        "display_unit",
        "first_seen_task_id",
        "first_seen_at",
        "last_edited_by",
        "last_edited_at",
        "task_context",
        "comparison",
    }
    assert dto["properties"]["baseline_value"]["anyOf"] == [
        {"type": "number", "minimum": 0, "maximum": 100},
        {"type": "null"},
    ]
    patch = _schema("KpiBaselinePatchV7")
    assert patch["additionalProperties"] is False
    assert set(patch["required"]) == {"expected_revision", "change_reason"}
    assert patch["properties"]["baseline_value"]["default"] is None


def test_baseline_patch_rejects_out_of_range_and_missing_lock() -> None:
    valid = KpiBaselinePatchV7(expected_revision=2, baseline_value=None, change_reason="清空基线")
    assert valid.baseline_value is None
    for bad in (
        {"expected_revision": 2, "baseline_value": 100.5, "change_reason": "越界"},
        {"expected_revision": 2, "baseline_value": -0.1, "change_reason": "越界"},
        {"expected_revision": 2, "baseline_value": 80.0, "change_reason": ""},
        {"expected_revision": 2, "baseline_value": 80.0, "change_reason": "   "},
        {"baseline_value": 80.0, "change_reason": "缺少 revision"},
        {"expected_revision": -1, "baseline_value": 80.0, "change_reason": "负 revision"},
    ):
        try:
            KpiBaselinePatchV7.model_validate(bad)  # type: ignore[arg-type]
        except ValidationError:
            continue
        raise AssertionError(f"基线 patch 未拒绝 {bad!r}")


def test_baseline_state_and_value_must_be_consistent() -> None:
    base = {
        "baseline_id": "baseline-cpu",
        "version": "V1",
        "measurement_unit_id": "pod_metric_unit",
        "measurement_unit_name": "Pod 指标测量单元",
        "measurement_unit_type": "pod_metric_unit",
        "object_key": "pod-a",
        "metric_definition_id": "metric-cpu",
        "metric_id": "CPU",
        "metric_name_zh": "CPU 使用率",
        "primary_behavior": "cpu_guard",
        "baseline_value": 80.0,
        "unit_code": "percent",
        "display_unit": "%",
        "state": "active",
        "source": "preset",
        "revision": 0,
        "created_at": "2026-09-18T00:00:00.000Z",
        "updated_at": "2026-09-18T00:00:00.000Z",
    }
    assert KpiBaselineV7.model_validate(base).baseline_value == 80.0
    for state, value in (("no_baseline", 80.0), ("active", None)):
        candidate = {**base, "state": state, "baseline_value": value}
        try:
            KpiBaselineV7.model_validate(candidate)
        except ValidationError:
            continue
        raise AssertionError(f"基线状态/值组合未被拒绝: {state}={value!r}")
