"""046 候选人工确认 API 契约。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.db import KpiUnit, KpiUnitAlias, KpiUnitCandidate, session_factory
from app.services.auth import get_current_user


class AuthSessionStub:
    def __init__(self) -> None:
        super().__init__()
        self.token = "test-token"
        self.username = "admin"
        self.role = "admin"


@pytest.fixture()
def client() -> TestClient:
    _clean_kpi_tables()
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSessionStub()
    return TestClient(app)


def _clean_kpi_tables() -> None:
    """候选 API 测试使用共享库；每个用例前清空 046 资产表。"""
    from app.models.db import (
        KpiMetric,
        KpiMetricTag,
        KpiMetricThreshold,
        KpiThresholdAudit,
        KpiUnitAudit,
    )

    with session_factory() as session:
        for model in (
            KpiMetricTag,
            KpiMetricThreshold,
            KpiMetric,
            KpiThresholdAudit,
            KpiUnitAudit,
            KpiUnitAlias,
            KpiUnitCandidate,
            KpiUnit,
        ):
            session.query(model).delete()
        session.commit()


def _seed_candidate(
    name_norm: str,
    *,
    display_name: str,
    status: str = "pending",
    ne_types: list[str] | None = None,
) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        session.add(
            KpiUnitCandidate(
                name_norm=name_norm,
                display_name=display_name,
                status=status,
                network_element_types=ne_types or ["UMF"],
                first_seen_at=now,
                last_seen_at=now,
                occurrence_count=1,
                example_path="kpi/a.csv",
                last_task_id="task-1",
            )
        )
        session.commit()


def _seed_unit(code: str, name_en: str, name_norm: str) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        unit = KpiUnit(
            unit_id=f"unit-{code}",
            unit_code=code,
            name_en=name_en,
            network_element_types=["UMF"],
            enabled=True,
            source="confirm",
            revision=1,
            created_by="local",
            updated_by="local",
            created_at=now,
            updated_at=now,
        )
        session.add(unit)
        session.add(
            KpiUnitAlias(
                alias_id=f"alias-{code}",
                unit_id=unit.unit_id,
                name_raw=name_en,
                name_norm=name_norm,
                created_at=now,
            )
        )
        session.commit()


def test_confirm_create_and_ignore_restore(client: TestClient) -> None:
    _seed_candidate("pod metric unit", display_name="Pod Metric Unit")
    page = client.get("/api/v1/kpi/candidates")
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 1

    response = client.get("/api/v1/kpi/candidates/pod%20metric%20unit/suggested-code")
    assert response.status_code == 200
    assert response.json()["unit_code"] == "pod_metric_unit"

    response = client.post(
        "/api/v1/kpi/candidates/pod%20metric%20unit/confirm",
        json={
            "mode": "create",
            "unit_code": "pod_metric_unit",
            "name_en": "Pod Metric Unit",
            "network_element_types": ["UMF"],
        },
    )
    assert response.status_code == 202, response.text
    assert response.headers["location"] == "/api/v1/kpi/candidates/pod%20metric%20unit"
    unit = response.json()["unit"]
    assert unit["unit_code"] == "pod_metric_unit"
    assert unit["source"] == "confirm"
    assert response.json()["candidate"]["status"] == "confirmed"

    with session_factory() as session:
        candidate = session.scalars(
            select(KpiUnitCandidate).where(KpiUnitCandidate.name_norm == "pod metric unit")
        ).one()
        assert candidate.status == "confirmed"
        assert candidate.unit_id == unit["unit_id"]

    response = client.post("/api/v1/kpi/candidates/pod%20metric%20unit/ignore", json={})
    assert response.status_code == 409
    assert response.json()["code"] == "KPI_CANDIDATE_STATE_INVALID"


def test_confirm_merge_uses_alias_and_restore_pending(client: TestClient) -> None:
    _seed_candidate("container metric unit", display_name="Container Metric Unit")
    _seed_unit("pod_metric_unit", "Pod Metric Unit", "pod metric unit")
    response = client.post(
        "/api/v1/kpi/candidates/container%20metric%20unit/confirm",
        json={"mode": "merge", "unit_id": "unit-pod_metric_unit"},
    )
    assert response.status_code == 202, response.text
    assert response.json()["candidate"]["status"] == "confirmed"
    with session_factory() as session:
        alias = session.scalars(select(KpiUnitAlias).where(KpiUnitAlias.name_norm == "container metric unit")).one()
        assert alias.unit_id == "unit-pod_metric_unit"

    _seed_candidate("media metric unit", display_name="Media Metric Unit")
    assert client.post("/api/v1/kpi/candidates/media%20metric%20unit/ignore", json={}).status_code == 202
    assert client.post("/api/v1/kpi/candidates/media%20metric%20unit/restore", json={}).status_code == 202
    with session_factory() as session:
        candidate = session.scalars(
            select(KpiUnitCandidate).where(KpiUnitCandidate.name_norm == "media metric unit")
        ).one()
        assert candidate.status == "pending"
