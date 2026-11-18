"""041 KPI 结果工作台 v6 契约守卫。"""

from functools import cache
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.main import app
from app.services import kpi_workbench

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "docs" / "api" / "openapi.yaml"

_EXPECTED_V6_OPERATIONS = {
    ("/api/v6/kpi/tasks/{task_id}/summary", "get"),
    ("/api/v6/kpi/tasks/{task_id}/metrics", "get"),
    (
        "/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/evidence",
        "get",
    ),
    (
        "/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/technical-analysis",
        "get",
    ),
    ("/api/v6/kpi/team-focus/{network_element_type}", "get"),
    ("/api/v6/kpi/team-focus/{network_element_type}", "patch"),
    ("/api/v6/kpi/measurement-units", "get"),
    ("/api/v6/kpi/measurement-units/{network_element_type}/{measurement_unit_id}", "get"),
    ("/api/v6/kpi/measurement-units/{network_element_type}/{measurement_unit_id}", "patch"),
    ("/api/v6/kpi/measurement-bindings", "get"),
    ("/api/v6/kpi/measurement-bindings/{network_element_type}/{binding_id}", "patch"),
    ("/api/v6/kpi/legacy-recovery-audits", "get"),
    ("/api/v6/kpi/legacy-recovery-audits/retry", "post"),
    ("/api/v6/kpi/pending-attributions", "get"),
    ("/api/v6/kpi/pending-attributions/{pending_id}/resolve", "post"),
    ("/api/v6/kpi/maintenance-operations/{operation_id}", "get"),
    ("/api/v6/kpi/rule-network-assignments", "get"),
    ("/api/v6/kpi/rule-network-assignments/batch", "post"),
    ("/api/v6/kpi/rule-network-assignments/audits", "get"),
    ("/api/v6/kpi/rule-network-assignments/{rule_code}", "patch"),
    ("/api/v3/tasks", "post"),
}


@cache
def _load_contract() -> dict:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _resolve(contract: dict, value: dict) -> dict:
    ref = value.get("$ref")
    if not isinstance(ref, str):
        return value
    current: object = contract
    for part in ref.removeprefix("#/").split("/"):
        current = current[part.replace("~1", "/").replace("~0", "~")]
    assert isinstance(current, dict)
    return current


def _response_error_codes(contract: dict, operation: dict, status: str) -> set[str]:
    response = _resolve(contract, operation["responses"][status])
    content = response.get("content", {}).get("application/json", {})
    schema = _resolve(contract, content.get("schema", {}))
    assert schema.get("type") == "object", schema
    assert {"code", "message"} <= set(schema.get("properties", {})), schema
    assert set(schema.get("required", [])) == {"code", "message"}, schema
    return {
        example["value"]["code"]
        for example in content.get("examples", {}).values()
        if isinstance(example.get("value"), dict) and "code" in example["value"]
    }


def test_v6_contract_exposes_all_planned_v6_operations() -> None:
    contract = _load_contract()
    missing = sorted(
        f"{method.upper()} {path}"
        for path, method in _EXPECTED_V6_OPERATIONS
        if method not in contract.get("paths", {}).get(path, {})
    )
    assert missing == []


def test_v6_contract_has_governed_errors_pagination_and_created_responses() -> None:
    contract = _load_contract()
    error = contract["components"]["schemas"]["Error"]
    assert set(error["properties"]) == {"code", "message", "detail"}
    assert set(error["required"]) == {"code", "message"}

    for schema_name in (
        "KpiTeamFocusPageV6",
        "KpiMetricResultPageV6",
        "KpiMeasurementUnitPageV6",
        "KpiMeasurementBindingPageV6",
        "KpiRuleNetworkAssignmentPageV6",
    ):
        schema = contract["components"]["schemas"][schema_name]
        assert {"page", "page_size", "total"} <= set(schema["properties"]), schema_name
        assert {"page", "page_size", "total"} <= set(schema["required"]), schema_name

    for path in ("/api/v3/tasks", "/api/v2/tasks/{task_id}/rebuild"):
        operation = contract["paths"][path]["post"]
        assert "202" in operation["responses"]
        response = _resolve(contract, operation["responses"]["202"])
        assert "Location" in response.get("headers", {}), path


