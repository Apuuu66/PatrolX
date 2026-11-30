"""T027：KPI v7 单证据端点契约冻结。

本文件只冻结 HTTP 契约、对象边界与不可用语义；GREEN 由 T028 的
``app/api/kpi_v7/evidence.py`` 闭合。静态 OpenAPI 断言与运行时契约断言并存，
避免只验证 Schema 而漏掉实际状态码、错误 detail 和跨对象串读。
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
    EVIDENCE_ID_1,
    EVIDENCE_ID_2,
    GENERATION_1,
    RESULT_ID_1,
    RESULT_ID_2,
    TASK_ID,
    _draft,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = ROOT / "docs" / "api" / "openapi.yaml"

_EVIDENCE_PATH = "/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence"
_EVIDENCE_SCHEMA = "KpiMetricEvidenceV7"
_UNAVAILABLE_DETAIL_KEYS = {
    "reason",
    "retryable",
    "recovery_hint",
    "task_id",
    "generation_id",
    "evidence_id",
    "result_id",
    "object_key",
}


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


def _publish(tmp_path: Path, *, row_count: int = 2) -> Path:
    _seed_task()
    task_root = settings.output / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1, row_count=row_count))
    return task_root


def _publish_two_objects(tmp_path: Path) -> Path:
    """发布两个对象的结果，用于证明证据不能跨对象串读。"""
    _seed_task()
    task_root = settings.output / TASK_ID
    draft = _draft(GENERATION_1, row_count=2)
    unit = draft.config_snapshot["measurement_units"][0]
    unit["objects"].append({"object_key": "pod-b", "display_name": "Pod B", "revision": 1})
    draft.summary["config_snapshot_sha256"] = _sha256(snapshot.canonical_json_bytes(draft.config_snapshot))
    draft.rows[1]["object"] = {"object_key": "pod-b", "display_name": "Pod B"}
    evidence = draft.evidences[EVIDENCE_ID_2]
    evidence["object"] = {"object_key": "pod-b", "display_name": "Pod B"}
    evidence["points"][0]["object_key"] = "pod-b"
    snapshot.publish_snapshot(task_root, draft)
    return task_root


def _publish_empty_window(tmp_path: Path) -> Path:
    _seed_task()
    task_root = settings.output / TASK_ID
    draft = _draft(GENERATION_1, row_count=1)
    evidence = draft.evidences[EVIDENCE_ID_1]
    evidence["points"] = []
    evidence["daily_summary"] = []
    evidence["empty_state"] = "no_points"
    evidence["summary"]["input_point_count"] = 0
    evidence["summary"]["point_count"] = 0
    evidence["summary"]["effective_point_count"] = 0
    snapshot.publish_snapshot(task_root, draft)
    return task_root


def _generation_root(task_root: Path) -> Path:
    return task_root / "kpi" / "generations" / GENERATION_1


def _evidence_path(task_root: Path, evidence_id: str = EVIDENCE_ID_1) -> Path:
    return _generation_root(task_root) / "evidence" / f"{evidence_id}.json"


def _sync_descriptor(task_root: Path, key: str, payload: bytes) -> None:
    current_path = task_root / "kpi" / "current.json"
    current = json.loads(current_path.read_text(encoding="utf-8"))
    current["files"][key]["size_bytes"] = len(payload)
    current["files"][key]["sha256"] = _sha256(payload)
    current_path.write_text(json.dumps(current), encoding="utf-8")


def _rewrite_evidence(task_root: Path, evidence_id: str, mutate: Callable[[dict[str, Any]], None]) -> None:
    """改写 evidence 并同步 manifest 描述，用于构造 schema_invalid。"""
    path = _evidence_path(task_root, evidence_id)
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    raw = json.dumps(payload).encode("utf-8")
    path.write_bytes(raw)
    manifest_path = _generation_root(task_root) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    relative = f"evidence/{evidence_id}.json"
    for descriptor in manifest["files"]:
        if descriptor["path"] == relative:
            descriptor["size_bytes"] = len(raw)
            descriptor["sha256"] = _sha256(raw)
    manifest_raw = json.dumps(manifest).encode("utf-8")
    manifest_path.write_bytes(manifest_raw)
    _sync_descriptor(task_root, "manifest", manifest_raw)


def _mark_cleaned(task_id: str = TASK_ID) -> None:
    task_db.mark_kpi_v7_purge_completed(
        task_id,
        job_id=f"fence-{task_id}",
        run_id=f"run-{task_id}",
        run_epoch=1,
        request_fingerprint="contract-test",
        paths=["kpi/"],
    )


def _evidence_router():
    try:
        from app.api.kpi_v7 import evidence
    except ModuleNotFoundError:  # pragma: no cover - T028 前的预期 RED
        pytest.fail("T028 尚未实现 app/api/kpi_v7/evidence.py")
    return evidence.router


def _client(*, role: str | None = "admin") -> TestClient:
    app = build_v7_app(_evidence_router())
    if role is not None:
        override_auth(app, role=role)
    return TestClient(app)


def _url(result_id: str = RESULT_ID_1) -> str:
    return f"/api/v7/kpi/tasks/{TASK_ID}/metrics/{result_id}/evidence"


def test_evidence_operation_contract_matches_openapi() -> None:
    spec = _spec()
    operation = spec["paths"][_EVIDENCE_PATH]["get"]
    assert operation["operationId"] == "getKpiMetricEvidenceV7"
    assert operation["security"] == [{"bearerAuth": []}]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": f"#/components/schemas/{_EVIDENCE_SCHEMA}"
    }
    assert {"401", "403", "404", "409", "410", "424", "422", "500"} <= set(operation["responses"])
    assert "424" in operation["responses"]
    assert operation["responses"]["424"]["description"] == "kpi_evidence_unavailable"


def test_evidence_dto_requires_object_period_source_and_baseline() -> None:
    assert {
        "object",
        "window",
        "selection",
        "baseline",
        "summary",
        "daily_summary",
        "points",
        "sources",
        "data_errors",
        "empty_state",
    } <= _properties(_EVIDENCE_SCHEMA)
    assert _properties("KpiEvidenceObjectV7") == {"object_key", "display_name"}
    assert _properties("KpiEvidenceWindowV7") == {"start_at", "end_at", "timezone"}
    assert _properties("KpiEvidenceSelectionV7") == {"volume", "period_minutes", "source_files"}
    assert _properties("KpiEvidenceBaselineV7") == {"status", "value_percent", "frozen_at"}
    assert _properties("KpiEvidenceSourceFileV7") == {
        "source_file_id",
        "relative_path",
        "size_bytes",
        "sha256",
    }


def test_evidence_route_is_mounted_once_with_frozen_operation_id() -> None:
    router = _evidence_router()
    routes = [route for route in router.routes if getattr(route, "path", "").endswith("/evidence")]
    assert len(routes) == 1
    assert routes[0].path == "/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence"  # type: ignore[attr-defined]
    assert routes[0].operation_id == "getKpiMetricEvidenceV7"  # type: ignore[attr-defined]


def test_evidence_returns_exactly_openapi_fields_for_target_result(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client()

    response = client.get(_url(RESULT_ID_1))

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == _properties(_EVIDENCE_SCHEMA)
    assert body["task_id"] == TASK_ID
    assert body["generation_id"] == GENERATION_1
    assert body["evidence_id"] == EVIDENCE_ID_1
    assert body["result_id"] == RESULT_ID_1
    assert body["object"] == {"object_key": "pod-a", "display_name": "Pod A"}
    assert body["window"]["timezone"] == "Asia/Shanghai"
    assert body["selection"]["period_minutes"] == 15
    assert body["selection"]["source_files"][0]["relative_path"].endswith(".csv")
    assert body["baseline"]["status"] == "not_applicable"
    assert body["summary"]["point_count"] == 1
    assert body["points"][0]["source_line"] == 1


def test_evidence_does_not_switch_object_for_other_result(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish_two_objects(tmp_path)
    client = _client()

    first = client.get(_url(RESULT_ID_1))
    second = client.get(_url(RESULT_ID_2))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["result_id"] == RESULT_ID_1
    assert first.json()["evidence_id"] == EVIDENCE_ID_1
    assert first.json()["object"]["object_key"] == "pod-a"
    assert second.json()["result_id"] == RESULT_ID_2
    assert second.json()["evidence_id"] == EVIDENCE_ID_2
    assert second.json()["object"]["object_key"] == "pod-b"


def test_empty_window_is_200_with_no_points(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish_empty_window(tmp_path)
    client = _client()

    response = client.get(_url(RESULT_ID_1))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["points"] == []
    assert body["empty_state"] == "no_points"
    assert body["summary"]["point_count"] == 0


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda path: path.unlink(), "file_missing"),
        (lambda path: path.write_text('{"tampered": true}', encoding="utf-8"), "file_corrupt"),
    ],
)
def test_unavailable_evidence_is_424_with_contract_detail(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutate: Callable[[Path], None],
    reason: str,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    task_root = _publish(tmp_path)
    mutate(_evidence_path(task_root))
    client = _client()

    response = client.get(_url(RESULT_ID_1))

    assert response.status_code == 424, response.text
    body = response.json()
    assert body["code"] == "kpi_evidence_unavailable"
    assert set(body["detail"]) == _UNAVAILABLE_DETAIL_KEYS
    assert body["detail"]["reason"] == reason
    assert body["detail"]["retryable"] is False
    assert body["detail"]["recovery_hint"]
    assert body["detail"]["task_id"] == TASK_ID
    assert body["detail"]["generation_id"] == GENERATION_1
    assert body["detail"]["evidence_id"] == EVIDENCE_ID_1
    assert body["detail"]["result_id"] == RESULT_ID_1
    assert body["detail"]["object_key"] == "pod-a"


def test_schema_invalid_evidence_is_424(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    task_root = _publish(tmp_path)
    _rewrite_evidence(task_root, EVIDENCE_ID_1, lambda payload: payload.pop("object"))
    client = _client()

    response = client.get(_url(RESULT_ID_1))

    assert response.status_code == 424, response.text
    assert response.json()["detail"]["reason"] == "schema_invalid"
    assert response.json()["detail"]["object_key"] == "pod-a"


def test_unknown_metric_result_is_404(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client()

    response = client.get(_url("kr_00000000cccccccccccccccccccccccc"))

    assert response.status_code == 404
    assert response.json()["code"] == "kpi_metric_result_not_found"


def test_scene_cleaned_is_410(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _seed_task()
    _mark_cleaned()
    (settings.output / TASK_ID).mkdir(parents=True)

    response = _client().get(_url(RESULT_ID_1))

    assert response.status_code == 410
    assert response.json()["code"] == "scene_cleaned"


def test_not_ready_is_409(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _seed_task()
    task_db.create_kpi_v7_publication_state(
        TASK_ID,
        transaction_id="txn-contract",
        current_generation_id=GENERATION_1,
    )
    (settings.output / TASK_ID).mkdir(parents=True)

    response = _client().get(_url(RESULT_ID_1))

    assert response.status_code == 409
    assert response.json()["code"] == "kpi_result_not_ready"


def test_busy_result_lock_is_409(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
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
        response = _client().get(_url(RESULT_ID_1))
    finally:
        release.set()
        thread.join(1)

    assert response.status_code == 409
    assert response.json()["code"] == "kpi_result_busy"


def test_evidence_requires_authentication(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client(role=None)

    response = client.get(_url(RESULT_ID_1))

    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


def test_viewer_can_read_evidence(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _publish(tmp_path)
    client = _client(role="viewer")

    response = client.get(_url(RESULT_ID_1))

    assert response.status_code == 200, response.text
