"""T021：KPI v7 summary / metrics 端点契约冻结。

本文件只冻结 HTTP 契约与读取语义；GREEN 由 T022 的
``app/api/kpi_v7/results.py`` 闭合。静态 OpenAPI 断言与运行时契约断言并存，
避免只验证 Schema 而漏掉实际状态码和字段投影。
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app.core.config import settings
from app.models.db import TaskRecord, session_factory
from app.services import task_db
from app.services.kpi_v7 import snapshot
from app.services.kpi_v7.result_lock import task_result_lock
from tests.kpi_v7_api import build_v7_app, override_auth
from tests.test_kpi_v7_snapshot import (
    GENERATION_1,
    GENERATION_2,
    RESULT_ID_1,
    RESULT_ID_2,
    TASK_ID,
    _draft,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"

_SUMMARY_PATH = "/api/v7/kpi/tasks/{task_id}/summary"
_METRICS_PATH = "/api/v7/kpi/tasks/{task_id}/metrics"
_SUMMARY_SCHEMA = "KpiTaskSummaryV7"
_METRICS_SCHEMA = "KpiMetricResultPageV7"
_ITEM_SCHEMA = "KpiMetricResultV7"


def _spec() -> dict[str, Any]:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _schema(name: str) -> dict[str, Any]:
    return _spec()["components"]["schemas"][name]


def _properties(name: str) -> set[str]:
    return set(_schema(name)["properties"])


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _seed_task(task_id: str = TASK_ID) -> None:
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="online",
                status="completed",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={"product": "UMF"},
                package_kind="inspection",
                stats={},
                created_at=datetime.now(UTC),
            )
        )
        session.commit()


def _publish(tmp_path: Path, *, row_count: int = 1) -> Path:
    _seed_task()
    task_root = settings.output / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1, row_count=row_count))
    return task_root


def _generation_root(task_root: Path) -> Path:
    return task_root / "kpi" / "generations" / GENERATION_1


def _sync_descriptor(task_root: Path, key: str, payload: bytes) -> None:
    current_path = task_root / "kpi" / "current.json"
    current = json.loads(current_path.read_text(encoding="utf-8"))
    current["files"][key]["size_bytes"] = len(payload)
    current["files"][key]["sha256"] = _sha256(payload)
    current_path.write_text(json.dumps(current), encoding="utf-8")


def _rewrite_json_file(task_root: Path, filename: str, mutate: Callable[[dict[str, Any]], None]) -> None:
    path = _generation_root(task_root) / filename
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    raw = json.dumps(payload).encode("utf-8")
    path.write_bytes(raw)
    _sync_descriptor(task_root, filename.removesuffix(".json"), raw)


def _mark_empty_result(task_root: Path) -> None:
    def mutate(payload: dict[str, Any]) -> None:
        payload["result_state"] = "empty"
        payload["state_reason"] = "no_effective_points"

    _rewrite_json_file(task_root, "summary.json", mutate)
    _rewrite_json_file(task_root, "result.json", mutate)


def _mark_cleaned(task_id: str = TASK_ID) -> None:
    task_db.mark_kpi_v7_purge_completed(
        task_id,
        job_id=f"fence-{task_id}",
        run_id=f"run-{task_id}",
        run_epoch=1,
        request_fingerprint="contract-test",
        paths=["kpi/"],
    )


def _results_router():
    try:
        from app.api.kpi_v7 import results
    except ModuleNotFoundError:  # pragma: no cover - T022 前的预期 RED
        pytest.fail("T022 尚未实现 app/api/kpi_v7/results.py")
    return results.router


def _client(*, role: str | None = "admin") -> TestClient:
    app = build_v7_app(_results_router())
    if role is not None:
        override_auth(app, role=role)
    return TestClient(app)


def _read_index_shard(task_root: Path, relative: str) -> dict[str, Any]:
    return json.loads((_generation_root(task_root) / relative).read_text(encoding="utf-8"))


def _all_view_entries(task_root: Path) -> list[dict[str, Any]]:
    result = json.loads((_generation_root(task_root) / "result.json").read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = []
    for descriptor in result["views"]["all"]["index_shards"]:
        shard = _read_index_shard(task_root, descriptor["path"])
        entries.extend(shard["entries"])
    return entries


def _rewrite_all_view_shards(task_root: Path, shard_entries: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """按给定分组重建 all 视图 index shard，并同步 result 根与 current 描述。"""
    generation = _generation_root(task_root)
    result = json.loads((generation / "result.json").read_text(encoding="utf-8"))
    descriptors: list[dict[str, Any]] = []
    for index, entries in enumerate(shard_entries):
        shard_id = f"c{index:03x}"
        path = f"result-index/shard-{shard_id}.json"
        ordinal_start = min(entry["ordinal"] for entry in entries)
        ordinal_end = max(entry["ordinal"] for entry in entries)
        payload = {
            "schema_version": "patrolx.kpi.result-index/1",
            "task_id": TASK_ID,
            "generation_id": GENERATION_1,
            "shard_kind": "view",
            "shard_id": shard_id,
            "view": "all",
            "ordinal_start": ordinal_start,
            "ordinal_end": ordinal_end,
            "entries": entries,
        }
        raw = json.dumps(payload).encode("utf-8")
        (generation / path).write_bytes(raw)
        descriptors.append(
            {
                "path": path,
                "shard_kind": "view",
                "size_bytes": len(raw),
                "sha256": _sha256(raw),
                "entry_count": len(entries),
                "ordinal_start": ordinal_start,
                "ordinal_end": ordinal_end,
            }
        )
    result["views"]["all"] = {
        "total": sum(len(entries) for entries in shard_entries),
        "index_shards": descriptors,
    }
    raw = json.dumps(result).encode("utf-8")
    (generation / "result.json").write_bytes(raw)
    _sync_descriptor(task_root, "result", raw)
    return result["views"]["all"]["index_shards"]


def test_results_operation_contract_matches_openapi() -> None:
    spec = _spec()
    for path, operation_id, response_schema in (
        (_SUMMARY_PATH, "getKpiTaskSummaryV7", _SUMMARY_SCHEMA),
        (_METRICS_PATH, "listKpiTaskMetricsV7", _METRICS_SCHEMA),
    ):
        operation = spec["paths"][path]["get"]
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"bearerAuth": []}]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{response_schema}"
        }
        assert {"401", "403", "404", "409", "410", "422", "500"} <= set(operation["responses"])

    metrics_parameters = {item["name"]: item for item in spec["paths"][_METRICS_PATH]["get"]["parameters"]}
    assert metrics_parameters["view"]["schema"]["$ref"] == "#/components/schemas/KpiResultViewV7Enum"
    assert metrics_parameters["page"]["schema"]["default"] == 1
    assert metrics_parameters["page_size"]["schema"]["default"] == 50
    assert metrics_parameters["page_size"]["schema"]["maximum"] == 200
    assert "empty" in _schema("KpiResultStateV7")["enum"]


def test_results_routes_are_mounted_once_with_frozen_operation_ids() -> None:
    router = _results_router()
    routes = [route for route in router.routes if getattr(route, "path", "").startswith("/kpi/tasks/")]
    assert len(routes) == 2
    by_path = {route.path: route for route in routes}  # type: ignore[attr-defined]
    assert by_path["/kpi/tasks/{task_id}/summary"].operation_id == "getKpiTaskSummaryV7"  # type: ignore[attr-defined]
    assert by_path["/kpi/tasks/{task_id}/metrics"].operation_id == "listKpiTaskMetricsV7"  # type: ignore[attr-defined]


def test_summary_returns_exactly_openapi_fields_from_snapshot(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client()

    response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/summary")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == _properties(_SUMMARY_SCHEMA)
    assert body["task_id"] == TASK_ID
    assert body["generation_id"] == GENERATION_1
    assert body["result_contract_version"] == "v7"
    assert body["rule_version"] == "7.0.1"
    assert body["result_state"] == "partial"
    assert body["state_reason"] == "partial_source_errors"
    assert body["counts"]["metric_results_total"] == 1
    assert body["primary_behavior_counts"]["success_rate"] == 1
    assert [unit["measurement_unit_id"] for unit in body["units"]] == [
        "pod_metric_unit",
        "container_metric_unit",
        "call_session_api_statistics",
    ]
    assert body["published_at"]


def test_metrics_returns_exactly_openapi_fields_and_aliases(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client()

    response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == _properties(_METRICS_SCHEMA)
    assert body["page"] == 1
    assert body["page_size"] == 50
    assert body["view"] == "all"
    assert body["total"] == body["view_total"] == 1
    assert body["generation_id"] == GENERATION_1
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == _properties(_ITEM_SCHEMA)
    assert item["metric_result_id"] == RESULT_ID_1
    assert "result_id" not in item
    assert item["today"]["daily_unit_code"] == "percent"
    assert "unit" not in item["today"]
    assert item["baseline"]["value"] is None
    assert "value_percent" not in item["baseline"]


def test_metrics_root_shard_pagination_and_stable_ordering(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    task_root = _publish(tmp_path, row_count=2)
    entries = _all_view_entries(task_root)
    assert [entry["result_id"] for entry in entries] == [RESULT_ID_1, RESULT_ID_2]
    client = _client()

    # 同一 generation 内重复请求必须得到稳定的 ordinal 全序。
    stable = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=1&page_size=2").json()
    assert [item["metric_result_id"] for item in stable["items"]] == [RESULT_ID_1, RESULT_ID_2]
    assert client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=1&page_size=2").json() == stable

    # 跨 root index shard 分页：每页命中不同 shard，且根索引描述保持一致。
    descriptors = _rewrite_all_view_shards(task_root, [[entries[0]], [entries[1]]])
    first = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=1&page_size=1").json()
    second = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=2&page_size=1").json()
    empty = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?page=3&page_size=1").json()

    assert [item["metric_result_id"] for item in first["items"]] == [RESULT_ID_1]
    assert [item["metric_result_id"] for item in second["items"]] == [RESULT_ID_2]
    assert first["total"] == second["total"] == empty["total"] == 2
    assert first["views"]["all"]["index_shards"] == descriptors
    assert second["views"]["all"]["index_shards"] == descriptors
    assert empty["items"] == []
    assert empty["view_total"] == 2


def test_empty_result_state_is_200_not_conflict(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    task_root = _publish(tmp_path, row_count=0)
    _mark_empty_result(task_root)
    client = _client()

    summary = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/summary")
    metrics = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics")

    assert summary.status_code == 200, summary.text
    assert summary.json()["result_state"] == "empty"
    assert summary.json()["state_reason"] == "no_effective_points"
    assert metrics.status_code == 200, metrics.text
    assert metrics.json()["result_state"] == "empty"
    assert metrics.json()["items"] == []
    assert metrics.json()["total"] == 0


def test_stale_generation_is_rejected_without_mixed_results(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client()

    response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics?generation_id={GENERATION_2}")

    assert response.status_code == 409
    assert response.json()["code"] == "kpi_result_generation_stale"


@pytest.mark.parametrize("path", ["/summary", "/metrics"])
def test_busy_result_lock_is_409(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    task_root = _publish(tmp_path)
    started = threading.Event()
    release = threading.Event()

    def hold_exclusive() -> None:
        with task_result_lock(task_root, exclusive=True):
            started.set()
            release.wait(5)

    thread = threading.Thread(target=hold_exclusive)
    thread.start()
    assert started.wait(1)
    try:
        response = _client().get(f"/api/v7/kpi/tasks/{TASK_ID}{path}")
    finally:
        release.set()
        thread.join(1)

    assert response.status_code == 409
    assert response.json()["code"] == "kpi_result_busy"


@pytest.mark.parametrize("path", ["/summary", "/metrics"])
def test_scene_cleaned_is_410(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _seed_task()
    _mark_cleaned()
    (settings.output / TASK_ID).mkdir(parents=True)

    response = _client().get(f"/api/v7/kpi/tasks/{TASK_ID}{path}")

    assert response.status_code == 410
    assert response.json()["code"] == "scene_cleaned"


@pytest.mark.parametrize("path", ["/summary", "/metrics"])
def test_not_ready_is_409(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _seed_task()
    task_db.create_kpi_v7_publication_state(
        TASK_ID,
        transaction_id="txn-contract",
        current_generation_id=GENERATION_1,
    )
    (settings.output / TASK_ID).mkdir(parents=True)

    response = _client().get(f"/api/v7/kpi/tasks/{TASK_ID}{path}")

    assert response.status_code == 409
    assert response.json()["code"] == "kpi_result_not_ready"


def test_results_require_authentication(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client(role=None)

    for path in ("/summary", "/metrics"):
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}{path}")
        assert response.status_code == 401
        assert response.json()["code"] == "unauthorized"


def test_viewer_can_read_results(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client(role="viewer")

    for path in ("/summary", "/metrics"):
        response = client.get(f"/api/v7/kpi/tasks/{TASK_ID}{path}")
        assert response.status_code == 200, response.text
