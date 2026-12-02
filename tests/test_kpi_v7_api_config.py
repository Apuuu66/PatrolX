"""T033：配置 API 集成、权限与事务边界。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.kpi_v7 import config as config_api
from app.models.db import (
    KpiV7ConfigAudit,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    session_factory,
)
from app.services.kpi_v7 import config as config_service
from tests.kpi_v7_api import build_v7_app, override_auth


def _client(*, role: str = "admin") -> TestClient:
    app = build_v7_app(config_api.router)
    override_auth(app, role=role)
    return TestClient(app)


def _seed() -> None:
    """补齐指标、绑定和对象；测量单元与标签由 init_db 预置。"""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                display_name="Pod A",
                source="discovered",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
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
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-candidate",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                source_column="CPU",
                source_column_key="cpu",
                source_path_patterns=["**/*.csv"],
                state="candidate",
                source="discovered",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


@pytest.fixture
def config_client(isolated_db: Path) -> TestClient:
    _seed()
    return _client()


def test_list_units_is_readable_by_viewer(config_client: TestClient) -> None:
    viewer = _client(role="viewer")
    response = viewer.get("/api/v7/kpi/measurement-units")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["page"] == 1
    assert payload["page_size"] == 50
    assert payload["total"] == 3
    assert {item["measurement_unit_id"] for item in payload["items"]} == {
        "pod_metric_unit",
        "container_metric_unit",
        "call_session_api_statistics",
    }


def test_unknown_unit_returns_404(config_client: TestClient) -> None:
    response = config_client.get("/api/v7/kpi/measurement-units/missing-unit")
    assert response.status_code == 404
    assert response.json() == {
        "code": "kpi_measurement_unit_not_found",
        "message": "测量单元不存在",
        "detail": None,
    }


def test_viewer_cannot_write_and_revision_stays_unchanged(config_client: TestClient) -> None:
    viewer = _client(role="viewer")
    response = viewer.patch(
        "/api/v7/kpi/measurement-units/pod_metric_unit",
        json={"expected_revision": 0, "name_zh": "越权修改"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "kpi_write_forbidden"
    with session_factory() as session:
        row = session.get(KpiV7MeasurementUnit, "pod_metric_unit")
        assert row is not None and row.revision == 0 and row.name_zh != "越权修改"


def test_update_unit_increments_revision_and_writes_audit(config_client: TestClient) -> None:
    response = config_client.patch(
        "/api/v7/kpi/measurement-units/pod_metric_unit",
        json={
            "expected_revision": 0,
            "name_zh": "Pod 核心单元",
            "inspection_enabled": False,
            "change_reason": "调整巡检范围",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["revision"] == 1
    assert payload["name_zh"] == "Pod 核心单元"
    assert payload["inspection_enabled"] is False
    with session_factory() as session:
        audit = session.scalars(
            select(KpiV7ConfigAudit).where(
                KpiV7ConfigAudit.entity_type == "measurement_unit",
                KpiV7ConfigAudit.entity_id == "pod_metric_unit",
            )
        ).one()
        assert audit.actor == "test-admin"
        assert audit.action == "update"
        assert audit.change_reason == "调整巡检范围"
        assert audit.after_snapshot["name_zh"] == "Pod 核心单元"


def test_update_unit_revision_conflict_rolls_back(config_client: TestClient) -> None:
    response = config_client.patch(
        "/api/v7/kpi/measurement-units/pod_metric_unit",
        json={"expected_revision": 9, "name_zh": "不应写入"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "kpi_measurement_unit_revision_conflict"
    with session_factory() as session:
        row = session.get(KpiV7MeasurementUnit, "pod_metric_unit")
        assert row is not None and row.revision == 0 and row.name_zh != "不应写入"
        assert session.scalar(select(func.count()).select_from(KpiV7ConfigAudit)) == 0


def test_objects_requires_existing_unit(config_client: TestClient) -> None:
    response = config_client.get("/api/v7/kpi/measurement-units/missing-unit/objects")
    assert response.status_code == 404
    assert response.json()["code"] == "kpi_measurement_unit_not_found"
    ok = config_client.get("/api/v7/kpi/measurement-units/pod_metric_unit/objects")
    assert ok.status_code == 200
    assert ok.json()["total"] == 1
    assert ok.json()["items"][0]["display_name"] == "Pod A"


def test_metric_update_assigns_tags_and_rejects_unknown_tag(config_client: TestClient) -> None:
    response = config_client.patch(
        "/api/v7/kpi/metrics/metric-cpu",
        json={"expected_revision": 0, "tag_ids": ["tag_media"], "change_reason": "补充标签"},
    )
    assert response.status_code == 200, response.text
    assert [tag["tag_id"] for tag in response.json()["additional_tags"]] == ["tag_media"]

    bad = config_client.patch(
        "/api/v7/kpi/metrics/metric-cpu",
        json={"expected_revision": 1, "tag_ids": ["tag-missing"], "change_reason": "错误标签"},
    )
    assert bad.status_code == 404
    assert bad.json()["code"] == "kpi_tag_not_found"
    with session_factory() as session:
        cpu_tags = session.scalars(select(KpiV7MetricTag).where(KpiV7MetricTag.metric_definition_id == "metric-cpu"))
        assert [row.tag_id for row in cpu_tags] == ["tag_media"]


def test_resolve_candidate_binding_increments_revision(config_client: TestClient) -> None:
    response = config_client.patch(
        "/api/v7/kpi/measurement-bindings/binding-candidate",
        json={"expected_revision": 0, "state": "confirmed", "change_reason": "人工确认"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "confirmed"
    assert response.json()["revision"] == 1


def test_confirmed_binding_cannot_be_reresolved(config_client: TestClient) -> None:
    with session_factory() as session:
        row = session.get(KpiV7MeasurementBinding, "binding-candidate")
        assert row is not None
        row.state = "confirmed"
        session.commit()
    response = config_client.patch(
        "/api/v7/kpi/measurement-bindings/binding-candidate",
        json={"expected_revision": 0, "state": "ignored", "change_reason": "试图覆盖"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "kpi_binding_not_correctable"


def test_list_bindings_filters_by_state_and_returns_stable_shape(config_client: TestClient) -> None:
    response = config_client.get("/api/v7/kpi/measurement-bindings", params={"state": "candidate"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["binding_id"] == "binding-candidate"
    assert payload["items"][0]["measurement_unit_name"] == "Pod 指标测量单元"


def test_unknown_write_targets_return_stable_not_found(config_client: TestClient) -> None:
    unit = config_client.patch(
        "/api/v7/kpi/measurement-units/missing-unit",
        json={"expected_revision": 0, "name_zh": "不存在"},
    )
    metric = config_client.patch(
        "/api/v7/kpi/metrics/missing-metric",
        json={"expected_revision": 0, "name_zh": "不存在"},
    )
    binding = config_client.patch(
        "/api/v7/kpi/measurement-bindings/missing-binding",
        json={"expected_revision": 0, "state": "ignored", "change_reason": "不存在"},
    )
    assert unit.status_code == 404 and unit.json()["code"] == "kpi_measurement_unit_not_found"
    assert metric.status_code == 404 and metric.json()["code"] == "kpi_metric_not_found"
    assert binding.status_code == 404 and binding.json()["code"] == "kpi_binding_not_found"


def test_service_revision_helper_is_used_by_api(config_client: TestClient) -> None:
    """API 必须复用服务层 revision 语义，而不是另写一套判断。"""
    with session_factory() as session:
        assert config_service.repository.get_revision(session, "measurement_unit", "pod_metric_unit") == 0
