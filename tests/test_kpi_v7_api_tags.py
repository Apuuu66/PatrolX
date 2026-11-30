"""T045：标签 API 权限、幂等与使用中删除冲突。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.kpi_v7 import tags as tags_api
from app.models.db import KpiV7ConfigAudit, KpiV7MetricDefinition, KpiV7MetricTag, session_factory
from tests.kpi_v7_api import build_v7_app, override_auth


def _client(*, role: str = "admin") -> TestClient:
    app = build_v7_app(tags_api.router)
    override_auth(app, role=role)
    return TestClient(app)


@pytest.fixture
def tags_client(isolated_db: Path) -> TestClient:
    return _client()


def test_list_tags_returns_seeded_dictionary(tags_client: TestClient) -> None:
    response = tags_client.get("/api/v7/kpi/tags")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 4
    assert {item["code"] for item in payload["items"]} >= {"team_focus", "media"}
    assert all(item["color"].startswith("#") for item in payload["items"])
    assert all(item["usage_count"] >= 0 for item in payload["items"])


def test_create_tag_is_idempotent_on_same_key_and_fingerprint(tags_client: TestClient) -> None:
    payload = {"name": "重点标签", "description": "重点关注", "color": "#ABCDEF"}
    first = tags_client.post("/api/v7/kpi/tags", json=payload, headers={"Idempotency-Key": "key-1"})
    assert first.status_code == 201, first.text
    assert first.headers["Idempotency-Replayed"] == "false"
    created = first.json()
    second = tags_client.post("/api/v7/kpi/tags", json=payload, headers={"Idempotency-Key": "key-1"})
    assert second.status_code == 201
    assert second.headers["Idempotency-Replayed"] == "true"
    assert second.json()["tag_id"] == created["tag_id"]
    conflict = tags_client.post(
        "/api/v7/kpi/tags",
        json={**payload, "name": "另一个标签"},
        headers={"Idempotency-Key": "key-1"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "kpi_idempotency_conflict"


def test_invalid_color_is_rejected(tags_client: TestClient) -> None:
    response = tags_client.post("/api/v7/kpi/tags", json={"name": "坏颜色", "color": "#FFF"})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_viewer_cannot_create_update_or_delete(tags_client: TestClient) -> None:
    viewer = _client(role="viewer")
    assert viewer.post("/api/v7/kpi/tags", json={"name": "越权"}).status_code == 403
    assert viewer.patch("/api/v7/kpi/tags/tag_media", json={"expected_revision": 0, "name": "越权"}).status_code == 403
    assert viewer.delete("/api/v7/kpi/tags/tag_media").status_code == 403


def test_update_tag_increments_revision_and_writes_audit(tags_client: TestClient) -> None:
    response = tags_client.patch(
        "/api/v7/kpi/tags/tag_media",
        json={"expected_revision": 0, "name": "媒体指标", "color": "#111111"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "媒体指标"
    assert response.json()["color"] == "#111111"
    assert response.json()["revision"] == 1
    with session_factory() as session:
        audit = session.scalars(
            select(KpiV7ConfigAudit).where(
                KpiV7ConfigAudit.entity_type == "tag", KpiV7ConfigAudit.entity_id == "tag_media"
            )
        ).one()
        assert audit.action == "update"


def test_delete_unused_tag_returns_204(tags_client: TestClient) -> None:
    response = tags_client.delete("/api/v7/kpi/tags/tag_on_call")
    assert response.status_code == 204
    assert response.content == b""


def test_delete_in_use_tag_is_blocked(tags_client: TestClient) -> None:
    with session_factory() as session:
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-cpu",
                metric_id="CPU",
                name_zh="CPU 使用率",
                name_en="CPU Usage",
                unit_code="percent",
                primary_behavior="cpu_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=0,
                created_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
                updated_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
            )
        )
        session.flush()
        session.add(
            KpiV7MetricTag(
                metric_definition_id="metric-cpu",
                tag_id="tag_media",
                source="preset",
                assigned_by="tester",
                assigned_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
            )
        )
        session.commit()
    response = tags_client.delete("/api/v7/kpi/tags/tag_media")
    assert response.status_code == 409
    assert response.json()["code"] == "kpi_tag_in_use"


def test_unknown_tag_update_and_delete(tags_client: TestClient) -> None:
    update = tags_client.patch("/api/v7/kpi/tags/missing", json={"expected_revision": 0, "name": "不存在"})
    delete = tags_client.delete("/api/v7/kpi/tags/missing")
    assert update.status_code == 404 and update.json()["code"] == "kpi_tag_not_found"
    assert delete.status_code == 404 and delete.json()["code"] == "kpi_tag_not_found"
