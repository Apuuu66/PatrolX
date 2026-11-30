"""T019B：KPI v7 包壳与 v2 规则归属迁移路由的运行时挂载快照。

只验证基础挂载：v7 包壳进入 ``/api/v7``、T019A 的四个规则归属 operation 进入
运行时路由表、旧 v5/v6/v2 路由暂时保留且路由包不重复注册。完整运行时
OpenAPI equality 由 T019C 负责。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import kpi_v7, rule_network_assignments_v2
from app.api import router as router_module
from app.main import create_app

_V2_ASSIGNMENT_OPERATIONS = {
    ("GET", "/api/v2/rule-network-assignments"): "listRuleNetworkAssignmentsV2",
    ("POST", "/api/v2/rule-network-assignments/batch"): "batchUpdateRuleNetworkAssignmentsV2",
    ("GET", "/api/v2/rule-network-assignments/audits"): "listRuleNetworkAssignmentAuditsV2",
    ("PATCH", "/api/v2/rule-network-assignments/{rule_code}"): "updateRuleNetworkAssignmentV2",
}
_V6_ASSIGNMENT_PATHS = {
    path.replace("/api/v2/rule-network-assignments", "/api/v6/kpi/rule-network-assignments")
    for _, path in _V2_ASSIGNMENT_OPERATIONS
}


def _included_routers(app: FastAPI) -> list[Any]:
    return [route for route in app.routes if getattr(route, "original_router", None) is not None]


def test_v7_shell_is_mounted_exactly_once_under_api_v7() -> None:
    app = create_app()

    v7_mounts = [route for route in _included_routers(app) if route.original_router is router_module.v7_router]
    assert len(v7_mounts) == 1
    assert router_module.v7_router.prefix == "/api/v7"

    shell_mounts = [
        route for route in router_module.v7_router.routes if getattr(route, "original_router", None) is kpi_v7.router
    ]
    assert len(shell_mounts) == 1
    assert kpi_v7.router.routes == []


def test_v2_rule_assignment_migration_is_mounted_exactly_once() -> None:
    app = create_app()
    spec = app.openapi()

    for (method, path), operation_id in _V2_ASSIGNMENT_OPERATIONS.items():
        assert path in spec["paths"], f"v2 迁移路由未注册: {path}"
        operation = spec["paths"][path][method.lower()]
        assert operation["operationId"] == operation_id

    migration_mounts = [
        route
        for route in router_module.router.routes
        if getattr(route, "original_router", None) is rule_network_assignments_v2.router
    ]
    assert len(migration_mounts) == 1


def test_v2_rule_assignment_migration_is_reachable_at_runtime() -> None:
    app = create_app()
    client = TestClient(app)

    for method, path in _V2_ASSIGNMENT_OPERATIONS:
        request_path = path.replace("{rule_code}", "kpi.measurement_units")
        kwargs = {"json": {}} if method in {"POST", "PATCH"} else {}
        response = client.request(method, request_path, **kwargs)

        assert response.status_code != 404, f"v2 迁移路由不可达: {method} {request_path}"
        assert response.status_code == 401
        assert response.json()["code"] == "unauthorized"


def test_legacy_v5_v6_and_v2_routes_are_retained() -> None:
    spec = create_app().openapi()

    for path in _V6_ASSIGNMENT_PATHS:
        assert path in spec["paths"], f"旧 v6 路由被提前删除: {path}"
    assert any(path.startswith("/api/v5/") for path in spec["paths"])
    for path in ("/api/v2/dicts", "/api/v2/inspector-states"):
        assert path in spec["paths"], f"旧 v2 路由被提前删除: {path}"


def test_route_packages_are_not_registered_twice() -> None:
    app = create_app()

    mounts = Counter(id(route.original_router) for route in _included_routers(app))
    duplicates = {router_id: count for router_id, count in mounts.items() if count > 1}
    assert duplicates == {}
