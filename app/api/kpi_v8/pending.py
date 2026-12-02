"""KPI v8 待处理项 API。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.api.kpi_v8.dependencies import require_admin, require_viewer
from app.models.kpi_v8 import (
    KpiPendingItemV8,
    KpiPendingKindV8,
    KpiPendingPageV8,
    KpiPendingResolveV8,
    KpiPendingStatusV8,
)
from app.services.auth import AuthSession
from app.services.kpi_v8 import pending as pending_service

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_ERROR_REF = {"$ref": "#/components/schemas/Error"}


def _error_response(code: str, message: str, detail: object | None = None) -> dict[str, object]:
    """按统一错误契约生成响应示例。"""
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


@router.get(
    "/pending",
    operation_id="listKpiPendingItemsV8",
    response_model=KpiPendingPageV8,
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
            {
                "name": "kind",
                "in": "query",
                "required": False,
                "schema": {
                    "enum": ["unrecognized_unit", "metric_conflict", "discovered_metric", "format_error"],
                },
            },
            {"name": "status", "in": "query", "required": False, "schema": {"enum": ["open", "resolved", "ignored"]}},
        ],
        "responses": {
            "200": {
                "description": "待处理项分页",
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/KpiPendingPageV8"}}},
            },
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def list_kpi_pending_items_v8(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    kind: KpiPendingKindV8 | None = None,
    status: KpiPendingStatusV8 | None = None,
    user: AuthSession = Depends(require_viewer),
) -> KpiPendingPageV8:
    """分页读取跨任务去重后的待处理项。"""
    return pending_service.list_pending_items(page=page, page_size=page_size, kind=kind, status=status)


@router.post(
    "/pending/{item_id}/resolve",
    operation_id="resolveKpiPendingItemV8",
    response_model=KpiPendingItemV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {
                "description": "待处理项已更新",
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/KpiPendingItemV8"}}},
            },
            "400": _error_response("kpi_pending_resolve_invalid", "确认请求非法"),
            "401": _error_response("unauthorized", "认证失败"),
            "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
            "404": _error_response("kpi_pending_not_found", "待处理项不存在"),
            "409": _error_response("kpi_pending_conflict", "待处理项已被处理"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def resolve_kpi_pending_item_v8(
    item_id: str,
    request: KpiPendingResolveV8,
    user: AuthSession = Depends(require_admin),
) -> KpiPendingItemV8 | JSONResponse:
    """确认指标冲突或忽略可忽略的待处理项。"""
    return pending_service.resolve_pending_item(item_id, request, actor=user.username, request_id=None)
