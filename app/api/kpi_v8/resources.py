"""KPI v8 资源目录与导入 API。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from app.api.errors import AppError
from app.api.kpi_v8.dependencies import require_admin, require_viewer
from app.models.kpi_v8 import (
    KpiResourceImportResultV8,
    KpiResourcePageV8,
    KpiResourceTypeV8,
)
from app.services.auth import AuthSession
from app.services.kpi_v8 import resources as resources_service

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_RESULT_REF = {"$ref": "#/components/schemas/KpiResourceImportResultV8"}
_PAGE_REF = {"$ref": "#/components/schemas/KpiResourcePageV8"}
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


_CONFLICT_CODES = {
    "duplicate_resource_conflict",
    "resource_code_conflict",
    "semantic_key_conflict",
    "managed_resource_conflict",
}


def _raise_import_errors(result: KpiResourceImportResultV8) -> None:
    """将导入失败结果映射为统一 API 错误。"""
    if result.status != "failed":
        return
    codes = {error.code for error in result.errors}
    is_conflict = bool(codes & _CONFLICT_CODES)
    raise AppError(
        "kpi_resource_conflict" if is_conflict else "kpi_resource_import_invalid",
        "资源标识或语义键冲突" if is_conflict else "CSV 结构或字段非法",
        409 if is_conflict else 400,
        {"errors": [error.model_dump(mode="json") for error in result.errors]},
    )


async def _read_import_request(request: Request) -> tuple[bytes, str]:
    """读取 multipart 中的 CSV 与导入模式。"""
    try:
        form = await request.form()
    except Exception as exc:
        raise AppError("validation_error", "请求参数校验失败", 422) from exc
    mode = str(form.get("mode") or "").strip().lower()
    if mode not in {"preview", "commit"}:
        raise AppError("validation_error", "导入模式必须是 preview 或 commit", 422)
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        raise AppError("validation_error", "缺少资源目录 CSV 文件", 422)
    payload = await upload.read()
    if not payload:
        raise AppError("validation_error", "资源目录 CSV 不能为空", 422)
    return payload, mode


@router.post(
    "/resources/import",
    operation_id="importKpiResourcesV8",
    response_model=KpiResourceImportResultV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "requestBody": {
            "required": True,
            "content": {"multipart/form-data": {"schema": {"type": "string", "format": "binary"}}},
        },
        "responses": {
            "200": {"description": "资源导入预览结果", "content": {"application/json": {"schema": _RESULT_REF}}},
            "202": {
                "description": "资源导入已提交",
                "headers": {"Location": {"description": "导入事件查询地址", "schema": {"type": "string"}}},
                "content": {"application/json": {"schema": _RESULT_REF}},
            },
            "400": _error_response("kpi_resource_import_invalid", "CSV 结构或字段非法"),
            "401": _error_response("unauthorized", "认证失败"),
            "403": _error_response("forbidden", "权限不足"),
            "409": _error_response("kpi_resource_conflict", "资源标识或语义键冲突"),
            "422": _error_response("validation_error", "请求参数非法"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
async def import_kpi_resources_v8(
    request: Request,
    user: AuthSession = Depends(require_admin),
) -> KpiResourceImportResultV8 | JSONResponse:
    """预览或提交资源目录 CSV 导入。"""
    payload, mode = await _read_import_request(request)
    result = resources_service.import_resources(
        resources_service.runtime_engine(), payload, mode=mode, actor=user.username
    )
    _raise_import_errors(result)
    if mode == "commit":
        return JSONResponse(
            status_code=202,
            content=result.model_dump(mode="json"),
            headers={"Location": f"/api/v8/kpi/import-events/{result.event_id}"},
        )
    return result


@router.get(
    "/import-events/{event_id}",
    operation_id="getKpiImportEventV8",
    response_model=KpiResourceImportResultV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {"description": "导入事件结果", "content": {"application/json": {"schema": _RESULT_REF}}},
            "404": _error_response("kpi_resource_not_found", "资源不存在", {"resource_id": "MU_1"}),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def get_kpi_import_event_v8(event_id: str, user: AuthSession = Depends(require_viewer)) -> KpiResourceImportResultV8:
    """读取导入事件结果快照。"""
    result = resources_service.get_import_result(resources_service.runtime_engine(), event_id)
    if result is None:
        raise AppError("kpi_resource_not_found", "导入事件不存在", 404, {"event_id": event_id})
    return result


@router.get(
    "/resources",
    operation_id="listKpiResourcesV8",
    response_model=KpiResourcePageV8,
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
            {"name": "type", "in": "query", "required": False, "schema": {"enum": ["MU", "ME", "UNIT"]}},
            {"name": "keyword", "in": "query", "required": False, "schema": {"type": "string"}},
        ],
        "responses": {
            "200": {"description": "资源分页", "content": {"application/json": {"schema": _PAGE_REF}}},
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def list_kpi_resources_v8(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    type: KpiResourceTypeV8 | None = None,
    keyword: str | None = None,
    user: AuthSession = Depends(require_viewer),
) -> KpiResourcePageV8:
    """分页读取资源目录。"""
    return resources_service.list_resources(
        resources_service.runtime_engine(), page=page, page_size=page_size, resource_type=type, keyword=keyword
    )