def test_kpi_evidence_source_preserves_all_raw_source_column_names() -> None:
    contract = _load_contract()
    sources = contract["components"]["schemas"]["KpiMetricEvidenceV6"]["properties"]["sources"]
    source_schema = _resolve(contract, sources["items"])

    assert "raw_source_names" in source_schema["properties"]
    assert source_schema["properties"]["raw_source_names"]["type"] == "array"
    assert source_schema["properties"]["raw_source_names"]["items"]["type"] == "string"
    assert {"file", "raw_source_names"} <= set(source_schema["required"])


def test_team_focus_patch_declares_both_atomic_conflicts() -> None:
    contract = _load_contract()
    operation = contract["paths"]["/api/v6/kpi/team-focus/{network_element_type}"]["patch"]
    response = _resolve(contract, operation["responses"]["409"])
    content = response["content"]["application/json"]
    examples = content.get("examples", {})
    codes = {item["value"]["code"] for item in examples.values()}
    assert codes == {"task_result_requires_rebuild", "team_focus_revision_conflict"}
    schema = _resolve(contract, content["schema"])
    assert {"code", "message"} <= set(schema["properties"])


def test_v5_contract_is_frozen_and_legacy_entries_are_deprecated() -> None:
    contract = _load_contract()
    schemas = contract["components"]["schemas"]

    request = schemas["KpiMeasurementBindingBatchConfirmRequest"]
    assert set(request["required"]) == {"binding_ids"}
    assert request["properties"]["binding_ids"]["type"] == "array"
    response = schemas["KpiMeasurementBindingBatchConfirmResponse"]
    assert set(response["required"]) == {"total", "succeeded", "failed", "items"}

    assert contract["paths"]["/api/v5/kpi/measurement-bindings/batch-confirm"]["post"]["deprecated"] is True
    for path in ("/api/v2/inspector-states", "/api/v2/inspector-states/{rule_code}/enabled"):
        operations = contract["paths"][path]
        assert all(
            operation.get("deprecated") is True
            for method, operation in operations.items()
            if method in {"get", "put", "post", "patch", "delete"}
        )


_EVIDENCE_UNAVAILABLE_REASONS = {"file_missing", "file_corrupt", "read_failed"}
_EVIDENCE_UNAVAILABLE_BASE_URL = "/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}"


def _unavailable_detail_payload(
    reason: str,
    *,
    task_id: str = "contract-task",
    measurement_unit_id: str = "contract-unit",
    metric_resource_id: str = "contract-metric",
) -> dict[str, object]:
    return {
        "reason": reason,
        "retryable": reason == "read_failed",
        "recovery_hint": {
            "file_missing": "请重新上传数据包或重建该任务以生成 KPI 明细",
            "file_corrupt": "KPI 明细文件已损坏，请重建该任务",
            "read_failed": "暂时无法读取 KPI 明细，请稍后重试",
        }[reason],
        "task_id": task_id,
        "measurement_unit_id": measurement_unit_id,
        "metric_resource_id": metric_resource_id,
    }


def _empty_active_generation_evidence_payload() -> dict[str, object]:
    return {
        "task_id": "contract-task",
        "network_element_type": "UMF",
        "measurement_unit_id": "contract-unit",
        "metric_resource_id": "contract-metric",
        "metric": {
            "name": "合成空 generation 指标",
            "role": "base",
            "is_percentage": False,
            "daily_aggregation": "latest",
            "current_status": "unable_to_judge",
            "trend_status": "no_baseline",
        },
        "current": {
            "date": "2026-11-05",
            "value": None,
            "numerator": None,
            "denominator": None,
            "valid_count": 0,
            "status": "no_data",
        },
        "previous": None,
        "change_value": None,
        "change_unit": None,
        "reason": None,
        "reason_codes": [],
        "valid_count": 0,
        "current_threshold": {
            "direction": "neutral",
            "warning_threshold": None,
            "critical_threshold": None,
            "source": "missing",
        },
        "change_threshold": None,
        "components": [],
        "groups": [],
        "seven_day_trend": [],
        "sources": [],
        "config_snapshot": None,
    }


