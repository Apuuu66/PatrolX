"""KPI v8 资源导入与目录 API 集成测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.models.db import AuthSession
from app.models.kpi_v8 import KpiResourceImportResultV8
from app.services.auth import get_current_user

CSV = "resource_id,name_zh,name_en,uom_code\nME_211,CPU 使用率,CPU Usage(%),percent\n"


def _client(*, role: str = "admin") -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}", username=f"test-{role}", role=role
    )
    return TestClient(app)


def _count_resources(db_path: Path) -> int:
    with sqlite3.connect(db_path) as connection:
        return int(connection.execute("SELECT COUNT(*) FROM kpi_v8_resources").fetchone()[0])


def test_import_operation_ids_are_frozen() -> None:
    app = create_app()
    route_map = {
        (method.upper(), path): operation["operationId"]
        for path, methods in app.openapi()["paths"].items()
        for method, operation in methods.items()
        if method in {"get", "post", "put", "delete", "patch"}
    }
    assert route_map[("POST", "/api/v8/kpi/resources/import")] == "importKpiResourcesV8"
    assert route_map[("GET", "/api/v8/kpi/resources")] == "listKpiResourcesV8"
    assert route_map[("GET", "/api/v8/kpi/import-events/{event_id}")] == "getKpiImportEventV8"


def test_preview_returns_result_without_writing(isolated_db: Path) -> None:
    client = _client()
    response = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "preview"},
        files={"file": ("resources.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 200, response.text
    result = KpiResourceImportResultV8.model_validate(response.json())
    assert result.mode == "preview"
    assert result.status == "preview"
    assert result.counts.created == 1
    assert result.errors == []
    assert _count_resources(isolated_db) == 0


def test_commit_returns_202_location_and_event(isolated_db: Path) -> None:
    client = _client()
    response = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "commit"},
        files={"file": ("resources.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 202, response.text
    result = KpiResourceImportResultV8.model_validate(response.json())
    assert result.status == "committed"
    assert result.counts.created == 1
    location = f"/api/v8/kpi/import-events/{result.event_id}"
    assert response.headers["Location"] == location
    assert _count_resources(isolated_db) == 1

    replay = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "commit"},
        files={"file": ("resources.csv", CSV.encode("utf-8"), "text/csv")},
    )
    assert replay.status_code == 202
    assert replay.headers["Location"] == location

    event_response = client.get(location)
    assert event_response.status_code == 200
    assert KpiResourceImportResultV8.model_validate(event_response.json()).event_id == result.event_id


def test_viewer_cannot_import(isolated_db: Path) -> None:
    client = _client(role="viewer")
    response = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "commit"},
        files={"file": ("resources.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 403
    assert _count_resources(isolated_db) == 0


def test_invalid_csv_returns_400_without_write(isolated_db: Path) -> None:
    client = _client()
    response = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "commit"},
        files={"file": ("resources.csv", b"wrong,columns\n1,2\n", "text/csv")},
    )

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "kpi_resource_import_invalid"
    assert response.json()["detail"]["errors"][0]["code"] == "unexpected_column"
    assert _count_resources(isolated_db) == 0


def test_conflicting_csv_returns_409_without_write(isolated_db: Path) -> None:
    payload = ("resource_id,name_zh,name_en\nME_211,CPU 使用率,CPU Usage\nME_212,另一指标,CPU Usage\n").encode()
    client = _client()
    response = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "commit"},
        files={"file": ("resources.csv", payload, "text/csv")},
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "kpi_resource_conflict"
    assert response.json()["detail"]["errors"][0]["code"] == "semantic_key_conflict"
    assert _count_resources(isolated_db) == 0


def test_list_resources_is_paginated_and_filtered(isolated_db: Path) -> None:
    payload = (
        "resource_id,name_zh,name_en\n"
        "ME_211,CPU 使用率,CPU Usage\n"
        "ME_212,在线人数,Online Users\n"
        "UNIT_PERCENT,百分比,Percent\n"
    ).encode()
    client = _client()
    commit = client.post(
        "/api/v8/kpi/resources/import",
        data={"mode": "commit"},
        files={"file": ("resources.csv", payload, "text/csv")},
    )
    assert commit.status_code == 202

    page = client.get("/api/v8/kpi/resources", params={"page": 1, "page_size": 2})
    assert page.status_code == 200
    assert page.json()["total"] == 3
    assert page.json()["page"] == 1
    assert page.json()["page_size"] == 2
    assert len(page.json()["items"]) == 2

    metrics = client.get("/api/v8/kpi/resources", params={"type": "ME", "keyword": "online"})
    assert metrics.status_code == 200
    assert metrics.json()["total"] == 1
    assert metrics.json()["items"][0]["resource_id"] == "ME_212"
