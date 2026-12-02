"""KPI v8 任务结果、证据、导出与跨任务对比 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse

from app.api.kpi_v8.dependencies import require_viewer
from app.models.kpi_v8 import KpiEvidenceV8, KpiTaskComparisonV8, KpiTaskResultV8
from app.services.auth import AuthSession
from app.services.kpi_v8 import results

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_ERROR_REF = {"$ref": "#/components/schemas/Error"}
_TASK_RESULT_REF = {"$ref": "#/components/schemas/KpiTaskResultV8"}
_COMPARISON_REF = {"$ref": "#/components/schemas/KpiTaskComparisonV8"}
_TASK_ID_PARAMETER = {
    "name": "task_id",
    "in": "path",
    "required": True,
    "schema": {"type": "string"},
}
_TASK_NOT_FOUND_RESPONSE = {
    "description": "任务不存在",
    "content": {
        "application/json": {
            "schema": _ERROR_REF,
            "examples": {
                "task_not_found": {
                    "value": {"code": "task_not_found", "message": "任务不存在", "detail": {"task_id": "task_1"}}
                }
            },
        }
    },
}
_RESULT_GONE_RESPONSE = {
    "description": "任务 KPI 结果已清理",
    "content": {
        "application/json": {
            "schema": _ERROR_REF,
            "examples": {
                "kpi_result_gone": {
                    "value": {"code": "kpi_result_gone", "message": "任务 KPI 结果已清理", "detail": None}
                }
            },
        }
    },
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


def _download(content_type: str, content: bytes, task_id: str, fmt: str) -> Response:
    filename = f"kpi-v8-{task_id}.{fmt}"
    return StreamingResponse(
        iter([content]),
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_DEFAULT_ERROR_RESPONSE = _error_response("internal_error", "未预期错误")


@router.get(
    "/tasks/{task_id}/result",
    operation_id="getKpiTaskResultV8",
    response_model=KpiTaskResultV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "parameters": [_TASK_ID_PARAMETER],
        "responses": {
            "200": {"description": "KPI v8 任务结果", "content": {"application/json": {"schema": _TASK_RESULT_REF}}},
            "404": _error_response("task_not_found", "任务不存在", detail={"task_id": "task_1"}),
            "409": {
                "description": "任务结果未就绪或正在生成",
                "content": {
                    "application/json": {
                        "schema": _ERROR_REF,
                        "examples": {
                            "kpi_result_not_ready": {
                                "value": {
                                    "code": "kpi_result_not_ready",
                                    "message": "任务结果未就绪或正在生成",
                                    "detail": {"state": "pending"},
                                }
                            },
                            "kpi_result_busy": {
                                "value": {
                                    "code": "kpi_result_busy",
                                    "message": "任务结果正在生成",
                                    "detail": {"task_id": "task_1"},
                                }
                            },
                        },
                    }
                },
            },
            "410": _RESULT_GONE_RESPONSE,
            "422": _error_response("kpi_result_unsupported", "任务结果结构不兼容"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def get_kpi_task_result_v8(
    task_id: str,
    user: AuthSession = Depends(require_viewer),
) -> KpiTaskResultV8:
    """读取已发布的 KPI v8 任务结果；任务现场清理后保持 410 清理态。"""
    return results.result_service.get_result(task_id)


@router.get(
    "/tasks/{task_id}/result/evidence/{unit_id}/{column_key}/{object_key}",
    operation_id="getKpiEvidenceV8",
    response_model=KpiEvidenceV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "parameters": [
            _TASK_ID_PARAMETER,
            {"name": "unit_id", "in": "path", "required": True, "schema": {"type": "string"}},
            {"name": "column_key", "in": "path", "required": True, "schema": {"type": "string"}},
            {"name": "object_key", "in": "path", "required": True, "schema": {"type": "string"}},
        ],
        "responses": {
            "200": {"description": "任务指标证据"},
            "404": _error_response("kpi_evidence_not_found", "任务 KPI 证据不存在"),
            "410": _RESULT_GONE_RESPONSE,
            "409": _error_response("kpi_result_unsupported", "任务证据结构不兼容"),
            "424": _error_response("kpi_evidence_unavailable", "证据不可用", detail={"reason": "file_missing"}),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def get_kpi_evidence_v8(
    task_id: str,
    unit_id: str,
    column_key: str,
    object_key: str,
    user: AuthSession = Depends(require_viewer),
) -> Response:
    """读取单个指标对象证据。"""
    evidence = results.result_service.get_evidence(task_id, unit_id, column_key, object_key)
    return Response(
        content=evidence.model_dump_json(by_alias=True),
        media_type="application/json",
    )


@router.get(
    "/tasks/{task_id}/result/export",
    operation_id="exportKpiTaskResultV8",
    response_class=Response,
    response_model=None,
    responses={
        "200": {
            "description": "KPI 结果导出文件",
            "content": {
                "text/csv": {"schema": {"type": "string", "format": "binary"}},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                    "schema": {"type": "string", "format": "binary"}
                },
            },
        },
        "404": _error_response("task_not_found", "任务不存在", detail={"task_id": "task_1"}),
        "410": _RESULT_GONE_RESPONSE,
        "default": _DEFAULT_ERROR_RESPONSE,
    },
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "parameters": [
            _TASK_ID_PARAMETER,
            {
                "name": "format",
                "in": "query",
                "required": False,
                "schema": {"type": "string", "enum": ["csv", "excel"], "default": "csv"},
            },
        ],
    },
)
def export_kpi_task_result_v8(
    task_id: str,
    format: str = Query("csv", pattern="^(csv|excel)$"),
    user: AuthSession = Depends(require_viewer),
) -> Response:
    """导出 KPI 结果，行数与任务结果页面一致。"""
    content_type, content = results.result_service.export(task_id, format)
    return _download(content_type, content, task_id, format)


@router.get(
    "/tasks/{task_id}/comparison",
    operation_id="compareKpiTaskResultsV8",
    response_model=KpiTaskComparisonV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "parameters": [
            _TASK_ID_PARAMETER,
            {"name": "unit_id", "in": "query", "required": True, "schema": {"type": "string"}},
            {"name": "source_column_key", "in": "query", "required": True, "schema": {"type": "string"}},
            {"name": "object_key", "in": "query", "required": True, "schema": {"type": "string"}},
            {
                "name": "limit",
                "in": "query",
                "required": False,
                "schema": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
            },
        ],
        "responses": {
            "200": {
                "description": "跨任务 KPI 对比",
                "content": {"application/json": {"schema": _COMPARISON_REF}},
            },
            "404": _error_response("task_not_found", "任务不存在", detail={"task_id": "task_1"}),
            "410": _RESULT_GONE_RESPONSE,
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def compare_kpi_task_results_v8(
    task_id: str,
    unit_id: str,
    source_column_key: str,
    object_key: str,
    limit: int = Query(5, ge=1, le=20),
    user: AuthSession = Depends(require_viewer),
) -> KpiTaskComparisonV8:
    """按对象和指标读取保留任务快照，跨任务展示当天值和状态。"""
    return results.result_service.compare(
        task_id,
        unit_id=unit_id,
        source_column_key=source_column_key,
        object_key=object_key,
        limit=limit,
    )