def test_kpi_evidence_unavailable_has_strict_error_contract() -> None:
    contract = _load_contract()
    schemas = contract["components"]["schemas"]
    reason_schema = schemas["KpiEvidenceUnavailableReason"]
    detail_schema = schemas["KpiEvidenceUnavailableDetail"]
    error_schema = schemas["KpiEvidenceUnavailableError"]

    assert set(reason_schema["enum"]) == _EVIDENCE_UNAVAILABLE_REASONS
    assert set(schemas["KpiTechnicalAnalysisV6"]["required"]) >= {
        "task_id",
        "measurement_unit_id",
        "metric_resource_id",
        "generated_at",
        "cross_task_history",
        "version_comparisons",
    }
    assert detail_schema["additionalProperties"] is False
    assert set(detail_schema["required"]) == {
        "reason",
        "retryable",
        "recovery_hint",
        "task_id",
        "measurement_unit_id",
        "metric_resource_id",
    }
    assert detail_schema["properties"]["recovery_hint"]["minLength"] == 1
    assert detail_schema["properties"]["recovery_hint"]["maxLength"] == 256
    assert detail_schema["properties"]["task_id"]["maxLength"] == 64
    assert detail_schema["properties"]["measurement_unit_id"]["maxLength"] == 128
    assert detail_schema["properties"]["metric_resource_id"]["maxLength"] == 128
    assert error_schema["additionalProperties"] is False
    assert error_schema["properties"]["code"]["const"] == "kpi_evidence_unavailable"
    assert set(error_schema["required"]) == {"code", "message", "detail"}


def test_kpi_evidence_unavailable_models_enforce_reason_matrix() -> None:
    from pydantic import ValidationError

    from app.models import kpi_v6 as schemas

    assert {item.value for item in schemas.KpiEvidenceUnavailableReason} == _EVIDENCE_UNAVAILABLE_REASONS

    for reason in _EVIDENCE_UNAVAILABLE_REASONS:
        detail = schemas.KpiEvidenceUnavailableDetail(
            **_unavailable_detail_payload(reason),
        )
        assert detail.model_dump() == _unavailable_detail_payload(reason)

    valid_detail = _unavailable_detail_payload("read_failed")
    with pytest.raises(ValidationError, match="read_failed"):
        schemas.KpiEvidenceUnavailableDetail(**{**valid_detail, "reason": "file_missing"})
    with pytest.raises(ValidationError, match="retryable"):
        schemas.KpiEvidenceUnavailableDetail(**{**valid_detail, "retryable": False})
    with pytest.raises(ValidationError):
        schemas.KpiEvidenceUnavailableDetail(
            **_unavailable_detail_payload("file_missing"),
            unexpected="rejected",
        )

    error = schemas.KpiEvidenceUnavailableError(
        code="kpi_evidence_unavailable",
        message="指标证据当前不可用",
        detail=detail,
    )
    assert error.model_dump() == {
        "code": "kpi_evidence_unavailable",
        "message": "指标证据当前不可用",
        "detail": detail.model_dump(),
    }
    with pytest.raises(ValidationError):
        schemas.KpiEvidenceUnavailableError(
            code="wrong_code",
            message="指标证据当前不可用",
            detail=detail,
        )
    with pytest.raises(ValidationError):
        schemas.KpiEvidenceUnavailableError(
            code="kpi_evidence_unavailable",
            message="指标证据当前不可用",
            detail=detail,
            unexpected="rejected",
        )


