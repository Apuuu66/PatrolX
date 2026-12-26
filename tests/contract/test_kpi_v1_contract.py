"""KPI v1 OpenAPI 契约关键不变量。"""

from __future__ import annotations

from pathlib import Path

import yaml

from app.contract.export import generate_openapi

REPO_ROOT = Path(__file__).resolve().parents[2]


def _contract() -> dict:
    with (REPO_ROOT / "docs/api/openapi.yaml").open(encoding="utf-8") as stream:
        return yaml.safe_load(stream)


def test_kpi_contract_uses_v1_and_matches_runtime() -> None:
    contract = _contract()
    generated = generate_openapi()

    kpi_paths = {path: value for path, value in contract["paths"].items() if path.startswith("/api/v1/kpi")}
    assert kpi_paths
    assert set(kpi_paths) == set(generated["paths"].keys() & set(kpi_paths))
    assert all(path.startswith("/api/v1/kpi") for path in kpi_paths)
    for path, path_item in kpi_paths.items():
        for method, operation in path_item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                assert operation["operationId"] == generated["paths"][path][method]["operationId"]


def test_kpi_pagination_contract_defaults() -> None:
    contract = _contract()
    schemas = contract["components"]["schemas"]
    assert schemas["KpiPage_KpiCandidate_"]["properties"]["page"]["default"] == 1
    assert schemas["KpiPage_KpiCandidate_"]["properties"]["page_size"]["default"] == 10
    assert schemas["KpiUnitMetricPage"]["properties"]["page"]["default"] == 1
    assert schemas["KpiUnitMetricPage"]["properties"]["page_size"]["default"] == 50

    metrics_path = "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/metrics"
    parameters = {item["name"]: item for item in contract["paths"][metrics_path]["get"]["parameters"]}
    assert parameters["page"]["schema"]["default"] == 1
    assert parameters["page_size"]["schema"]["default"] == 50


def test_kpi_error_body_contract() -> None:
    contract = _contract()
    schema = contract["components"]["schemas"]["Error"]
    assert set(schema["required"]) == {"code", "message"}
    assert set(schema["properties"]) == {"code", "message", "detail"}
    assert "null" in schema["properties"]["detail"]["anyOf"][1]["type"]


def test_kpi_accepted_operations_declare_location() -> None:
    contract = _contract()
    accepted_paths = {
        "/api/v1/kpi/candidates/{name_norm}/confirm",
        "/api/v1/kpi/candidates/{name_norm}/ignore",
        "/api/v1/kpi/candidates/{name_norm}/restore",
        "/api/v1/kpi/tags",
        "/api/v1/kpi/imports/units",
        "/api/v1/kpi/imports/name-lookup",
    }
    for path in accepted_paths:
        method = "post"
        responses = contract["paths"][path][method]["responses"]
        assert responses["202"]["headers"]["Location"]["schema"]["type"] == "string"


def test_047_result_contract_has_no_object_page() -> None:
    paths = _contract()["paths"]
    assert "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}" not in paths
    assert "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/metrics" in paths
    assert "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/timeline" in paths
    assert "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/trend" in paths
    schemas = _contract()["components"]["schemas"]
    assert "KpiUnitResult" not in schemas
    assert "KpiUnitResultPage" not in schemas
    assert {"KpiUnitMetricPage", "KpiTimelineResponse", "KpiTrendResponse"} <= set(schemas)


def test_no_retired_kpi_contract_paths() -> None:
    paths = _contract()["paths"]
    assert not any(path.startswith("/api/v7/") or path.startswith("/api/v8/") for path in paths)
