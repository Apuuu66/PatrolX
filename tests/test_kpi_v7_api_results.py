"""T023：结果 API 首屏读取预算与范围外零读取。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.kpi_v7 import results as results_api
from app.core.config import settings
from tests.kpi_v7_api import build_v7_app, override_auth
from tests.test_kpi_v7_query import (
    _capture_task_opens,
    _expand_all_view_to_nine_shards,
    _published_task,
)
from tests.test_kpi_v7_snapshot import GENERATION_1, TASK_ID


def _client(*, role: str = "admin") -> TestClient:
    app = build_v7_app(results_api.router)
    override_auth(app, role=role)
    return TestClient(app)


@pytest.fixture
def task_root(tmp_path: Path, isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    return _published_task(tmp_path)


def _result(task_root: Path) -> dict:
    path = task_root / "kpi" / "generations" / GENERATION_1 / "result.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _expected_metrics_files(task_root: Path) -> set[str]:
    generation = f"kpi/generations/{GENERATION_1}"
    result = _result(task_root)
    expected = {"kpi/current.json", f"{generation}/result.json"}
    for descriptor in result["views"]["all"]["index_shards"]:
        expected.add(f"{generation}/{descriptor['path']}")
    for descriptor in result["result_shards"]:
        expected.add(f"{generation}/{descriptor['path']}")
    return expected


def _shard_reads(opened: set[str]) -> list[str]:
    return [path for path in opened if "/result-index/" in path or "/result-shards/" in path]


def test_summary_api_reads_exactly_current_and_summary(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client()

    with _capture_task_opens(monkeypatch, task_root) as opened:
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/summary")

    assert response.status_code == 200, response.text
    assert opened == {
        "kpi/current.json",
        f"kpi/generations/{GENERATION_1}/summary.json",
    }


def test_metrics_api_reads_only_root_index_and_page_shards(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client()
    expected = _expected_metrics_files(task_root)

    with _capture_task_opens(monkeypatch, task_root) as opened:
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics")

    assert response.status_code == 200, response.text
    assert opened == expected
    assert len(_shard_reads(opened)) <= 8


def test_first_screen_never_reads_manifest_config_evidence_csv_or_raw_points(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client()

    with _capture_task_opens(monkeypatch, task_root) as opened:
        summary = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/summary")
        metrics = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics")

    assert summary.status_code == 200
    assert metrics.status_code == 200
    allowed = {"kpi/current.json"}
    allowed |= {f"kpi/generations/{GENERATION_1}/summary.json", f"kpi/generations/{GENERATION_1}/result.json"}
    allowed |= {
        f"kpi/generations/{GENERATION_1}/{descriptor['path']}"
        for descriptor in _result(task_root)["views"]["all"]["index_shards"]
    }
    allowed |= {
        f"kpi/generations/{GENERATION_1}/{descriptor['path']}" for descriptor in _result(task_root)["result_shards"]
    }
    assert opened == allowed
    for forbidden in ("manifest.json", "config-snapshot.json", "/evidence/", "/extracted/", ".csv"):
        assert all(forbidden not in path for path in opened), forbidden


@pytest.mark.parametrize("view", ["needs_attention", "team_focus", "all"])
def test_switching_view_never_requests_evidence(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    view: str,
) -> None:
    client = _client()

    with _capture_task_opens(monkeypatch, task_root) as opened:
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?view={view}")

    assert response.status_code == 200, response.text
    assert response.json()["view"] == view
    assert all("/evidence/" not in f"/{path}" for path in opened)
    assert len(_shard_reads(opened)) <= 8


def test_metrics_rejects_more_than_eight_page_shards(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _expand_all_view_to_nine_shards(task_root)
    client = _client()

    with _capture_task_opens(monkeypatch, task_root) as opened:
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=1&page_size=200")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "kpi_result_budget_exceeded"
    assert len(_shard_reads(opened)) <= 8


def test_metrics_page_two_reads_only_its_page_shards(
    task_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """页外 index/row shard 不进入读取集合。"""
    client = _client()

    with _capture_task_opens(monkeypatch, task_root) as opened:
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=2&page_size=1")

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
    # 空页仍需 current + result 根索引，但不得读取任何 shard。
    assert opened == {"kpi/current.json", f"kpi/generations/{GENERATION_1}/result.json"}
    assert _shard_reads(opened) == []
