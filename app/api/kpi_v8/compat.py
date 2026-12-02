"""KPI v8 一次性升级提示 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.kpi_v8.dependencies import require_admin, require_viewer
from app.models.kpi_v8 import KpiUpgradeNoticeV8
from app.services.auth import AuthSession
from app.services.kpi_v8 import compat

router = APIRouter(prefix="/kpi", tags=["KpiV8"])

_NOTICE_REF = {"$ref": "#/components/schemas/KpiUpgradeNoticeV8"}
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
    "/upgrade-notice",
    operation_id="getKpiUpgradeNoticeV8",
    response_model=KpiUpgradeNoticeV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {
                "description": "v8 一次性升级提示状态",
                "content": {"application/json": {"schema": _NOTICE_REF}},
            },
            "401": _error_response("unauthorized", "认证失败"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def get_kpi_upgrade_notice_v8(user: AuthSession = Depends(require_viewer)) -> KpiUpgradeNoticeV8:
    """读取 v8 一次性升级提示。"""
    del user
    return compat.get_upgrade_notice()


@router.post(
    "/upgrade-notice",
    operation_id="acknowledgeKpiUpgradeNoticeV8",
    response_model=KpiUpgradeNoticeV8,
    responses={"default": _DEFAULT_ERROR_RESPONSE},
    openapi_extra={
        "security": [{"bearerAuth": []}],
        "responses": {
            "200": {
                "description": "v8 升级提示已确认",
                "content": {"application/json": {"schema": _NOTICE_REF}},
            },
            "401": _error_response("unauthorized", "认证失败"),
            "403": _error_response("kpi_write_forbidden", "需要管理员权限"),
            "default": _DEFAULT_ERROR_RESPONSE,
        },
    },
)
def acknowledge_kpi_upgrade_notice_v8(user: AuthSession = Depends(require_admin)) -> KpiUpgradeNoticeV8:
    """确认 v8 一次性升级提示；重复确认幂等。"""
    return compat.acknowledge_upgrade_notice(actor=user.username)
