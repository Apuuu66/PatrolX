"""KPI v8 契约冻结测试。

本文件只校验静态 OpenAPI、Pydantic DTO 和运行时豁免清单的精确性，
不验证业务实现；路由挂载与业务行为由后续集成测试覆盖。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.contract.export import validate_pending_manifest
from app.models.kpi_v8 import (
    KpiBaselineCreateV8,
    KpiEvidenceV8,
    KpiMeasurementUnitCreateV8,
    KpiMetricResultV8,
    KpiPendingResolveV8,
    KpiResourceImportResultV8,
    KpiResourceV8,
    KpiTaskResultV8,
    KpiThresholdV8,
    KpiUpgradeNoticeV8,
)
from tests.openapi_loader import load_openapi

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"
PENDING_PATH = ROOT / "tests" / "contract" / "pending_kpi_v8_runtime.json"

V8_OPERATIONS: dict[tuple[str, str], str] = {
    ("POST", "/api/v8/kpi/resources/import"): "importKpiResourcesV8",
    ("GET", "/api/v8/kpi/import-events/{event_id}"): "getKpiImportEventV8",
    ("GET", "/api/v8/kpi/resources"): "listKpiResourcesV8",
    ("GET", "/api/v8/kpi/measurement-units"): "listKpiMeasurementUnitsV8",
    ("POST", "/api/v8/kpi/measurement-units"): "createKpiMeasurementUnitV8",
    ("GET", "/api/v8/kpi/measurement-units/{unit_id}"): "getKpiMeasurementUnitV8",
    ("PATCH", "/api/v8/kpi/measurement-units/{unit_id}"): "updateKpiMeasurementUnitV8",
    ("PUT", "/api/v8/kpi/measurement-units/{unit_id}/columns/{column_key}/ignore"): "ignoreKpiUnitColumnV8",
    ("DELETE", "/api/v8/kpi/measurement-units/{unit_id}/columns/{column_key}/ignore"): "restoreKpiUnitColumnV8",
    ("GET", "/api/v8/kpi/metrics/discovered"): "listKpiDiscoveredMetricsV8",
    ("GET", "/api/v8/kpi/tasks/{task_id}/result"): "getKpiTaskResultV8",
    ("GET", "/api/v8/kpi/tasks/{task_id}/result/export"): "exportKpiTaskResultV8",
    ("GET", "/api/v8/kpi/tasks/{task_id}/comparison"): "compareKpiTaskResultsV8",
    ("PATCH", "/api/v8/kpi/metrics/discovered/{source_column_key}"): "patchKpiDiscoveredMetricV8",
    (
        "GET",
        "/api/v8/kpi/tasks/{task_id}/result/evidence/{unit_id}/{column_key}/{object_key}",
    ): "getKpiEvidenceV8",
    ("GET", "/api/v8/kpi/thresholds"): "getKpiThresholdsV8",
    ("PUT", "/api/v8/kpi/thresholds"): "putKpiThresholdsV8",
    ("GET", "/api/v8/kpi/baselines"): "listKpiBaselinesV8",
    ("POST", "/api/v8/kpi/baselines"): "createKpiBaselineV8",
    ("GET", "/api/v8/kpi/baselines/suggestions"): "listKpiBaselineSuggestionsV8",
    ("GET", "/api/v8/kpi/pending"): "listKpiPendingItemsV8",
    ("GET", "/api/v8/kpi/upgrade-notice"): "getKpiUpgradeNoticeV8",
    ("POST", "/api/v8/kpi/upgrade-notice"): "acknowledgeKpiUpgradeNoticeV8",
    ("POST", "/api/v8/kpi/pending/{item_id}/resolve"): "resolveKpiPendingItemV8",
}

IMPLEMENTED_V8_OPERATIONS: set[str] = {
    "listKpiDiscoveredMetricsV8",
    "patchKpiDiscoveredMetricV8",
    "importKpiResourcesV8",
    "getKpiImportEventV8",
    "listKpiResourcesV8",
    "listKpiPendingItemsV8",
    "resolveKpiPendingItemV8",
    "ignoreKpiUnitColumnV8",
    "restoreKpiUnitColumnV8",
    "listKpiMeasurementUnitsV8",
    "createKpiMeasurementUnitV8",
    "getKpiMeasurementUnitV8",
    "updateKpiMeasurementUnitV8",
    "getKpiThresholdsV8",
    "putKpiThresholdsV8",
    "listKpiBaselinesV8",
    "createKpiBaselineV8",
    "listKpiBaselineSuggestionsV8",
    "getKpiTaskResultV8",
    "getKpiEvidenceV8",
    "getKpiUpgradeNoticeV8",
    "acknowledgeKpiUpgradeNoticeV8",
    "exportKpiTaskResultV8",
    "compareKpiTaskResultsV8",
}

IMPLEMENTED_V8_SCHEMAS: set[str] = {
    "KpiDiscoveredMetricPageV8",
    "KpiDiscoveredMetricPatchV8",
    "KpiDiscoveredMetricV8",
    "KpiPrimaryBehaviorV8",
    "KpiImportModeV8",
    "KpiImportStatusV8",
    "KpiPendingActionV8",
    "KpiPendingItemV8",
    "KpiPendingKindV8",
    "KpiPendingPageV8",
    "KpiPendingResolveV8",
    "KpiPendingStatusV8",
    "KpiResourceImportCountsV8",
    "KpiResourceImportErrorV8",
    "KpiResourceImportResultV8",
    "KpiResourcePageV8",
    "KpiResourceSourceV8",
    "KpiResourceTypeV8",
    "KpiResourceV8",
    "KpiDataStatusV8",
    "KpiMatchStateV8",
    "KpiMeasurementUnitV8",
    "KpiMeasurementUnitCreateV8",
    "KpiMeasurementUnitPatchV8",
    "KpiMeasurementUnitPageV8",
    "KpiObservedColumnV8",
    "KpiSeverityV8",
    "KpiThresholdSourceV8",
    "KpiThresholdV8",
    "KpiThresholdsV8",
    "KpiThresholdsPutV8",
    "KpiBaselineSourceV8",
    "KpiBaselineCreateV8",
    "KpiBaselineV8",
    "KpiBaselinePageV8",
    "KpiBaselineSuggestionV8",
    "KpiBaselineSuggestionPageV8",
    "KpiJudgmentStatusV8",
    "KpiJudgmentV8",
    "KpiQualityV8",
    "KpiMetricResultV8",
    "KpiUnitResultV8",
    "KpiTaskStatusV8",
    "KpiTaskResultCountsV8",
    "KpiTaskResultV8",
    "KpiEvidencePointV8",
    "KpiEvidenceV8",
    "KpiComparisonItemV8",
    "KpiTaskComparisonV8",
    "KpiUpgradeNoticeV8",
}

V8_SCHEMAS: tuple[str, ...] = (
    "KpiResourceTypeV8",
    "KpiResourceSourceV8",
    "KpiImportModeV8",
    "KpiImportStatusV8",
    "KpiDataStatusV8",
    "KpiMatchStateV8",
    "KpiJudgmentStatusV8",
    "KpiPrimaryBehaviorV8",
    "KpiThresholdSourceV8",
    "KpiBaselineSourceV8",
    "KpiTaskStatusV8",
    "KpiPendingKindV8",
    "KpiPendingStatusV8",
    "KpiPendingActionV8",
    "KpiSeverityV8",
    "KpiResourceV8",
    "KpiResourceImportErrorV8",
    "KpiResourceImportCountsV8",
    "KpiResourceImportResultV8",
    "KpiResourcePageV8",
    "KpiMeasurementUnitCreateV8",
    "KpiMeasurementUnitPatchV8",
    "KpiObservedColumnV8",
    "KpiMeasurementUnitV8",
    "KpiMeasurementUnitPageV8",
    "KpiDiscoveredMetricV8",
    "KpiDiscoveredMetricPageV8",
    "KpiDiscoveredMetricPatchV8",
    "KpiJudgmentV8",
    "KpiQualityV8",
    "KpiMetricResultV8",
    "KpiUnitResultV8",
    "KpiTaskResultCountsV8",
    "KpiTaskResultV8",
    "KpiEvidencePointV8",
    "KpiEvidenceV8",
    "KpiThresholdV8",
    "KpiThresholdsV8",
    "KpiThresholdsPutV8",
    "KpiBaselineCreateV8",
    "KpiBaselineV8",
    "KpiBaselinePageV8",
    "KpiBaselineSuggestionV8",
    "KpiBaselineSuggestionPageV8",
    "KpiComparisonItemV8",
    "KpiTaskComparisonV8",
    "KpiUpgradeNoticeV8",
    "KpiPendingItemV8",
    "KpiPendingPageV8",
    "KpiPendingResolveV8",
    "KpiPrimaryBehaviorV8",
    "KpiDiscoveredMetricPatchV8",
)


def _spec() -> dict[str, Any]:
    return load_openapi()


def _operation(spec: dict[str, Any], method: str, path: str) -> dict[str, Any]:
    return spec["paths"][path][method.lower()]


def test_v8_paths_and_operation_ids_are_frozen() -> None:
    spec = _spec()
    assert set(V8_OPERATIONS.values()) == {value for value in V8_OPERATIONS.values()}
    for (method, path), operation_id in V8_OPERATIONS.items():
        assert path in spec["paths"], f"缺少 v8 路径: {path}"
        operation = _operation(spec, method, path)
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"bearerAuth": []}]
        error_ref = operation["responses"]["default"]["content"]["application/json"]["schema"]["$ref"]
        assert error_ref.split("/")[-1] == "Error"


def test_v8_import_commit_is_202_with_location() -> None:
    spec = _spec()
    responses = spec["paths"]["/api/v8/kpi/resources/import"]["post"]["responses"]
    assert set(responses) == {"200", "202", "400", "401", "403", "409", "422", "default"}
    assert responses["202"]["headers"]["Location"]["schema"]["type"] == "string"
    assert (
        responses["202"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/KpiResourceImportResultV8"
    )
    assert responses["400"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/Error"


def test_v8_list_operations_are_paginated_and_typed() -> None:
    spec = _spec()
    page_refs = {
        "/api/v8/kpi/resources": "KpiResourcePageV8",
        "/api/v8/kpi/measurement-units": "KpiMeasurementUnitPageV8",
        "/api/v8/kpi/metrics/discovered": "KpiDiscoveredMetricPageV8",
        "/api/v8/kpi/baselines": "KpiBaselinePageV8",
        "/api/v8/kpi/pending": "KpiPendingPageV8",
    }
    for path, expected_ref in page_refs.items():
        schema = _operation(spec, "GET", path)["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema["$ref"].endswith(f"/{expected_ref}")
        parameters = _operation(spec, "GET", path).get("parameters", [])
        names = {parameter.get("name") for parameter in parameters}
        assert {"page", "page_size"} <= names


def test_v8_task_result_states_and_error_contract_are_declared() -> None:
    spec = _spec()
    responses = spec["paths"]["/api/v8/kpi/tasks/{task_id}/result"]["get"]["responses"]
    assert {"200", "404", "409", "410", "422", "default"} <= set(responses)
    assert responses["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/KpiTaskResultV8"
    conflict = json.dumps(responses["409"], ensure_ascii=False)
    assert "kpi_result_not_ready" in conflict
    assert "kpi_result_busy" in conflict

    evidence_responses = spec["paths"][
        "/api/v8/kpi/tasks/{task_id}/result/evidence/{unit_id}/{column_key}/{object_key}"
    ]["get"]["responses"]
    assert "424" in evidence_responses
    assert json.dumps(evidence_responses["424"], ensure_ascii=False).find("kpi_evidence_unavailable") >= 0


def test_v8_component_schemas_are_frozen() -> None:
    schemas = _spec()["components"]["schemas"]
    missing = [name for name in V8_SCHEMAS if name not in schemas]
    assert missing == []
    for name in V8_SCHEMAS:
        schema = schemas[name]
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False


def test_resource_and_import_dtos_are_frozen() -> None:
    resource = KpiResourceV8(
        resource_id="ME_211",
        type="ME",
        code="211",
        name_zh="在线用户数",
        name_en="online users",
        semantic_key="online_users",
        uom_code="UNIT_1",
        source="import",
        created_at="2026-12-03T00:00:00Z",
        updated_at="2026-12-03T00:00:00Z",
    )
    assert resource.type == "ME"
    assert set(KpiResourceV8.model_fields) == {
        "resource_id",
        "type",
        "code",
        "name_zh",
        "name_en",
        "semantic_key",
        "uom_code",
        "source",
        "created_at",
        "updated_at",
    }

    result = KpiResourceImportResultV8(
        event_id="evt_1",
        file_sha256="0" * 64,
        mode="preview",
        status="preview",
        counts={"total": 2, "created": 1, "updated": 1, "skipped": 0, "errors": 0},
        errors=[],
        resources=[resource],
    )
    assert result.counts.total == 2
    assert set(KpiResourceImportResultV8.model_fields) == {
        "event_id",
        "file_sha256",
        "mode",
        "status",
        "counts",
        "errors",
        "resources",
    }
    for invalid_mode, invalid_sha in (("replace", "abc"),):
        try:
            KpiResourceImportResultV8(
                event_id="evt_1",
                file_sha256=invalid_sha,
                mode=invalid_mode,
                status="preview",
                counts={"total": 0, "created": 0, "updated": 0, "skipped": 0, "errors": 0},
                errors=[],
                resources=[],
            )
        except ValidationError:
            continue
        raise AssertionError("资源导入 DTO 未拒绝非法 mode/sha256")


def test_unit_metric_threshold_baseline_dtos_are_frozen() -> None:
    KpiMeasurementUnitCreateV8(
        code="pod_metric_unit",
        fragment="pod_metric_unit",
        name_zh="Pod 指标单元",
        name_en="pod metric unit",
        enabled=True,
    )
    assert set(KpiMeasurementUnitCreateV8.model_fields) == {
        "code",
        "fragment",
        "name_zh",
        "name_en",
        "enabled",
    }

    metric = KpiMetricResultV8(
        unit_id="MU_1",
        source_column_key="online_users",
        metric_resource_id="ME_211",
        object_key="namespace=default",
        object_name="default",
        value=99.98,
        unit=None,
        evaluated_period="15m",
        data_status="with_data",
        judgment={
            "status": "pass",
            "need_action": False,
            "threshold_source": "preset",
            "baseline_source": "none",
            "sustained_points": 1,
            "sustained_required": 3,
        },
        quality={"total_rows": 2, "reliable_rows": 2, "invalid_rows": 0, "missing_rows": 0},
    )
    assert metric.judgment.threshold_source == "preset"
    assert set(KpiMetricResultV8.model_fields) == {
        "unit_id",
        "source_column_key",
        "metric_resource_id",
        "object_key",
        "object_name",
        "value",
        "unit",
        "evaluated_period",
        "data_status",
        "judgment",
        "quality",
    }

    KpiThresholdV8(
        unit_id="MU_1",
        column_key="success_rate",
        success_rate_warn_below=99.9,
        success_rate_fail_below=99.0,
        failure_count_warn_above=5,
        failure_count_fail_above=10,
        sustained_points=3,
        severity="warn",
        enabled=True,
    )
    assert set(KpiThresholdV8.model_fields) == {
        "unit_id",
        "column_key",
        "success_rate_warn_below",
        "success_rate_fail_below",
        "failure_count_warn_above",
        "failure_count_fail_above",
        "sustained_points",
        "severity",
        "enabled",
    }

    KpiBaselineCreateV8(
        version="v1",
        unit_id="MU_1",
        column_key="cpu_usage",
        object_selector={"namespace": "default"},
        value=12.5,
        source_task_id="task_1",
    )
    assert set(KpiBaselineCreateV8.model_fields) == {
        "version",
        "unit_id",
        "column_key",
        "object_selector",
        "value",
        "source_task_id",
    }


def test_result_and_pending_dtos_are_frozen() -> None:
    result = KpiTaskResultV8(
        schema_version="patrolx.kpi.result.v8/1",
        task_id="task_1",
        generated_at="2026-12-03T00:00:00Z",
        config_version="cfg_1",
        status="ready",
        state_reason=None,
        units=[],
        counts={
            "units_total": 0,
            "metrics_total": 0,
            "metric_results_total": 0,
            "needs_attention_total": 0,
            "no_data_total": 0,
            "conflict_total": 0,
            "ignored_columns_total": 0,
        },
        pending_total=0,
    )
    assert result.status == "ready"
    assert set(KpiTaskResultV8.model_fields) == {
        "schema_version",
        "task_id",
        "generated_at",
        "config_version",
        "status",
        "state_reason",
        "units",
        "counts",
        "pending_total",
    }

    evidence = KpiEvidenceV8(
        task_id="task_1",
        unit_id="MU_1",
        source_column_key="cpu_usage",
        object_key="pod-a",
        file_path="kpi/15m/part-0.csv",
        evaluated_period="15m",
        points=[],
    )
    assert evidence.task_id == "task_1"
    assert set(KpiEvidenceV8.model_fields) == {
        "task_id",
        "unit_id",
        "source_column_key",
        "object_key",
        "file_path",
        "evaluated_period",
        "points",
    }

    resolve = KpiPendingResolveV8(
        action="ignore",
        target_resource_id=None,
        note="非 KPI 文件",
    )
    assert resolve.action == "ignore"
    assert set(KpiPendingResolveV8.model_fields) == {"action", "target_resource_id", "note"}


def test_upgrade_notice_dto_is_frozen() -> None:
    notice = KpiUpgradeNoticeV8(
        required=True,
        message="v8 不迁移、不导出 v7 配置，请重新导入资源目录",
        acknowledged_at=None,
    )
    assert notice.required is True
    assert set(KpiUpgradeNoticeV8.model_fields) == {
        "required",
        "message",
        "acknowledged_at",
    }


def test_v8_pending_runtime_manifest_is_exact() -> None:
    spec = _spec()
    pending = json.loads(PENDING_PATH.read_text(encoding="utf-8"))
    expected_operations = sorted(set(V8_OPERATIONS.values()) - IMPLEMENTED_V8_OPERATIONS)
    expected_schemas = sorted(set(V8_SCHEMAS) - IMPLEMENTED_V8_SCHEMAS)
    assert pending["operation_ids"] == expected_operations
    assert pending["component_schemas"] == expected_schemas
    assert validate_pending_manifest(pending, spec, namespace="v8") == []
    assert pending["reason"]
    assert pending["cleared_by"]
