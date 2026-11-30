"""T017：KPI v7 路由包壳、共享依赖与统一错误结构。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from app.api.errors import AppError
from app.api.kpi_v7 import router as v7_router
from app.api.kpi_v7.dependencies import (
    csv_request_fingerprint,
    normalize_filename,
    require_admin,
    require_viewer,
)
from tests.kpi_v7_api import build_v7_app, override_auth


def test_shell_router_has_no_domain_endpoints() -> None:
    assert v7_router.routes == []
    paths = {getattr(route, "path", "") for route in v7_router.routes}
    assert not any(
        keyword in path
        for path in paths
        for keyword in ("imports", "config", "results", "evidence", "audits", "baselines", "tags")
    )


def test_viewer_cannot_write_and_gets_stable_forbidden_error() -> None:
    app = build_v7_app()
    probe = APIRouter()

    @probe.post("/probe", dependencies=[Depends(require_admin)])
    def _probe() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(probe)
    override_auth(app, role="viewer")
    client = TestClient(app)

    response = client.post("/probe")

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "kpi_write_forbidden"
    assert set(body) == {"code", "message", "detail"}


def test_viewer_dependency_accepts_authenticated_viewer() -> None:
    app = build_v7_app()
    probe = APIRouter()

    @probe.get("/probe", dependencies=[Depends(require_viewer)])
    def _probe() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(probe)
    override_auth(app, role="viewer")
    client = TestClient(app)

    response = client.get("/probe")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_app_error_keeps_unified_shape() -> None:
    app = build_v7_app()
    probe = APIRouter()

    @probe.get("/boom")
    def _boom() -> None:
        raise AppError("kpi_probe_failed", "探针失败", 409, {"reason": "test"})

    app.include_router(probe)
    override_auth(app, role="admin")
    client = TestClient(app)

    response = client.get("/boom")

    assert response.status_code == 409
    assert response.json() == {"code": "kpi_probe_failed", "message": "探针失败", "detail": {"reason": "test"}}


def test_csv_fingerprint_uses_normalized_filename_and_raw_content_hash() -> None:
    first = csv_request_fingerprint(
        filename="dir/sub/preset.csv",
        size_bytes=3,
        content_sha256="a" * 64,
    )
    second = csv_request_fingerprint(
        filename="preset.csv",
        size_bytes=3,
        content_sha256="a" * 64,
    )
    different = csv_request_fingerprint(
        filename="preset.csv",
        size_bytes=4,
        content_sha256="a" * 64,
    )
    assert first == second
    assert first != different
    assert len(first) == 64
    assert normalize_filename("dir\\sub\\预置.csv") == "预置.csv"
