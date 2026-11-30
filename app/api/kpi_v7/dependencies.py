"""KPI v7 API 共享依赖与统一错误接线。

路由包只提供鉴权、事务与错误映射等 HTTP 边界能力；业务写入、审计和幂等
语义必须由 ``app.services.kpi_v7`` 提供。
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid
from collections.abc import Iterator
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.errors import AppError, validation_detail
from app.models.db import session_factory
from app.models.schemas import Error
from app.services.auth import AuthError, AuthSession, get_current_user
from app.services.kpi_v7.errors import KpiConfigError


def get_db_session() -> Iterator[Session]:
    """为单次请求提供事务边界；异常时由调用方显式回滚。"""
    with session_factory() as session:
        yield session


def require_viewer(user: AuthSession = Depends(get_current_user)) -> AuthSession:
    """v7 只读访问要求已登录用户。"""
    return user


def require_admin(user: AuthSession = Depends(get_current_user)) -> AuthSession:
    """v7 写操作只允许 admin，统一返回 ``kpi_write_forbidden``。"""
    if user.role != "admin":
        raise AppError("kpi_write_forbidden", "需要管理员权限", 403)
    return user


def new_request_id() -> str:
    """生成用户请求关联 ID。"""
    return uuid.uuid4().hex


def normalize_filename(filename: str) -> str:
    """取最后路径片段并做 NFC 规范化，仅用于展示与指纹。"""
    return unicodedata.normalize("NFC", filename.replace("\\", "/").rsplit("/", 1)[-1])


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def csv_request_fingerprint(*, filename: str, size_bytes: int, content_sha256: str) -> str:
    """按契约计算 CSV multipart 请求指纹。"""
    payload = {
        "filename": normalize_filename(filename),
        "size_bytes": size_bytes,
        "content_sha256": content_sha256,
    }
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


def json_request_fingerprint(payload: dict[str, Any]) -> str:
    """按契约计算 JSON 请求指纹（保留显式 null 与字段存在性）。"""
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


def raise_config_error(exc: KpiConfigError) -> NoReturn:
    """将 v7 配置业务错误映射为统一 API 错误。"""
    raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc


def install_v7_error_handlers(app: FastAPI) -> None:
    """安装 v7 路由所需的统一错误结构。"""

    @app.exception_handler(AuthError)
    async def _auth_error_handler(_request: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=Error(code=exc.code, message=exc.message, detail=exc.detail).model_dump(),
        )

    @app.exception_handler(AppError)
    async def _app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=Error(code=exc.code, message=exc.message, detail=exc.detail).model_dump(),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=Error(
                code="validation_error",
                message="请求参数校验失败",
                detail=validation_detail(exc),
            ).model_dump(),
        )


_DEFAULT_ERROR_DESCRIPTIONS = {
    "401": "未认证",
    "403": "无权限",
    "422": "参数校验失败",
}


def error_responses(*status_codes: str) -> dict[str, dict[str, object]]:
    """构造 v7 统一错误响应声明，供路由显式补充 4xx/5xx。"""
    return {code: {"description": "业务错误", "model": Error} for code in status_codes}


class KpiV7Router(APIRouter):
    """v7 路由基类：统一补充认证、权限和校验错误响应与安全声明。"""

    def add_api_route(self, path: str, endpoint, **kwargs):  # type: ignore[override]
        responses: dict[str, dict[str, object]] = {
            code: {"description": description, "model": Error}
            for code, description in _DEFAULT_ERROR_DESCRIPTIONS.items()
        }
        responses.update(kwargs.pop("responses", None) or {})
        extra = dict(kwargs.pop("openapi_extra", None) or {})
        extra.setdefault("security", [{"bearerAuth": []}])
        kwargs["responses"] = responses
        kwargs["openapi_extra"] = extra
        return super().add_api_route(path, endpoint, **kwargs)


def build_v7_router() -> KpiV7Router:
    """创建带统一错误与安全声明的 v7 领域路由。"""
    return KpiV7Router(prefix="/kpi", tags=["KpiV7"])


__all__ = [
    "KpiV7Router",
    "build_v7_router",
    "csv_request_fingerprint",
    "error_responses",
    "get_db_session",
    "install_v7_error_handlers",
    "json_request_fingerprint",
    "new_request_id",
    "normalize_filename",
    "raise_config_error",
    "require_admin",
    "require_viewer",
]
