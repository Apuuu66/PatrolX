"""KPI v8 待处理冲突确认 API 集成测试。"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.inspectors.kpi.measurement import inspector
from app.main import create_app
from app.models.db import AuthSession
from app.models.kpi_v8 import KpiPendingResolveV8
from app.services.auth import get_current_user
from app.services.executor import RuleContext
from app.services.kpi_v8 import pending as pending_service
from app.services.kpi_v8.repository import upsert_resource, upsert_unit_fragment

NOW = datetime(2026, 12, 2, 0, 0, 0, tzinfo=UTC)


def _seed_resources() -> None:
    from app.models.db import session_factory

    with session_factory() as session:
        upsert_resource(
            session,
            resource_id="MU_1",
            resource_type="MU",
            resource_code="1",
            name_zh="测试单元",
            name_en="Test Metric Unit",
            semantic_key="pod_metric_unit",
            source="preset",
            created_at=NOW,
            updated_at=NOW,
        )
        upsert_unit_fragment(
            session,
            unit_resource_id="MU_1",
            fragment="test_metric_unit",
            origin="derived",
            created_at=NOW,
            updated_at=NOW,
        )
        for resource_id in ("ME_211", "ME_212"):
            upsert_resource(
                session,
                resource_id=resource_id,
                resource_type="ME",
                resource_code=resource_id.removeprefix("ME_"),
                name_zh=f"指标 {resource_id}",
                name_en="CPU Usage",
                semantic_key="cpu_usage",
                source="preset",
                created_at=NOW,
                updated_at=NOW,
            )
        session.commit()


def _snapshot(
    task_id: str,
    *,
    published_at: str = "2026-12-02T00:00:00Z",
    detail: str = "cpu_usage",
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "published_at": published_at,
        "units": [
            {
                "unit_id": "MU_1",
                "columns": [
                    {
                        "source_column_key": detail,
                        "match_state": "conflict",
                        "candidate_metric_resource_ids": ["ME_211", "ME_212"],
                    }
                ],
            }
        ],
        "pending": [
            {
                "kind": "metric_conflict",
                "path": "kpi/test_metric_unit_15_0_202609180000.csv",
                "unit_ids": ["MU_1"],
                "detail": detail,
            }
        ],
    }


def _write_snapshot(output_root: Path, task_id: str, payload: dict[str, Any]) -> None:
    path = output_root / task_id / "kpi_v8" / "snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _client(*, role: str = "admin") -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}", username=f"test-{role}", role=role
    )
    return TestClient(app)


def test_conflict_is_listed_and_resolve_persists_alias(isolated_db: Path, tmp_path: Path, monkeypatch) -> None:
    output_root = tmp_path / "output"
    _seed_resources()
    _write_snapshot(output_root, "task_1", _snapshot("task_1"))

    listed = pending_service.list_pending_items(output_root=output_root, kind="metric_conflict", status="open")
    assert listed.total == 1
    item = listed.items[0]
    assert item.kind == "metric_conflict"
    assert item.task_id == "task_1"
    assert item.payload["column_key"] == "cpu_usage"
    assert item.payload["candidate_metric_resource_ids"] == "ME_211,ME_212"

    resolved = pending_service.resolve_pending_item(
        item.item_id,
        KpiPendingResolveV8(action="resolve", target_resource_id="ME_211", note="人工确认"),
        actor="admin",
        output_root=output_root,
    )
    assert resolved.status == "resolved"

    with sqlite3.connect(isolated_db) as connection:
        aliases = connection.execute(
            "SELECT metric_resource_id, alias_key, normalized_alias, origin FROM kpi_v8_metric_aliases"
        ).fetchall()
    assert aliases == [("ME_211", "cpu_usage", "cpu_usage", "manual")]

    replay = pending_service.list_pending_items(output_root=output_root, kind="metric_conflict", status="resolved")
    assert replay.total == 1
    assert replay.items[0].item_id == item.item_id
    with pytest.raises(pending_service.PendingConflictError):
        pending_service.resolve_pending_item(
            item.item_id,
            KpiPendingResolveV8(action="resolve", target_resource_id="ME_212"),
            actor="admin",
            output_root=output_root,
        )


def test_resolve_api_writes_alias_and_requires_admin(isolated_db: Path, tmp_path: Path, monkeypatch) -> None:
    output_root = tmp_path / "output"
    monkeypatch.setattr(pending_service, "default_output_root", lambda: output_root)
    _seed_resources()
    _write_snapshot(output_root, "task_1", _snapshot("task_1"))
    admin_client = _client()
    listed = admin_client.get("/api/v8/kpi/pending", params={"kind": "metric_conflict", "status": "open"})
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert page["total"] == 1
    item_id = page["items"][0]["item_id"]

    response = admin_client.post(
        f"/api/v8/kpi/pending/{item_id}/resolve",
        json={"action": "resolve", "target_resource_id": "ME_211", "note": "人工确认"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "resolved"

    viewer_client = _client(role="viewer")
    replay = viewer_client.post(
        f"/api/v8/kpi/pending/{item_id}/resolve",
        json={"action": "resolve", "target_resource_id": "ME_212"},
    )
    assert replay.status_code == 403
    assert replay.json()["code"] == "kpi_write_forbidden"
    with sqlite3.connect(isolated_db) as connection:
        aliases = connection.execute("SELECT COUNT(*) FROM kpi_v8_metric_aliases").fetchone()[0]
    assert aliases == 1


def test_resolve_conflict_requires_explicit_target_and_does_not_auto_select(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch,
) -> None:
    output_root = tmp_path / "output"
    _seed_resources()
    _write_snapshot(output_root, "task_1", _snapshot("task_1"))
    listed = pending_service.list_pending_items(output_root=output_root, kind="metric_conflict", status="open")
    item = listed.items[0]

    with pytest.raises(pending_service.PendingResolveError):
        pending_service.resolve_pending_item(
            item.item_id,
            KpiPendingResolveV8(action="resolve"),
            actor="admin",
            output_root=output_root,
        )
    with sqlite3.connect(isolated_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM kpi_v8_metric_aliases").fetchone()[0] == 0


def _kpi_csv() -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "Pod Metric Unit",
            "Pod Name",
            "StarTime",
            "EndTime",
            "Period(Minute)",
            "Reliability",
            "Cause",
            "CPU Usage",
        ]
    )
    writer.writerow(["Test Metric Unit", "pod-a", "2026-09-18 09:00:00", "", 15, "Reliable", "", "12.5"])
    return buffer.getvalue().encode()


def _task_context(output_root: Path, task_id: str) -> RuleContext:
    data_dir = output_root / task_id
    path = data_dir / "kpi" / "test_metric_unit_15_0_202609180000.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_kpi_csv())
    return RuleContext(task_id=task_id, data_dir=data_dir, log=lambda *_args, **_kwargs: None)


def test_resolved_alias_is_reused_by_next_task(isolated_db: Path, tmp_path: Path, monkeypatch) -> None:
    """冲突确认沉淀别名后，下一次发现不得再次弹同键冲突。"""
    del monkeypatch
    output_root = tmp_path / "output"
    _seed_resources()
    first = _task_context(output_root, "task_1")
    prepare = inspector.prepare
    assert prepare is not None
    prepare.run(first)

    item = pending_service.list_pending_items(output_root=output_root, kind="metric_conflict").items[0]
    pending_service.resolve_pending_item(
        item.item_id,
        KpiPendingResolveV8(action="resolve", target_resource_id="ME_211"),
        actor="admin",
        output_root=output_root,
    )

    with sqlite3.connect(isolated_db) as connection:
        alias_rows = connection.execute(
            "SELECT metric_resource_id, normalized_alias, origin, enabled FROM kpi_v8_metric_aliases"
        ).fetchall()
    assert alias_rows == [("ME_211", "cpu_usage", "manual", 1)], alias_rows

    second = _task_context(output_root, "task_2")
    prepare.run(second)
    snapshot = json.loads((second.data_dir / "kpi_v8" / "snapshot.json").read_text(encoding="utf-8"))
    assert snapshot["stats"]["metric_conflicts"] == 0
    column = snapshot["units"][0]["columns"][0]
    assert column["match_state"] == "matched"
    assert column["matched_metric_resource_id"] == "ME_211"


def test_service_rejects_unknown_item(isolated_db: Path, tmp_path: Path) -> None:
    with pytest.raises(pending_service.PendingNotFoundError):
        pending_service.resolve_pending_item(
            "missing",
            KpiPendingResolveV8(action="resolve", target_resource_id="ME_211"),
            actor="admin",
            output_root=tmp_path,
        )
