"""T039：基线 API 集成、乐观锁与值编辑事务。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.kpi_v7 import baselines as baselines_api
from app.models.db import (
    KpiV7Baseline,
    KpiV7BaselineRevision,
    KpiV7ConfigAudit,
    KpiV7MetricDefinition,
    session_factory,
)
from tests.kpi_v7_api import build_v7_app, override_auth


def _client(*, role: str = "admin") -> TestClient:
    app = build_v7_app(baselines_api.router)
    override_auth(app, role=role)
    return TestClient(app)


def _seed() -> None:
    now = datetime.now(UTC)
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
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-memory",
                metric_id="MEMORY",
                name_zh="内存使用率",
                name_en="Memory Usage",
                unit_code="percent",
                primary_behavior="memory_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            KpiV7Baseline(
                baseline_id="baseline-cpu",
                version_key="V1",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                baseline_value=80.0,
                state="active",
                source="preset",
                revision=4,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiV7Baseline(
                baseline_id="baseline-memory",
                version_key="V1",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-memory",
                baseline_value=None,
                state="no_baseline",
                source="preset",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


@pytest.fixture
def baseline_client(isolated_db: Path) -> TestClient:
    _seed()
    return _client()


def test_list_and_get_baseline_projection(baseline_client: TestClient) -> None:
    listed = baseline_client.get("/api/v7/kpi/baselines")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 2
    cpu = next(item for item in listed.json()["items"] if item["baseline_id"] == "baseline-cpu")
    assert cpu["baseline_value"] == 80.0
    assert cpu["state"] == "active"
    assert cpu["display_unit"] == "%"
    detail = baseline_client.get("/api/v7/kpi/baselines/baseline-cpu")
    assert detail.status_code == 200
    assert detail.json()["revision"] == 4
    missing = baseline_client.get("/api/v7/kpi/baselines/missing")
    assert missing.status_code == 404 and missing.json()["code"] == "kpi_baseline_not_found"


def test_baseline_versions_aggregate(baseline_client: TestClient) -> None:
    response = baseline_client.get("/api/v7/kpi/baselines/versions")
    assert response.status_code == 200, response.text
    versions = response.json()["items"]
    assert versions == [
        {
            "version": "V1",
            "baseline_count": 2,
            "no_baseline_count": 1,
            "latest_updated_at": versions[0]["latest_updated_at"],
        }
    ]


def test_update_value_increments_revision_and_records_revision_row(baseline_client: TestClient) -> None:
    response = baseline_client.patch(
        "/api/v7/kpi/baselines/baseline-cpu",
        json={"expected_revision": 4, "baseline_value": 95.0, "change_reason": "上调阈值"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["baseline_value"] == 95.0
    assert response.json()["state"] == "active"
    assert response.json()["revision"] == 5
    assert response.json()["last_edited_by"] == "test-admin"
    with session_factory() as session:
        revision = session.scalars(select(KpiV7BaselineRevision)).one()
        assert revision.before_value == 80.0
        assert revision.after_value == 95.0
        audit = session.scalars(select(KpiV7ConfigAudit)).one()
        assert audit.action == "value_change"
        assert audit.actor == "test-admin"


def test_clear_value_enters_no_baseline_atomically(baseline_client: TestClient) -> None:
    response = baseline_client.patch(
        "/api/v7/kpi/baselines/baseline-cpu",
        json={"expected_revision": 4, "baseline_value": None, "change_reason": "清空基线"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["baseline_value"] is None
    assert response.json()["state"] == "no_baseline"
    assert response.json()["revision"] == 5


def test_viewer_cannot_edit_and_revision_stays(baseline_client: TestClient) -> None:
    viewer = _client(role="viewer")
    response = viewer.patch(
        "/api/v7/kpi/baselines/baseline-cpu",
        json={"expected_revision": 4, "baseline_value": 10.0, "change_reason": "越权"},
    )
    assert response.status_code == 403 and response.json()["code"] == "kpi_write_forbidden"
    with session_factory() as session:
        row = session.get(KpiV7Baseline, "baseline-cpu")
        assert row is not None and row.revision == 4 and row.baseline_value == 80.0


def test_revision_conflict_rolls_back_without_revision_row(baseline_client: TestClient) -> None:
    response = baseline_client.patch(
        "/api/v7/kpi/baselines/baseline-cpu",
        json={"expected_revision": 9, "baseline_value": 10.0, "change_reason": "冲突"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "kpi_baseline_revision_conflict"
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KpiV7BaselineRevision)) == 0
        assert session.scalar(select(func.count()).select_from(KpiV7ConfigAudit)) == 0


def test_memory_metric_cannot_have_baseline_value(baseline_client: TestClient) -> None:
    response = baseline_client.patch(
        "/api/v7/kpi/baselines/baseline-memory",
        json={"expected_revision": 0, "baseline_value": 70.0, "change_reason": "内存基线"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "kpi_baseline_unsupported_metric"


def test_baseline_identity_cannot_be_created_or_deleted(baseline_client: TestClient) -> None:
    assert baseline_client.post("/api/v7/kpi/baselines", json={}).status_code == 405
    assert baseline_client.delete("/api/v7/kpi/baselines/baseline-cpu").status_code == 405
