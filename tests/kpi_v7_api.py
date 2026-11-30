"""KPI v7 API 测试应用装配。"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.api.kpi_v7.dependencies import install_v7_error_handlers
from app.models.db import AuthSession
from app.services.auth import get_current_user


def build_v7_app(*routers: APIRouter) -> FastAPI:
    """构造只挂载指定 v7 路由的测试应用。"""
    app = FastAPI()
    install_v7_error_handlers(app)
    for router in routers:
        app.include_router(router, prefix="/api/v7")
    return app


def override_auth(app: FastAPI, *, role: str = "admin", username: str | None = None) -> None:
    """以指定角色覆盖认证依赖。"""
    name = username or f"test-{role}"
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{name}",
        username=name,
        role=role,
    )
