"""KPI v8 测量单元列忽略治理集成测试。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.db import AuthSession
from app.services.auth import get_current_user
from app.services.kpi_v8 import column_ignore
from app.services.kpi_v8.evaluator import evaluate_task
from app.services.kpi_v8.snapshot import publish_snapshot

UNIT_ID = "MU_POD_METRIC_UNIT"
COLUMN_KEY = "cpu_usage"


def _seed_unit() -> None:
    from app.models.db import session_factory
    from app.services.kpi_v8.repository import upsert_resource, upsert_unit_fragment

    now = column_ignore._utc_now()
    with session_factory() as session:
        resource, _ = upsert_resource(
            session,
            resource_id=UNIT_ID,
            resource_type="MU",
            resource_code="pod_metric_unit",
            name_zh="Pod 指标测量单元",
            name_en="Pod Metric Unit",
            semantic_key="pod metric unit",
            source="preset",
            created_at=now,
            updated_at=now,
        )
        upsert_unit_fragment(
            session,
            unit_resource_id=resource.resource_id,
            fragment="pod_metric_unit",
            origin="manual",
            fragment_override=True,
            created_at=now,
            updated_at=now,
        )
        session.commit()


def _snapshot(task_id: str = "task-ignore") -> dict[str, Any]:
    return {
        "task_id": task_id,
        "published_at": "2026-12-02T00:00:00Z",
        "units": [
            {
                "unit_id": UNIT_ID,
                "code": "pod_metric_unit",
                "name_zh": "Pod 指标测量单元",
                "name_en": "Pod Metric Unit",
                "columns": [
                    {
                        "source_column_key": COLUMN_KEY,
                        "raw_header": "CPU Usage(%)",
                        "semantic_key": COLUMN_KEY,
                        "match_state": "discovered",
                        "ignored": False,
                        "source_files": ["pod_metric_unit_15_0_202612020000.csv"],
                        "data_status": "undecidable",
                    }
                ],
            }
        ],
        "pending": [],
    }


def _write_snapshot(output_root: Path, task_id: str = "task-ignore", snapshot: dict[str, Any] | None = None) -> None:
    path = output_root / task_id / "kpi_v8" / "snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot or _snapshot(task_id), ensure_ascii=False), encoding="utf-8")


def _client(*, role: str = "admin") -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}", username=f"test-{role}", role=role
    )
    return TestClient(app)


def test_column_ignore_is_persistent_and_can_restore_discovery(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    output_root = tmp_path / "output"
    _seed_unit()
    _write_snapshot(output_root)

    unit = column_ignore.set_column_ignored(
        UNIT_ID,
        COLUMN_KEY,
        ignored=True,
        actor="admin",
        output_root=output_root,
    )
    assert unit.unit_id == UNIT_ID
    assert unit.fragment == "pod_metric_unit"
    assert unit.fragment_override is True
    assert unit.last_matched_file_count == 1
    observed = unit.observed_columns[0]
    assert observed.source_column_key == COLUMN_KEY
    assert observed.match_state == "discovered"
    assert observed.ignored is True
    assert column_ignore.ignored_columns(output_root=output_root) == {UNIT_ID: {COLUMN_KEY}}

    restored = column_ignore.set_column_ignored(
        UNIT_ID,
        COLUMN_KEY,
        ignored=False,
        actor="admin",
        output_root=output_root,
    )
    assert restored.observed_columns[0].ignored is False
    assert column_ignore.ignored_columns(output_root=output_root) == {}


def test_ignore_mark_enters_snapshot_stats_and_excludes_judgment(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_db, monkeypatch
    root = tmp_path / "task"
    root.mkdir()
    csv_path = root / "pod_metric_unit_15_0_202612020000.csv"
    csv_path.write_text(
        "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        "Pod Metric Unit,pod-a,2026-12-02 09:00:00,2026-12-02 09:15:00,15,Reliable,,88.40\n",
        encoding="utf-8",
    )

    # 用真实发现结果直接构造快照；此处验证发布与评估的冻结协议。
    from app.services.kpi_v8.discovery import DiscoveryUnitInput, discover_task

    discovery = discover_task(
        root=root,
        task_id="task-ignore",
        units=[
            DiscoveryUnitInput(
                unit_id=UNIT_ID,
                code="pod_metric_unit",
                name_zh="Pod 指标测量单元",
                name_en="Pod Metric Unit",
                fragments=("pod_metric_unit",),
            )
        ],
        metric_resources=[],
        config_version="test-v1",
    )
    published = publish_snapshot(
        root,
        discovery,
        ignored_columns={UNIT_ID: {COLUMN_KEY}},
        now=column_ignore._utc_now(),
    )
    snapshot = json.loads(published.path.read_text(encoding="utf-8"))
    assert snapshot["stats"]["ignored_columns_total"] == 1
    assert snapshot["units"][0]["columns"][0]["ignored"] is True

    evaluation = evaluate_task(root, discovery, ignored_columns={UNIT_ID: {COLUMN_KEY}})
    assert evaluation.metrics == ()


def test_column_ignore_api_persists_row_and_requires_admin(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output_root = tmp_path / "output"
    monkeypatch.setattr(column_ignore, "default_output_root", lambda: output_root)
    _seed_unit()
    _write_snapshot(output_root)
    admin_client = _client()

    response = admin_client.put(f"/api/v8/kpi/measurement-units/{UNIT_ID}/columns/{COLUMN_KEY}/ignore")
    assert response.status_code == 200, response.text
    assert response.json()["observed_columns"][0]["ignored"] is True

    viewer_client = _client(role="viewer")
    replay = viewer_client.put(f"/api/v8/kpi/measurement-units/{UNIT_ID}/columns/{COLUMN_KEY}/ignore")
    assert replay.status_code == 403
    assert replay.json()["code"] == "kpi_write_forbidden"

    restored = admin_client.delete(f"/api/v8/kpi/measurement-units/{UNIT_ID}/columns/{COLUMN_KEY}/ignore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["observed_columns"][0]["ignored"] is False

    with sqlite3.connect(isolated_db) as connection:
        rows = connection.execute("SELECT COUNT(*) FROM kpi_v8_column_ignores").fetchone()[0]
        audits = connection.execute(
            "SELECT action, actor FROM kpi_v8_audits WHERE entity_type = 'kpi_v8_column_ignore'"
        ).fetchall()
    assert rows == 0
    assert audits == [("ignore", "test-admin"), ("restore", "test-admin")]


def test_unknown_unit_or_column_returns_contract_errors(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_db
    output_root = tmp_path / "output"
    monkeypatch.setattr(column_ignore, "default_output_root", lambda: output_root)
    _seed_unit()
    _write_snapshot(output_root)
    client = _client()

    missing_unit = client.put(f"/api/v8/kpi/measurement-units/MISSING/columns/{COLUMN_KEY}/ignore")
    assert missing_unit.status_code == 404
    assert missing_unit.json()["code"] == "kpi_unit_not_found"

    missing_column = client.put(f"/api/v8/kpi/measurement-units/{UNIT_ID}/columns/missing/ignore")
    assert missing_column.status_code == 409
    assert missing_column.json()["code"] == "kpi_column_conflict"


def test_prepare_freezes_persistent_ignore_and_excludes_result(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.inspectors.kpi.measurement import inspector
    from app.services.executor import RuleContext

    output_root = tmp_path / "output"
    data_dir = output_root / "task-prepare"
    monkeypatch.setattr(column_ignore, "default_output_root", lambda: output_root)
    _seed_unit()
    data_dir.mkdir(parents=True)
    (data_dir / "pod_metric_unit_15_0_202612020000.csv").write_text(
        "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        "Pod Metric Unit,pod-a,2026-12-02 09:00:00,2026-12-02 09:15:00,15,Reliable,,88.40\n",
        encoding="utf-8",
    )
    context = RuleContext(task_id="task-prepare", data_dir=data_dir, log=lambda *_args, **_kwargs: None)
    prepare = inspector.prepare
    assert prepare is not None and prepare.run is not None
    prepare.run(context)

    first_snapshot = json.loads((data_dir / "kpi_v8" / "snapshot.json").read_text(encoding="utf-8"))
    first_unit = next(item for item in first_snapshot["units"] if item["unit_id"] == UNIT_ID)
    assert first_unit["columns"][0]["ignored"] is False
    column_ignore.set_column_ignored(
        UNIT_ID,
        COLUMN_KEY,
        ignored=True,
        actor="admin",
        output_root=output_root,
    )
    prepare.run(context)

    snapshot = json.loads((data_dir / "kpi_v8" / "snapshot.json").read_text(encoding="utf-8"))
    unit = next(item for item in snapshot["units"] if item["unit_id"] == UNIT_ID)
    assert unit["columns"][0]["ignored"] is True
    assert snapshot["stats"]["ignored_columns_total"] == 1
    assert snapshot["snapshot_sha256"] != first_snapshot["snapshot_sha256"]

    inspector.run(context)
    summary = json.loads((data_dir / "kpi_v8" / "summary.json").read_text(encoding="utf-8"))
    assert summary["counts"]["metrics_total"] == 1
    assert summary["counts"]["metric_results_total"] == 0
    assert summary["counts"]["ignored_columns_total"] == 1
    unit_summary = next(item for item in summary["units"] if item["unit_id"] == UNIT_ID)
    assert unit_summary["metrics"] == []
