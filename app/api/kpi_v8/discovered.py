"""KPI v8 发现指标治理 API。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.kpi_v8.dependencies import require_admin, require_viewer
from app.models.kpi_v8 import (
    KpiDiscoveredMetricPageV8,
    KpiDiscoveredMetricPatchV8,
    KpiDiscoveredMetricV8,
)
from app.services.auth import AuthSession
from app.services.kpi_v8 import discovered as discovered_service

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_PAGE_REF = {"$ref": "#/components/schemas/KpiDiscoveredMetricPageV8"}
_ITEM_REF = {"$ref": "#/components/schemas/KpiDiscoveredMetricV8"}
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


@router.get(
    "/metrics/discovered",
    operation_id="listKpiDiscoveredMetricsV8",
    response_model=KpiDiscoveredMetricPageV8,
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
            {"name": "only_stale", "in": "query", "required": False, "schema": {"type": "boolean"}},
            {"name": "keyword", "in": "query", "required": False, "schema": {"type": "string"}},
        ],
        "responses": {
            "200": {"description": "发现指标分页", "content": {"application/json": {"schema": _PAGE_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def list_kpi_discovered_metrics_v8(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    only_stale: bool = False,
    keyword: str | None = None,
    user: AuthSession = Depends(require_viewer),
) -> KpiDiscoveredMetricPageV8:
    """分页读取长期发现指标。"""
    return discovered_service.list_discovered_metrics(
        keyword=keyword,
        only_stale=only_stale,
        page=page,
        page_size=page_size,
    )


@router.patch(
    "/metrics/discovered/{source_column_key}",
    operation_id="patchKpiDiscoveredMetricV8",
    response_model=KpiDiscoveredMetricV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {"description": "发现指标已更新", "content": {"application/json": {"schema": _ITEM_REF}}},
            "400": _error_response("kpi_discovered_metric_invalid", "发现指标治理请求无效"),
            "401": _error_response("unauthorized", "认证失败"),
            "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
            "404": _error_response("kpi_discovered_metric_not_found", "发现指标不存在"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def patch_kpi_discovered_metric_v8(
    source_column_key: str,
    request: KpiDiscoveredMetricPatchV8,
    user: AuthSession = Depends(require_admin),
) -> KpiDiscoveredMetricV8:
    """更新发现指标忽略状态或管理员显式主行为。"""
    return discovered_service.patch_discovered_metric(
        source_column_key,
        request,
        actor=user.username,
        request_id=None,
    )
