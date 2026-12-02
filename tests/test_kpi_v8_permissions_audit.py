"""KPI v8 权限边界与审计覆盖的 API 集成测试。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.db import AuthSession
from app.services.auth import get_current_user
from app.services.kpi_v8.discovered import sync_discovered_metrics_from_snapshot


def _client(*, role: str) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}",
        username=f"test-{role}",
        role=role,
    )
    return TestClient(app)


def _audits(db_path: Path, entity_type: str) -> list[tuple[str, str]]:
    with sqlite3.connect(db_path) as connection:
        return connection.execute(
            "SELECT action, actor FROM kpi_v8_audits WHERE entity_type = ? ORDER BY audit_id",
            (entity_type,),
        ).fetchall()


def _write_snapshot(output_root: Path) -> None:
    path = output_root / "task-latest" / "kpi_v8" / "snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "task_id": "task-latest",
        "published_at": "2026-12-03T00:00:00Z",
        "units": [
            {
                "unit_id": "MU_CUSTOM_UNIT",
                "columns": [
                    {
                        "source_column_key": "cpu_usage",
                        "raw_header": "CPU Usage",
                        "semantic_key": "cpu_usage",
                        "match_state": "matched",
                        "source_files": ["pod_15_0.csv"],
                        "data_status": "undecidable",
                        "candidate_metric_resource_ids": ["ME_211", "ME_212"],
                    },
                    {
                        "source_column_key": "custom_metric",
                        "raw_header": "Custom Metric",
                        "match_state": "discovered",
                        "source_files": ["pod_15_0.csv"],
                        "data_status": "undecidable",
                    },
                ],
            }
        ],
        "pending": [
            {
                "kind": "metric_conflict",
                "path": "kpi/pod_15_0.csv",
                "unit_ids": ["MU_CUSTOM_UNIT"],
                "detail": "cpu_usage",
            }
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_all_v8_write_apis_require_admin_and_write_audit(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """覆盖全部 v8 写入口：viewer 禁写、admin 成功、成功有审计且 403 无审计。"""
    from app.core.config import settings

    output_root = tmp_path / "output"
    monkeypatch.setattr(settings, "output_dir", output_root)
    admin = _client(role="admin")
    viewer = _client(role="viewer")

    csv_payload = (
        "resource_id,name_zh,name_en\n"
        "MU_POD_METRIC_UNIT,Pod 指标测量单元,Pod Metric Unit\n"
        "ME_211,CPU 使用率,CPU Usage\n"
        "ME_212,内存使用率,Memory Usage\n"
    ).encode()
    before_import = _audits(isolated_db, "resource")
    assert (
        viewer.post(
            "/api/v8/kpi/resources/import",
            files={"file": ("resources.csv", csv_payload, "text/csv")},
            data={"mode": "commit"},
        ).status_code
        == 403
    )
    assert _audits(isolated_db, "resource") == before_import
    imported = admin.post(
        "/api/v8/kpi/resources/import",
        files={"file": ("resources.csv", csv_payload, "text/csv")},
        data={"mode": "commit"},
    )
    assert imported.status_code == 202, imported.text
    assert _audits(isolated_db, "resource") == [
        ("created", "test-admin"),
        ("created", "test-admin"),
        ("created", "test-admin"),
    ]

    unit_payload = {
        "code": "custom unit",
        "fragment": "custom-file-marker",
        "name_zh": "自定义单元",
        "name_en": "Custom Unit",
    }
    before_units = _audits(isolated_db, "kpi_v8_measurement_unit")
    assert viewer.post("/api/v8/kpi/measurement-units", json=unit_payload).status_code == 403
    assert _audits(isolated_db, "kpi_v8_measurement_unit") == before_units
    created = admin.post("/api/v8/kpi/measurement-units", json=unit_payload)
    assert created.status_code == 201, created.text
    assert _audits(isolated_db, "kpi_v8_measurement_unit") == [("created", "test-admin")]

    viewer_patch = viewer.patch(
        "/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT",
        json={"enabled": False},
    )
    assert viewer_patch.status_code == 403
    assert _audits(isolated_db, "kpi_v8_measurement_unit") == [("created", "test-admin")]
    patched = admin.patch(
        "/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT",
        json={"enabled": False},
    )
    assert patched.status_code == 200, patched.text
    assert set(_audits(isolated_db, "kpi_v8_measurement_unit")) == {
        ("created", "test-admin"),
        ("updated", "test-admin"),
    }

    _write_snapshot(output_root)
    sync_discovered_metrics_from_snapshot(
        json.loads((output_root / "task-latest" / "kpi_v8" / "snapshot.json").read_text(encoding="utf-8"))
    )
    before_discovered = _audits(isolated_db, "kpi_v8_discovered_metric")
    assert (
        viewer.patch(
            "/api/v8/kpi/metrics/discovered/custom_metric",
            json={"ignored": True},
        ).status_code
        == 403
    )
    assert _audits(isolated_db, "kpi_v8_discovered_metric") == before_discovered
    ignored_metric = admin.patch(
        "/api/v8/kpi/metrics/discovered/custom_metric",
        json={"ignored": True},
    )
    assert ignored_metric.status_code == 200, ignored_metric.text
    assert _audits(isolated_db, "kpi_v8_discovered_metric") == [("ignore", "test-admin")]

    before_column = _audits(isolated_db, "kpi_v8_column_ignore")
    assert viewer.put("/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT/columns/cpu_usage/ignore").status_code == 403
    assert _audits(isolated_db, "kpi_v8_column_ignore") == before_column
    ignored_column = admin.put("/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT/columns/cpu_usage/ignore")
    assert ignored_column.status_code == 200, ignored_column.text
    updated_column = admin.put("/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT/columns/cpu_usage/ignore")
    assert updated_column.status_code == 200, updated_column.text
    assert set(_audits(isolated_db, "kpi_v8_column_ignore")) == {
        ("ignore", "test-admin"),
        ("update", "test-admin"),
    }
    assert admin.delete("/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT/columns/cpu_usage/ignore").status_code == 200
    assert set(_audits(isolated_db, "kpi_v8_column_ignore")) == {
        ("ignore", "test-admin"),
        ("update", "test-admin"),
        ("restore", "test-admin"),
    }

    listed = admin.get("/api/v8/kpi/pending", params={"kind": "metric_conflict", "status": "open"})
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    item_id = listed.json()["items"][0]["item_id"]
    viewer_resolve = viewer.post(
        f"/api/v8/kpi/pending/{item_id}/resolve",
        json={"action": "resolve", "target_resource_id": "ME_211"},
    )
    assert viewer_resolve.status_code == 403
    assert _audits(isolated_db, "kpi_v8_pending") == []
    resolved = admin.post(
        f"/api/v8/kpi/pending/{item_id}/resolve",
        json={"action": "resolve", "target_resource_id": "ME_211"},
    )
    assert resolved.status_code == 200, resolved.text
    assert _audits(isolated_db, "kpi_v8_pending") == [("resolve", "test-admin")]

    thresholds = admin.get("/api/v8/kpi/thresholds")
    assert thresholds.status_code == 200, thresholds.text
    threshold_payload = {
        "config_version": thresholds.json()["config_version"],
        "items": thresholds.json()["items"],
    }
    before_threshold = _audits(isolated_db, "kpi_v8_threshold_config")
    assert viewer.put("/api/v8/kpi/thresholds", json=threshold_payload).status_code == 403
    assert _audits(isolated_db, "kpi_v8_threshold_config") == before_threshold
    saved = admin.put("/api/v8/kpi/thresholds", json=threshold_payload)
    assert saved.status_code == 200, saved.text
    assert _audits(isolated_db, "kpi_v8_threshold_config") == [("replaced", "test-admin")]

    baseline_payload = {
        "version": "config-v1",
        "unit_id": "MU_CUSTOM_UNIT",
        "column_key": "cpu_usage",
        "value": 99.0,
        "source_task_id": "task-latest",
    }
    before_baseline = _audits(isolated_db, "kpi_v8_baseline")
    assert viewer.post("/api/v8/kpi/baselines", json=baseline_payload).status_code == 403
    assert _audits(isolated_db, "kpi_v8_baseline") == before_baseline
    created_baseline = admin.post("/api/v8/kpi/baselines", json=baseline_payload)
    assert created_baseline.status_code == 201, created_baseline.text
    assert _audits(isolated_db, "kpi_v8_baseline") == [("created", "test-admin")]