def test_kpi_technical_analysis_contract_reports_point_data_availability() -> None:
    contract = _load_contract()
    schema = contract["components"]["schemas"]["KpiTechnicalAnalysisV6"]

    assert {"point_data_available", "point_data_unavailable_reason"} <= set(schema["required"])
    assert set(schema["required"]) >= {
        "task_id",
        "measurement_unit_id",
        "metric_resource_id",
        "generated_at",
        "cross_task_history",
        "version_comparisons",
    }
    assert schema["properties"]["point_data_available"]["type"] == "boolean"
    reason_schema = _resolve(contract, schema["properties"]["point_data_unavailable_reason"]["anyOf"][0])
    assert set(reason_schema["enum"]) == _EVIDENCE_UNAVAILABLE_REASONS

    from pydantic import ValidationError

    from app.models import kpi_v6 as schemas

    base = {
        "task_id": "contract-task",
        "measurement_unit_id": "contract-unit",
        "metric_resource_id": "contract-metric",
        "generated_at": "2026-11-05T08:00:00+00:00",
        "cross_task_history": [],
        "version_comparisons": [],
    }

    available = schemas.KpiTechnicalAnalysisV6(
        **base,
        point_data_available=True,
        point_data_unavailable_reason=None,
    )
    assert available.point_data_available is True
    assert available.point_data_unavailable_reason is None

    for reason in _EVIDENCE_UNAVAILABLE_REASONS:
        degraded = schemas.KpiTechnicalAnalysisV6(
            **base,
            point_data_available=False,
            point_data_unavailable_reason=reason,
        )
        assert degraded.point_data_available is False
        assert degraded.point_data_unavailable_reason == reason

    with pytest.raises(ValidationError):
        schemas.KpiTechnicalAnalysisV6(
            **base,
            point_data_available=True,
            point_data_unavailable_reason="file_missing",
        )
    with pytest.raises(ValidationError):
        schemas.KpiTechnicalAnalysisV6(
            **base,
            point_data_available=False,
            point_data_unavailable_reason=None,
        )


def test_kpi_evidence_unavailable_is_declared_on_evidence_route_only() -> None:
    evidence_path = "/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/evidence"
    analysis_path = evidence_path.removesuffix("/evidence") + "/technical-analysis"
    contract = _load_contract()
    evidence_operation = contract["paths"][evidence_path]["get"]
    analysis_operation = contract["paths"][analysis_path]["get"]

    evidence_ref = evidence_operation["responses"]["424"]["$ref"]
    assert evidence_ref == "#/components/responses/EvidenceUnavailable"
    evidence_schema = _resolve(
        contract,
        _resolve(contract, evidence_operation["responses"]["424"])["content"]["application/json"]["schema"],
    )
    assert evidence_schema == contract["components"]["schemas"]["KpiEvidenceUnavailableError"]
    assert "424" not in analysis_operation["responses"]
    assert "409" in evidence_operation["responses"]
    assert "409" in analysis_operation["responses"]

    app_contract = app.openapi()
    assert app_contract["paths"][evidence_path]["get"]["responses"]["409"]["$ref"] == (
        "#/components/responses/TaskResultRequiresRebuild"
    )
    assert app_contract["paths"][evidence_path]["get"]["responses"]["424"]["$ref"] == (
        "#/components/schemas/KpiEvidenceUnavailableError"
    )
    assert app_contract["paths"][analysis_path]["get"]["responses"]["409"]["$ref"] == (
        "#/components/responses/TaskResultRequiresRebuild"
    )
    assert "424" not in app_contract["paths"][analysis_path]["get"]["responses"]


