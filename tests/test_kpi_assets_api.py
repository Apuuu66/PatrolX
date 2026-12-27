"""046 单元维护、导入、指标、阈值与标签 API 资产闭环。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.db import (
    KpiMetric,
    KpiMetricTag,
    KpiMetricThreshold,
    KpiTag,
    KpiThresholdAudit,
    KpiUnit,
    KpiUnitAlias,
    KpiUnitAudit,
    KpiUnitCandidate,
    session_factory,
)
from app.services.auth import get_current_user

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


class AuthSessionStub:
    token = "test-token"
    username = "admin"
    role = "admin"


@pytest.fixture()
def client() -> TestClient:
    _clean()
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSessionStub()
    return TestClient(app)


def _clean() -> None:
    from app.models.db import KpiImportEvent, KpiMetricNameLookup

    with session_factory() as session:
        for model in (
            KpiMetricTag,
            KpiThresholdAudit,
            KpiMetricThreshold,
            KpiMetric,
            KpiUnitAudit,
            KpiUnitAlias,
            KpiUnitCandidate,
            KpiUnit,
            KpiImportEvent,
            KpiMetricNameLookup,
            KpiTag,
        ):
            session.query(model).delete()
        session.commit()


def _seed_unit(code: str = "pod_metric_unit", name_en: str = "Pod Metric Unit") -> tuple[KpiUnit, KpiMetric]:
    now = NOW.replace(tzinfo=None)
    with session_factory() as session:
        unit = KpiUnit(
            unit_id="unit-pod",
            unit_code=code,
            name_en=name_en,
            network_element_types=["UMF"],
            enabled=True,
            source="confirm",
            revision=3,
            created_by="local",
            updated_by="local",
            created_at=now,
            updated_at=now,
        )
        metric = KpiMetric(
            metric_id="metric-cpu",
            unit_id=unit.unit_id,
            column_name="CPU Usage(%)",
            column_norm="cpu_usage",
            display_name="CPU Usage(%)",
            ignored=False,
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add_all([unit, metric])
        session.commit()
        return unit, metric


def _csv(name: str, content: str) -> dict[str, tuple[str, bytes]]:
    return {"file": (name, content.encode("utf-8"), "text/csv")}


def test_unit_maintenance_revision_and_audit(client: TestClient) -> None:
    _seed_unit()
    page = client.get("/api/v1/kpi/units", params={"keyword": "Pod", "network_element_type": "UMF"})
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 1

    detail = client.get("/api/v1/kpi/units/unit-pod")
    assert detail.status_code == 200
    assert detail.json()["metric_count"] == 1
    assert detail.json()["judged_metric_count"] == 0

    patch = client.patch(
        "/api/v1/kpi/units/unit-pod",
        json={"name_en": "Pod Metric Unit V2", "aliases": ["Pod Unit"], "network_element_types": ["UMF"]},
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["revision"] == 4

    disable = client.post("/api/v1/kpi/units/unit-pod/disable", json={})
    assert disable.status_code == 200
    assert disable.json()["enabled"] is False
    assert disable.json()["revision"] == 5

    with session_factory() as session:
        audits = session.scalars(select(KpiUnitAudit).where(KpiUnitAudit.unit_id == "unit-pod")).all()
        assert {item.action for item in audits} == {"update", "disable"}


def test_metric_and_threshold_management(client: TestClient) -> None:
    _seed_unit()
    available = client.get("/api/v1/kpi/metrics", params={"ignored": False})
    assert available.status_code == 200, available.text
    assert available.json()["total"] == 1
    ignored = client.get("/api/v1/kpi/metrics", params={"ignored": True})
    assert ignored.status_code == 200, ignored.text
    assert ignored.json()["total"] == 0

    metrics = client.get("/api/v1/kpi/units/unit-pod/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["total"] == 1

    patch = client.patch("/api/v1/kpi/metrics/metric-cpu", json={"display_name": "CPU 使用率"})
    assert patch.status_code == 200
    assert patch.json()["display_name"] == "CPU 使用率"

    invalid = client.put(
        "/api/v1/kpi/metrics/metric-cpu/threshold",
        json={"comparison": "above", "warn_value": 95, "fail_value": 90},
    )
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "KPI_THRESHOLD_INVALID"

    put = client.put(
        "/api/v1/kpi/metrics/metric-cpu/threshold",
        json={"comparison": "above", "warn_value": 90, "fail_value": 95},
    )
    assert put.status_code == 200
    assert put.json()["threshold"]["revision"] == 1

    audits = client.get("/api/v1/kpi/metrics/metric-cpu/threshold-audits")
    assert audits.status_code == 200
    assert audits.json()["total"] == 1

    deleted = client.delete("/api/v1/kpi/metrics/metric-cpu/threshold", params={"actor": "cleanup-user"})
    assert deleted.status_code == 200
    assert deleted.json()["threshold"] is None
    audits_after = client.get("/api/v1/kpi/metrics/metric-cpu/threshold-audits")
    assert audits_after.json()["total"] == 2
    assert audits_after.json()["items"][0]["actor"] == "cleanup-user"


def test_tag_crud_and_metric_tagging(client: TestClient) -> None:
    _seed_unit()
    created = client.post("/api/v1/kpi/tags", json={"name": "业务重点", "color": "#FF0000", "sort_order": 50})
    assert created.status_code == 202, created.text
    tag = created.json()
    assert tag["tag_id"]

    options = client.get("/api/v1/kpi/tags/options")
    assert options.status_code == 200
    assert len(options.json()) >= 5

    conflict = client.post("/api/v1/kpi/tags", json={"name": "团队关注"})
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "KPI_TAG_NAME_CONFLICT"

    tagged = client.put("/api/v1/kpi/metrics/metric-cpu/tags", json={"tag_ids": [tag["tag_id"]]})
    assert tagged.status_code == 200, tagged.text
    assert [item["tag_id"] for item in tagged.json()["tags"]] == [tag["tag_id"]]
    assert tagged.json()["tags"][0]["name"] == "业务重点"

    deleted = client.delete(f"/api/v1/kpi/tags/{tag['tag_id']}")
    assert deleted.status_code == 204
    with session_factory() as session:
        assert session.scalar(select(KpiMetricTag)) is None


def test_unit_catalog_import_preview_and_commit(client: TestClient) -> None:
    csv_data = _csv(
        "units.csv",
        "unit_code,name_en,name_zh,aliases,network_element_types\n"
        "pod_metric_unit,Pod Metric Unit,Pod 指标单元,Pod Unit,UMF\n",
    )
    preview = client.post("/api/v1/kpi/imports/units", params={"mode": "preview"}, files=csv_data)
    assert preview.status_code == 200, preview.text
    assert preview.json()["status"] == "ok"
    with session_factory() as session:
        assert session.scalar(select(KpiUnit)) is None

    commit = client.post("/api/v1/kpi/imports/units", params={"mode": "commit"}, files=csv_data)
    assert commit.status_code == 202, commit.text
    assert commit.headers["location"].startswith("/api/v1/kpi/import-events/")
    event_id = commit.json()["event_id"]
    detail = client.get(f"/api/v1/kpi/import-events/{event_id}")
    assert detail.status_code == 200
    assert detail.json()["kind"] == "unit_catalog"

    conflict = _csv(
        "conflict.csv",
        "unit_code,name_en,network_element_types\nother_unit,Pod Metric Unit,UMF\n",
    )
    bad = client.post("/api/v1/kpi/imports/units", params={"mode": "commit"}, files=conflict)
    assert bad.status_code == 400
    assert bad.json()["code"] == "KPI_IMPORT_CONFLICT"


def test_name_lookup_import_replaces_all(client: TestClient) -> None:
    data = _csv(
        "lookup.csv",
        "metric_id,name_zh,name_en\nME_10382,CPU 使用率,CPU Usage\n",
    )
    commit = client.post("/api/v1/kpi/imports/name-lookup", params={"mode": "commit"}, files=data)
    assert commit.status_code == 202, commit.text
    page = client.get("/api/v1/kpi/name-lookup", params={"keyword": "CPU"})
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 1
