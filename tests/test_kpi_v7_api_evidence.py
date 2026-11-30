"""T029：证据 API 读取预算、对象边界与损坏隔离。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.kpi_v7 import evidence as evidence_api
from app.api.kpi_v7 import results as results_api
from app.core.config import settings
from app.services.kpi_v7 import snapshot
from tests.kpi_v7_api import build_v7_app, override_auth
from tests.test_kpi_v7_evidence_integration import _cpu_draft
from tests.test_kpi_v7_query import _capture_task_opens, _published_task, _seed_task
from tests.test_kpi_v7_snapshot import EVIDENCE_ID_1, GENERATION_1, RESULT_ID_1, TASK_ID


def _client(*, role: str = "admin", with_results: bool = False) -> TestClient:
    routers = [evidence_api.router, results_api.router] if with_results else [evidence_api.router]
    app = build_v7_app(*routers)
    override_auth(app, role=role)
    return TestClient(app)


@pytest.fixture
def task_root(tmp_path: Path, isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    return _published_task(tmp_path)


def _expected_evidence_files(task_root: Path) -> set[str]:
    generation = f"kpi/generations/{GENERATION_1}"
    result = json.loads((task_root / "kpi" / "generations" / GENERATION_1 / "result.json").read_text(encoding="utf-8"))
    partition = int(RESULT_ID_1[3:11], 16) % 8
    lookup = next(item for item in result["lookup"]["partitions"] if item["partition"] == partition)
    return {
        "kpi/current.json",
        f"{generation}/result.json",
        f"{generation}/manifest.json",
        f"{generation}/{lookup['index_shard']['path']}",
        f"{generation}/{result['result_shards'][0]['path']}",
        f"{generation}/evidence/{EVIDENCE_ID_1}.json",
    }


def test_evidence_api_reads_exactly_six_files(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client()

    with _capture_task_opens(monkeypatch, task_root) as opened:
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics/{RESULT_ID_1}/evidence")

    assert response.status_code == 200, response.text
    assert opened == _expected_evidence_files(task_root)
    assert all("config-snapshot" not in path for path in opened)
    assert all(not path.endswith(".csv") for path in opened)
    assert all("/extracted/" not in path for path in opened)


def test_evidence_api_keeps_non_target_object_out_of_chart(task_root: Path) -> None:
    client = _client()

    response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics/{RESULT_ID_1}/evidence")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result_id"] == RESULT_ID_1
    assert body["object"]["object_key"] == "pod-a"
    assert {point["object_key"] for point in body["points"]} == {"pod-a"}
    assert body["points"][0]["source_line"] >= 1


def test_evidence_api_corruption_does_not_break_summary_or_metrics(task_root: Path) -> None:
    evidence_path = task_root / "kpi" / "generations" / GENERATION_1 / "evidence" / f"{EVIDENCE_ID_1}.json"
    evidence_path.write_text('{"tampered": true}', encoding="utf-8")
    client = _client(with_results=True)

    summary = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/summary")
    metrics = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics")
    evidence = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics/{RESULT_ID_1}/evidence")

    assert summary.status_code == 200, summary.text
    assert metrics.status_code == 200, metrics.text
    assert metrics.json()["total"] == 1
    assert evidence.status_code == 424
    assert evidence.json()["code"] == "kpi_evidence_unavailable"
    assert evidence.json()["detail"]["reason"] == "file_corrupt"
    assert evidence.json()["detail"]["result_id"] == RESULT_ID_1
    assert evidence.json()["detail"]["object_key"] == "pod-a"


def test_evidence_api_projects_source_line_and_frozen_baseline(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _seed_task(TASK_ID)
    draft = _cpu_draft()
    draft.evidences[EVIDENCE_ID_1]["points"][0]["source_line"] = 42
    task_root = settings.output / TASK_ID
    snapshot.publish_snapshot(task_root, draft)
    client = _client()

    response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics/{RESULT_ID_1}/evidence")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["points"][0]["source_line"] == 42
    assert body["baseline"]["status"] == "configured"
    assert body["baseline"]["value_percent"] == 95.0
    assert body["baseline"]["frozen_at"] == "2026-09-18T09:00:00.000Z"