def test_rebuild_and_unavailable_errors_are_returned_by_kpi_routes(
    monkeypatch: pytest.MonkeyPatch,
    isolated_db: Path,
) -> None:
    del isolated_db
    evidence_url = (
        _EVIDENCE_UNAVAILABLE_BASE_URL.format(
            task_id="contract-task",
            measurement_unit_id="contract-unit",
            metric_resource_id="contract-metric",
        )
        + "/evidence"
    )
    analysis_url = evidence_url.removesuffix("/evidence") + "/technical-analysis"

    rebuild = kpi_workbench.KpiWorkbenchResultRequiresRebuild()
    monkeypatch.setattr(
        kpi_workbench, "get_kpi_metric_evidence", lambda *_args, **_kwargs: (_ for _ in ()).throw(rebuild)
    )
    monkeypatch.setattr(
        kpi_workbench,
        "get_kpi_metric_technical_analysis",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(rebuild),
    )
    with TestClient(app) as client:
        evidence_response = client.get(evidence_url)
        analysis_response = client.get(analysis_url)
    assert evidence_response.status_code == 409, evidence_response.text
    assert evidence_response.json()["code"] == "task_result_requires_rebuild"
    assert analysis_response.status_code == 409, analysis_response.text
    assert analysis_response.json()["code"] == "task_result_requires_rebuild"


def test_evidence_unavailable_reason_matrix_is_preserved_by_route(
    monkeypatch: pytest.MonkeyPatch,
    isolated_db: Path,
) -> None:
    del isolated_db
    evidence_url = (
        _EVIDENCE_UNAVAILABLE_BASE_URL.format(
            task_id="contract-task",
            measurement_unit_id="contract-unit",
            metric_resource_id="contract-metric",
        )
        + "/evidence"
    )

    for reason in _EVIDENCE_UNAVAILABLE_REASONS:

        def raise_unavailable(
            *_args: object,
            current_reason: str = reason,
            **_kwargs: object,
        ) -> object:
            raise kpi_workbench.KpiWorkbenchError(
                "kpi_evidence_unavailable",
                "指标证据当前不可用",
                424,
                _unavailable_detail_payload(current_reason),
            )

        monkeypatch.setattr(kpi_workbench, "get_kpi_metric_evidence", raise_unavailable)
        with TestClient(app) as client:
            response = client.get(evidence_url)

        assert response.status_code == 424, response.text
        assert response.json()["code"] == "kpi_evidence_unavailable"
        assert response.json()["detail"] == _unavailable_detail_payload(reason)


def test_empty_active_generation_and_degraded_analysis_return_success(
    monkeypatch: pytest.MonkeyPatch,
    isolated_db: Path,
) -> None:
    del isolated_db
    evidence_url = (
        _EVIDENCE_UNAVAILABLE_BASE_URL.format(
            task_id="contract-task",
            measurement_unit_id="contract-unit",
            metric_resource_id="contract-metric",
        )
        + "/evidence"
    )
    analysis_url = evidence_url.removesuffix("/evidence") + "/technical-analysis"

    monkeypatch.setattr(
        kpi_workbench,
        "get_kpi_metric_evidence",
        lambda *_args, **_kwargs: _empty_active_generation_evidence_payload(),
    )

    def degraded_analysis(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {
            "task_id": "contract-task",
            "measurement_unit_id": "contract-unit",
            "metric_resource_id": "contract-metric",
            "generated_at": "2026-11-05T08:00:00+00:00",
            "cross_task_history": [],
            "version_comparisons": [],
            "point_data_available": False,
            "point_data_unavailable_reason": "file_missing",
        }

    monkeypatch.setattr(kpi_workbench, "get_kpi_metric_technical_analysis", degraded_analysis)

    with TestClient(app) as client:
        evidence_response = client.get(evidence_url)
        analysis_response = client.get(analysis_url)

    assert evidence_response.status_code == 200, evidence_response.text
    assert evidence_response.json()["groups"] == []
    assert evidence_response.json()["sources"] == []
    assert analysis_response.status_code == 200, analysis_response.text
    assert analysis_response.json()["point_data_available"] is False
    assert analysis_response.json()["point_data_unavailable_reason"] == "file_missing"
