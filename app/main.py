"""PatrolX 统一入口。

- 直接执行 `python main.py`：运行 `local_run/` 目录下全部本地调试数据包。
- 作为模块导入（`uvicorn app.main:app`）：FastAPI 在线服务。
"""

import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import TypeAdapter

from app import __version__
from app.api.errors import AppError
from app.api.router import router, v1_router, v3_router
from app.core.logging import configure_logging, get_logger
from app.core.metrics import render_metrics
from app.models.schemas import Error, Product, TaskConflictCode, TaskCreateErrorCode
from app.services.auth import AuthError
from app.services.bootstrap import initialize_runtime_database

_logging_configured = False


def _validation_detail(exc: RequestValidationError) -> dict[str, object]:
    """将 Pydantic 校验错误转换为可 JSON 化的统一 detail。"""
    errors = [
        {
            "loc": [str(item) for item in error.get("loc", [])],
            "msg": str(error.get("msg", "校验失败")),
            "type": str(error.get("type", "value_error")),
        }
        for error in exc.errors()
    ]
    return {"errors": errors}


def create_app() -> FastAPI:
    global _logging_configured
    if not _logging_configured:
        configure_logging()
        _logging_configured = True
    log = get_logger("patrolx.access")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        initialize_runtime_database()
        yield

    app = FastAPI(
        title="PatrolX API",
        version="1.0.0",
        description="PatrolX 巡检系统接口契约（离线巡检：任务/系统/规则/字典）",
        lifespan=lifespan,
    )
    app.include_router(v1_router)
    app.include_router(router)
    app.include_router(v3_router)
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    default_openapi = app.openapi

    def custom_openapi() -> dict[str, Any]:
        schema = default_openapi()
        components = schema.setdefault("components", {})
        schemes = components.setdefault("securitySchemes", {})
        schemes.setdefault("bearerAuth", {"type": "http", "scheme": "bearer"})
        # FastAPI 只为路由引用生成 Schema；创建任务错误与 Product 枚举由稳定契约模型冻结，
        # 显式注册保证客户端生成器与错误描述使用同一来源。
        schemas = components.setdefault("schemas", {})
        for contract_enum in (Product, TaskCreateErrorCode, TaskConflictCode):
            schemas.setdefault(contract_enum.__name__, TypeAdapter(contract_enum).json_schema())
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

    @app.middleware("http")
    async def access_log(request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = int((time.perf_counter() - started) * 1000)
        log.info(
            "request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=duration_ms,
        )
        return response

    @app.exception_handler(AuthError)
    async def auth_error_handler(_request, exc: AuthError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "detail": exc.detail},
        )

    @app.exception_handler(AppError)
    async def app_error_handler(_request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=Error(code=exc.code, message=exc.message, detail=exc.detail).model_dump(),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=Error(
                code="validation_error",
                message="请求参数校验失败",
                detail=_validation_detail(exc),
            ).model_dump(),
        )

    @app.get("/healthz", tags=["system"], operation_id="healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/metrics", tags=["system"], operation_id="metrics")
    def metrics() -> Response:
        data, content_type = render_metrics()
        return Response(content=data, media_type=content_type)

    return app


app = create_app()


def main() -> int:
    """本地调试入口：扫描 local_run/ 并逐个执行全部数据包。"""
    from app.local_run import run_local_packages

    return run_local_packages()


if __name__ == "__main__":
    raise SystemExit(main())
