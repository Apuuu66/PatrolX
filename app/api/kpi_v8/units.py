"""KPI v8 动态测量单元与列治理 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.kpi_v8.dependencies import require_admin, require_viewer
from app.models.kpi_v8 import (
    KpiMeasurementUnitCreateV8,
    KpiMeasurementUnitPageV8,
    KpiMeasurementUnitPatchV8,
    KpiMeasurementUnitV8,
)
from app.services.auth import AuthSession
from app.services.kpi_v8 import column_ignore
from app.services.kpi_v8 import units as units_service

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_ITEM_REF = {"$ref": "#/components/schemas/KpiMeasurementUnitV8"}
_ERROR_REF = {"$ref": "#/components/schemas/Error"}


def _error_response(code: str, message: str, detail: object | None = None) -> dict[str, object]:
    return {
        "description": message,
        "content": {
            "application/json": {
                "schema": _ERROR_REF,
                "examples": {code: {"value": {"code": code, "message": message, "detail": detail}}},
            }
        },
    }


_DEFAULT_ERROR_RESPONSE = {
    "description": "未预期错误",
    "content": {"application/json": {"schema": _ERROR_REF}},
}

_UNIT_REF = {"$ref": "#/components/schemas/KpiMeasurementUnitV8"}
_PAGE_REF = {"$ref": "#/components/schemas/KpiMeasurementUnitPageV8"}
_CREATE_REF = {"$ref": "#/components/schemas/KpiMeasurementUnitCreateV8"}
_PATCH_REF = {"$ref": "#/components/schemas/KpiMeasurementUnitPatchV8"}


def _unit_responses(*, include_conflict: bool = True, include_not_found: bool = True) -> dict[str, object]:
    responses: dict[str, object] = {
        "401": _error_response("unauthorized", "认证失败"),
        "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
        "409": _error_response("kpi_unit_conflict", "测量单元编码或片段冲突"),
    }
    if include_not_found:
        responses["404"] = _error_response("kpi_unit_not_found", "测量单元不存在")
    if not include_conflict:
        responses.pop("409")
    return responses


def _column_responses() -> dict[str, object]:
    return {
        "200": {"description": "指标列治理已生效", "content": {"application/json": {"schema": _ITEM_REF}}},
        "401": _error_response("unauthorized", "认证失败"),
        "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
        "404": _error_response("kpi_unit_not_found", "测量单元不存在"),
        "409": _error_response("kpi_column_conflict", "指标列配置冲突"),
        "default": _DEFAULT_ERROR_RESPONSE,
    }


@router.put(
    "/measurement-units/{unit_id}/columns/{column_key}/ignore",
    operation_id="ignoreKpiUnitColumnV8",
    response_model=KpiMeasurementUnitV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": _column_responses(),
    },
)
def ignore_kpi_unit_column_v8(
    unit_id: str,
    column_key: str,
    user: AuthSession = Depends(require_admin),
) -> KpiMeasurementUnitV8:
    """忽略一个测量单元观测列；后续任务持续生效。"""
    return column_ignore.set_column_ignored(
        unit_id,
        column_key,
        ignored=True,
        actor=user.username,
        request_id=None,
    )


@router.delete(
    "/measurement-units/{unit_id}/columns/{column_key}/ignore",
    operation_id="restoreKpiUnitColumnV8",
    response_model=KpiMeasurementUnitV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": _column_responses(),
    },
)
def restore_kpi_unit_column_v8(
    unit_id: str,
    column_key: str,
    user: AuthSession = Depends(require_admin),
) -> KpiMeasurementUnitV8:
    """恢复一个测量单元观测列参与后续判定。"""
    return column_ignore.set_column_ignored(
        unit_id,
        column_key,
        ignored=False,
        actor=user.username,
        request_id=None,
    )


@router.get(
    "/measurement-units",
    operation_id="listKpiMeasurementUnitsV8",
    response_model=KpiMeasurementUnitPageV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "parameters": [
            {
                "name": "page",
                "in": "query",
                "required": False,
                "schema": {"type": "integer", "minimum": 1, "default": 1},
            },
            {
                "name": "page_size",
                "in": "query",
                "required": False,
                "schema": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            {"name": "enabled", "in": "query", "required": False, "schema": {"type": "boolean"}},
            {"name": "keyword", "in": "query", "required": False, "schema": {"type": "string"}},
        ],
        "responses": {
            "200": {"description": "测量单元分页", "content": {"application/json": {"schema": _PAGE_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def list_kpi_measurement_units_v8(
    page: int = 1,
    page_size: int = 50,
    enabled: bool | None = None,
    keyword: str | None = None,
    user: AuthSession = Depends(require_viewer),
) -> KpiMeasurementUnitPageV8:
    """返回预置、导入和人工新增的动态测量单元。"""
    return units_service.list_units(
        enabled=enabled,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/measurement-units",
    operation_id="createKpiMeasurementUnitV8",
    response_model=KpiMeasurementUnitV8,
    status_code=201,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _CREATE_REF}},
        },
        "responses": {
            "201": {"description": "测量单元已创建", "content": {"application/json": {"schema": _UNIT_REF}}},
            **_unit_responses(include_not_found=False),
        },
    },
)
def create_kpi_measurement_unit_v8(
    request: KpiMeasurementUnitCreateV8,
    user: AuthSession = Depends(require_admin),
) -> KpiMeasurementUnitV8:
    """管理员显式新增测量单元，前端可从待处理项预填字段。"""
    return units_service.create_unit(request, actor=user.username)


@router.get(
    "/measurement-units/{unit_id}",
    operation_id="getKpiMeasurementUnitV8",
    response_model=KpiMeasurementUnitV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {"description": "测量单元详情", "content": {"application/json": {"schema": _UNIT_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "404": _error_response("kpi_unit_not_found", "测量单元不存在"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def get_kpi_measurement_unit_v8(
    unit_id: str,
    user: AuthSession = Depends(require_viewer),
) -> KpiMeasurementUnitV8:
    """返回测量单元详情与最近任务观测列。"""
    return units_service.get_unit(unit_id)


@router.patch(
    "/measurement-units/{unit_id}",
    operation_id="updateKpiMeasurementUnitV8",
    response_model=KpiMeasurementUnitV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _PATCH_REF}},
        },
        "responses": {
            "200": {"description": "测量单元已更新", "content": {"application/json": {"schema": _UNIT_REF}}},
            **_unit_responses(),
        },
    },
)
def update_kpi_measurement_unit_v8(
    unit_id: str,
    request: KpiMeasurementUnitPatchV8,
    user: AuthSession = Depends(require_admin),
) -> KpiMeasurementUnitV8:
    """更新片段覆盖与单元启停；只影响后续任务。"""
    return units_service.update_unit(unit_id, request, actor=user.username)
