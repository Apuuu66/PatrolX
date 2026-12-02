"""KPI v8 阈值与基线配置 API。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.kpi_v8.dependencies import require_admin, require_viewer
from app.models.kpi_v8 import (
    KpiBaselineCreateV8,
    KpiBaselinePageV8,
    KpiBaselineSuggestionPageV8,
    KpiBaselineV8,
    KpiThresholdsPutV8,
    KpiThresholdsV8,
)
from app.services.auth import AuthSession
from app.services.kpi_v8 import baseline_service, threshold_service

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_ERROR_REF = {"$ref": "#/components/schemas/Error"}
_THRESHOLDS_REF = {"$ref": "#/components/schemas/KpiThresholdsV8"}
_THRESHOLD_PUT_REF = {"$ref": "#/components/schemas/KpiThresholdsPutV8"}
_BASELINE_REF = {"$ref": "#/components/schemas/KpiBaselineV8"}
_BASELINE_PAGE_REF = {"$ref": "#/components/schemas/KpiBaselinePageV8"}
_BASELINE_CREATE_REF = {"$ref": "#/components/schemas/KpiBaselineCreateV8"}
_SUGGESTION_PAGE_REF = {"$ref": "#/components/schemas/KpiBaselineSuggestionPageV8"}
_DEFAULT_ERROR_RESPONSE = {
    "description": "未预期错误",
    "content": {"application/json": {"schema": _ERROR_REF}},
}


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


@router.get(
    "/thresholds",
    operation_id="getKpiThresholdsV8",
    response_model=KpiThresholdsV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {"description": "阈值配置", "content": {"application/json": {"schema": _THRESHOLDS_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def get_kpi_thresholds_v8(user: AuthSession = Depends(require_viewer)) -> KpiThresholdsV8:
    """返回当前生效阈值配置；未托管时返回预置视图。"""
    return threshold_service.get_thresholds()


@router.put(
    "/thresholds",
    operation_id="putKpiThresholdsV8",
    response_model=KpiThresholdsV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _THRESHOLD_PUT_REF}},
        },
        "responses": {
            "200": {"description": "阈值配置已保存", "content": {"application/json": {"schema": _THRESHOLDS_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
            "409": _error_response("kpi_config_version_conflict", "阈值配置版本冲突"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def put_kpi_thresholds_v8(
    request: KpiThresholdsPutV8,
    user: AuthSession = Depends(require_admin),
) -> KpiThresholdsV8:
    """管理员整体保存阈值配置。"""
    return threshold_service.put_thresholds(request, actor=user.username)


@router.get(
    "/baselines",
    operation_id="listKpiBaselinesV8",
    response_model=KpiBaselinePageV8,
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
            {"name": "version", "in": "query", "required": False, "schema": {"type": "string"}},
            {"name": "unit_id", "in": "query", "required": False, "schema": {"type": "string"}},
        ],
        "responses": {
            "200": {"description": "基线分页", "content": {"application/json": {"schema": _BASELINE_PAGE_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def list_kpi_baselines_v8(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    version: str | None = None,
    unit_id: str | None = None,
    user: AuthSession = Depends(require_viewer),
) -> KpiBaselinePageV8:
    """分页读取长期基线。"""
    return baseline_service.list_baselines(version=version, unit_id=unit_id, page=page, page_size=page_size)


@router.post(
    "/baselines",
    operation_id="createKpiBaselineV8",
    response_model=KpiBaselineV8,
    status_code=201,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": _BASELINE_CREATE_REF}},
        },
        "responses": {
            "201": {"description": "基线已创建", "content": {"application/json": {"schema": _BASELINE_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
            "409": _error_response("kpi_baseline_conflict", "基线身份冲突"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def create_kpi_baseline_v8(
    request: KpiBaselineCreateV8,
    user: AuthSession = Depends(require_admin),
) -> KpiBaselineV8:
    """管理员创建或采纳基线。"""
    return baseline_service.create_baseline(request, actor=user.username)


@router.get(
    "/baselines/suggestions",
    operation_id="listKpiBaselineSuggestionsV8",
    response_model=KpiBaselineSuggestionPageV8,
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
            {"name": "version", "in": "query", "required": False, "schema": {"type": "string"}},
            {"name": "unit_id", "in": "query", "required": False, "schema": {"type": "string"}},
        ],
        "responses": {
            "200": {"description": "基线建议分页", "content": {"application/json": {"schema": _SUGGESTION_PAGE_REF}}},
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def list_kpi_baseline_suggestions_v8(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    version: str | None = None,
    unit_id: str | None = None,
    user: AuthSession = Depends(require_viewer),
) -> KpiBaselineSuggestionPageV8:
    """读取最近任务导出的基线建议。"""
    return baseline_service.list_suggestions(page=page, page_size=page_size, version=version, unit_id=unit_id)
