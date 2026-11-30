"""T044：KPI v7 标签字典 API 契约冻结。

独立失败模式：非法颜色、使用中删除冲突、主行为定义被写成可编辑资源。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from app.models.kpi_v7 import KpiTagCreateV7, KpiTagPatchV7

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"

_OPERATIONS: dict[tuple[str, str], str] = {
    ("GET", "/api/v7/kpi/tags"): "listKpiTagsV7",
    ("POST", "/api/v7/kpi/tags"): "createKpiTagV7",
    ("PATCH", "/api/v7/kpi/tags/{tag_id}"): "updateKpiTagV7",
    ("DELETE", "/api/v7/kpi/tags/{tag_id}"): "deleteKpiTagV7",
}


def _spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _schema(name: str) -> dict[str, Any]:
    return _spec()["components"]["schemas"][name]


def test_tag_operation_ids_security_and_status_codes() -> None:
    spec = _spec()
    expected_status = {
        "listKpiTagsV7": ("200", "KpiTagPageV7"),
        "createKpiTagV7": ("201", "KpiTagV7"),
        "updateKpiTagV7": ("200", "KpiTagV7"),
        "deleteKpiTagV7": ("204", None),
    }
    for (method, path), operation_id in _OPERATIONS.items():
        operation = spec["paths"][path][method.lower()]
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"bearerAuth": []}]
        status, schema_name = expected_status[operation_id]
        assert status in operation["responses"], f"{operation_id} 缺少 {status}"
        if schema_name is not None:
            assert operation["responses"][status]["content"]["application/json"]["schema"] == {
                "$ref": f"#/components/schemas/{schema_name}"
            }
    create = spec["paths"]["/api/v7/kpi/tags"]["post"]
    assert create["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/KpiTagCreateV7"
    }
    assert create["parameters"][0]["name"] == "Idempotency-Key"
    assert create["responses"]["409"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Error"}
    delete = spec["paths"]["/api/v7/kpi/tags/{tag_id}"]["delete"]
    assert delete["responses"]["409"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Error"}


def test_tag_dto_and_color_are_frozen() -> None:
    dto = _schema("KpiTagV7")
    expected = {
        "tag_id",
        "code",
        "name",
        "description",
        "color",
        "state",
        "sort_order",
        "usage_count",
        "revision",
        "created_at",
        "updated_at",
    }
    assert set(dto["properties"]) == expected
    assert dto["additionalProperties"] is False
    assert set(dto["required"]) == expected - {"description", "color"}
    color = dto["properties"]["color"]
    assert color["anyOf"][0]["type"] == "string"
    assert color["anyOf"][1]["type"] == "null"
    ref_color = _schema("KpiTagRefV7")["properties"]["color"]
    assert ref_color["anyOf"][0]["pattern"] == "^#[0-9A-Fa-f]{6}$"


def test_tag_create_and_patch_reject_invalid_values() -> None:
    assert KpiTagCreateV7(name="重点标签", color="#ABCDEF").color == "#ABCDEF"
    for bad in ("ABCDEF", "#FFF", "#GGGGGG", "red"):
        try:
            KpiTagCreateV7(name="重点标签", color=bad)
        except ValidationError:
            continue
        raise AssertionError(f"标签颜色未拒绝 {bad!r}")
    for bad_name in ("", "   "):
        try:
            KpiTagCreateV7(name=bad_name)
        except ValidationError:
            continue
        raise AssertionError(f"标签名称未拒绝 {bad_name!r}")
    # 状态变更必须提供原因，避免无审计语义的静默改状态。
    try:
        KpiTagPatchV7(expected_revision=0, state="disabled")
    except ValidationError:
        pass
    else:
        raise AssertionError("标签状态变更未要求 change_reason")


def test_primary_behavior_has_no_write_operation() -> None:
    spec = _spec()
    paths = spec["paths"]
    for path, item in paths.items():
        for method, operation in item.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            assert "primary-behavior" not in path, f"主行为出现写路径: {method} {path}"
            assert "primary_behavior" not in operation.get("operationId", "").lower()
    assert "/api/v7/kpi/primary-behaviors" not in paths
