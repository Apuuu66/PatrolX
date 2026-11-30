"""T033A：审计 API 只读、筛选与分页契约。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.kpi_v7 import audits as audits_api
from app.models.db import session_factory
from app.models.kpi_v7 import KpiMeasurementUnitPatchV7
from app.services.kpi_v7 import config as config_service
from tests.kpi_v7_api import build_v7_app, override_auth

_EXPECTED_FIELDS = {
    "audit_id",
    "entity_type",
    "entity_id",
    "action",
    "actor",
    "source",
    "request_id",
    "before",
    "after",
    "idempotency_operation",
    "idempotency_key",
    "request_fingerprint",
    "response_status",
    "response_snapshot",
    "change_reason",
    "created_at",
}


def _client(*, role: str = "admin") -> TestClient:
    app = build_v7_app(audits_api.router)
    override_auth(app, role=role)
    return TestClient(app)


def _write_audit(*, name_zh: str, actor: str) -> None:
    with session_factory() as session:
        revision = config_service.repository.get_revision(session, "measurement_unit", "pod_metric_unit") or 0
        config_service.update_measurement_unit(
            session,
            "pod_metric_unit",
            KpiMeasurementUnitPatchV7(expected_revision=revision, name_zh=name_zh, change_reason="测试审计"),
            actor=actor,
            request_id=f"req-{name_zh}",
            request_fingerprint="0" * 64,
        )
        session.commit()


@pytest.fixture
def audits_client(isolated_db: Path) -> TestClient:
    _write_audit(name_zh="第一次修改", actor="admin-a")
    _write_audit(name_zh="第二次修改", actor="admin-b")
    return _client()


def test_audits_are_append_only_and_projection_is_exact(audits_client: TestClient) -> None:
    response = audits_client.get("/api/v7/kpi/audits")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 2
    assert [item["change_reason"] for item in payload["items"]] == ["测试审计", "测试审计"]
    assert {item["actor"] for item in payload["items"]} == {"admin-a", "admin-b"}
    for item in payload["items"]:
        assert set(item) == _EXPECTED_FIELDS
    write = audits_client.post("/api/v7/kpi/audits", json={})
    assert write.status_code == 405


def test_viewer_can_read_but_not_write(audits_client: TestClient) -> None:
    viewer = _client(role="viewer")
    assert viewer.get("/api/v7/kpi/audits").status_code == 200
    assert viewer.post("/api/v7/kpi/audits", json={}).status_code == 405


def test_audit_filters_by_entity_action_and_actor(audits_client: TestClient) -> None:
    by_entity = audits_client.get("/api/v7/kpi/audits", params={"entity_type": "measurement_unit"})
    assert by_entity.status_code == 200 and by_entity.json()["total"] == 2
    by_action = audits_client.get("/api/v7/kpi/audits", params={"action": "update"})
    assert by_action.status_code == 200 and by_action.json()["total"] == 2
    by_actor = audits_client.get("/api/v7/kpi/audits", params={"actor": "admin-b"})
    assert by_actor.status_code == 200
    assert [item["actor"] for item in by_actor.json()["items"]] == ["admin-b"]
    by_entity_id = audits_client.get(
        "/api/v7/kpi/audits", params={"entity_type": "measurement_unit", "entity_id": "pod_metric_unit"}
    )
    assert by_entity_id.status_code == 200 and by_entity_id.json()["total"] == 2


def test_audit_time_window_and_pagination(audits_client: TestClient) -> None:
    now = datetime.now(UTC)
    future = (now + timedelta(days=1)).isoformat()
    past = (now - timedelta(days=1)).isoformat()
    excluded = audits_client.get("/api/v7/kpi/audits", params={"from_at": future})
    assert excluded.status_code == 200 and excluded.json()["total"] == 0
    included = audits_client.get("/api/v7/kpi/audits", params={"from_at": past, "to_at": future})
    assert included.status_code == 200 and included.json()["total"] == 2
    paged = audits_client.get("/api/v7/kpi/audits", params={"page": 2, "page_size": 1})
    assert paged.status_code == 200
    assert paged.json()["page"] == 2 and paged.json()["page_size"] == 1
    assert paged.json()["total"] == 2 and len(paged.json()["items"]) == 1


def test_audit_validation_rejects_bad_page(audits_client: TestClient) -> None:
    assert audits_client.get("/api/v7/kpi/audits", params={"page": 0}).status_code == 422
    assert audits_client.get("/api/v7/kpi/audits", params={"page_size": 201}).status_code == 422
