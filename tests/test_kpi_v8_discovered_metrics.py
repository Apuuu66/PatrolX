"""KPI v8 发现指标治理 API 集成测试。"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from app.models.db import AuthSession
from app.services.auth import get_current_user
from app.services.kpi_v8 import discovered as discovered_service

NOW = datetime(2026, 12, 2, 0, 0, 0, tzinfo=UTC)


def _snapshot(task_id: str, *, published_at: str, detail: str = "unknown_metric") -> dict[str, Any]:
    return {
        "task_id": task_id,
        "published_at": published_at,
        "units": [
            {
                "unit_id": "MU_1",
                "columns": [
                    {
                        "source_column_key": detail,
                        "raw_header": "Unknown Metric",
                        "semantic_key": detail,
                        "match_state": "discovered",
                        "display_only": True,
                    }
                ],
            }
        ],
        "pending": [
            {
                "kind": "discovered_metric",
                "path": "kpi/test_metric_unit_15_0_202609180000.csv",
                "unit_ids": ["MU_1"],
                "detail": detail,
            }
        ],
    }


def _write_snapshot(output_root: Path, task_id: str, payload: dict[str, Any]) -> Path:
    path = output_root / task_id / "kpi_v8" / "snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _client(*, role: str = "admin") -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}", username=f"test-{role}", role=role
    )
    return TestClient(app)


def test_discovered_metric_is_persisted_reused_and_stale_filterable(isolated_db: Path, tmp_path: Path) -> None:
    del tmp_path
    first = _snapshot("task_1", published_at="2026-01-01T00:00:00Z")
    second = _snapshot("task_2", published_at="2026-02-01T00:00:00Z")
    discovered_service.sync_discovered_metrics_from_snapshot(first)
    discovered_service.sync_discovered_metrics_from_snapshot(second)

    page = discovered_service.list_discovered_metrics(now=NOW)
    assert page.total == 1
    item = page.items[0]
    assert item.source_column_key == "unknown_metric"
    assert item.display_name == "Unknown Metric"
    assert item.normalized_key == "unknown_metric"
    assert item.first_task_id == "task_1"
    assert item.last_task_id == "task_2"
    assert item.last_seen_at == "2026-02-01T00:00:00Z"
    assert item.display_only is True
    assert item.ignored is False

    stale = discovered_service.list_discovered_metrics(now=NOW, only_stale=True)
    assert stale.total == 1
    assert stale.items[0].source_column_key == "unknown_metric"


def test_discovered_metric_api_lists_and_patches_ignore(isolated_db: Path, tmp_path: Path, monkeypatch) -> None:
    del tmp_path, monkeypatch
    discovered_service.sync_discovered_metrics_from_snapshot(_snapshot("task_1", published_at="2026-01-01T00:00:00Z"))
    admin_client = _client()
    listed = admin_client.get("/api/v8/kpi/metrics/discovered", params={"keyword": "unknown"})
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["source_column_key"] == "unknown_metric"

    patched = admin_client.patch(
        "/api/v8/kpi/metrics/discovered/unknown_metric",
        json={"ignored": True, "note": "非本场景指标"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["ignored"] is True

    viewer_client = _client(role="viewer")
    replay = viewer_client.patch(
        "/api/v8/kpi/metrics/discovered/unknown_metric",
        json={"ignored": False},
    )
    assert replay.status_code == 403
    assert replay.json()["code"] == "kpi_write_forbidden"

    with sqlite3.connect(isolated_db) as connection:
        rows = connection.execute(
            "SELECT ignored, primary_behavior, updated_by FROM kpi_v8_discovered_metrics"
        ).fetchall()
        audits = connection.execute(
            "SELECT action, actor FROM kpi_v8_audits WHERE entity_type = 'kpi_v8_discovered_metric'"
        ).fetchall()
    assert rows == [(1, "display_only", "test-admin")]
    assert audits == [("ignore", "test-admin")]


def test_discovered_metric_primary_behavior_detaches_display_only(
    isolated_db: Path, tmp_path: Path, monkeypatch
) -> None:
    del isolated_db, tmp_path, monkeypatch
    discovered_service.sync_discovered_metrics_from_snapshot(_snapshot("task_1", published_at="2026-01-01T00:00:00Z"))
    client = _client()
    response = client.patch(
        "/api/v8/kpi/metrics/discovered/unknown_metric",
        json={"primary_behavior": "success_rate"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["display_only"] is False

    restored = client.patch(
        "/api/v8/kpi/metrics/discovered/unknown_metric",
        json={"primary_behavior": "display_only"},
    )
    assert restored.status_code == 200
    assert restored.json()["display_only"] is True


def test_configured_threshold_detaches_discovered_metric(isolated_db: Path, tmp_path: Path, monkeypatch) -> None:
    del isolated_db, tmp_path, monkeypatch
    from app.models.db import session_factory
    from app.services.kpi_v8.repository import set_setting

    with session_factory() as session:
        set_setting(
            session,
            "preset_thresholds",
            {"items": [{"metric_resource_id": "unknown_metric", "matcher": "success_rate"}]},
            updated_at=NOW,
        )
        session.commit()

    discovered_service.sync_discovered_metrics_from_snapshot(_snapshot("task_1", published_at="2026-01-01T00:00:00Z"))
    page = discovered_service.list_discovered_metrics()
    assert page.items[0].display_only is False


def test_discovered_metric_patch_requires_existing_item(isolated_db: Path, tmp_path: Path) -> None:
    del isolated_db, tmp_path
    client = _client()
    response = client.patch(
        "/api/v8/kpi/metrics/discovered/missing",
        json={"ignored": True},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "kpi_discovered_metric_not_found"
