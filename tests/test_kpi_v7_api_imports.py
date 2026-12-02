"""T006B：POST /api/v7/kpi/imports 的契约、权限、幂等与事务边界。"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.kpi_v7 import imports as imports_api
from app.models.kpi_v7 import KpiImportResultV7
from tests.kpi_v7_api import build_v7_app, override_auth

CSV = "资源id,中文描述,英文描述\nCPU_1,CPU 使用率,CPU Usage\n"


def _client(*, role: str = "admin") -> TestClient:
    app = build_v7_app(imports_api.router)
    override_auth(app, role=role)
    return TestClient(app)


def _counts(db_path: Path) -> tuple[int, int, int]:
    with sqlite3.connect(db_path) as connection:
        audits = connection.execute("SELECT COUNT(*) FROM kpi_v7_config_audits").fetchone()[0]
        definitions = connection.execute("SELECT COUNT(*) FROM kpi_v7_metric_definitions").fetchone()[0]
        idempotency = connection.execute("SELECT COUNT(*) FROM kpi_v7_idempotency_records").fetchone()[0]
    return audits, definitions, idempotency


def test_import_route_owner_and_operation_id_are_frozen() -> None:
    routes = [route for route in imports_api.router.routes if getattr(route, "path", "") == "/kpi/imports"]
    assert len(routes) == 1
    assert routes[0].operation_id == "createKpiImportV7"  # type: ignore[attr-defined]
    assert routes[0].methods == {"POST"}  # type: ignore[attr-defined]


def test_import_success_returns_201_dto_and_persists_once(isolated_db: Path) -> None:
    client = _client()
    response = client.post(
        "/api/v7/kpi/imports",
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == set(KpiImportResultV7.model_fields)
    assert body["status"] == "succeeded"
    assert body["filename"] == "preset.csv"
    assert body["sha256"] == hashlib.sha256(CSV.encode("utf-8")).hexdigest()
    assert body["schema_version"] == "kpi-v7-preset-v1"
    assert body["counts"] == {
        "total_rows": 1,
        "created_definitions": 1,
        "unchanged_definitions": 0,
        "created_tag_assignments": 0,
        "conflicts": 0,
        "ignored": 0,
    }
    assert body["errors"] == []
    assert response.headers["Idempotency-Replayed"] == "false"
    assert _counts(isolated_db) == (1, 33, 0)


def test_import_replays_same_key_and_fingerprint_without_second_write(isolated_db: Path) -> None:
    client = _client()
    headers = {"Idempotency-Key": "import-key-1"}
    first = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )
    second = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json() == first.json()
    assert second.headers["Idempotency-Replayed"] == "true"
    assert _counts(isolated_db) == (1, 33, 1)


def test_import_same_key_different_fingerprint_conflicts_without_overwrite(isolated_db: Path) -> None:
    client = _client()
    headers = {"Idempotency-Key": "import-key-2"}
    first = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )
    changed = CSV.replace("CPU_1", "CPU_2")
    second = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", changed.encode("utf-8"), "text/csv")},
    )
    replay = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["code"] == "kpi_import_conflict"
    assert replay.status_code == 201
    assert replay.json() == first.json()
    assert _counts(isolated_db) == (1, 33, 1)


def test_failed_import_does_not_consume_key(isolated_db: Path) -> None:
    client = _client()
    headers = {"Idempotency-Key": "import-key-3"}
    invalid = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", b"a,b,c\n", "text/csv")},
    )
    valid = client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert invalid.status_code == 400
    assert invalid.json()["code"] == "kpi_import_invalid"
    assert invalid.json()["detail"]["failure_kind"] == "invalid"
    assert valid.status_code == 201
    assert valid.headers["Idempotency-Replayed"] == "false"
    assert _counts(isolated_db) == (1, 33, 1)


def test_viewer_cannot_import_and_leaves_no_audit(isolated_db: Path) -> None:
    client = _client(role="viewer")
    response = client.post(
        "/api/v7/kpi/imports",
        headers={"Idempotency-Key": "import-key-4"},
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "kpi_write_forbidden"
    assert _counts(isolated_db) == (0, 32, 0)


def test_invalid_idempotency_header_is_rejected_before_business(isolated_db: Path) -> None:
    client = _client()
    response = client.post(
        "/api/v7/kpi/imports",
        headers={"Idempotency-Key": "bad key"},
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert _counts(isolated_db) == (0, 32, 0)


def test_unknown_tag_returns_conflict_detail_without_partial_write(isolated_db: Path) -> None:
    client = _client()
    csv_content = "资源id,中文描述,英文描述,附加标签\nCPU_1,CPU 使用率,CPU Usage,NOPE\n"
    response = client.post(
        "/api/v7/kpi/imports",
        files={"file": ("preset.csv", csv_content.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "kpi_import_conflict"
    assert body["detail"]["failure_kind"] == "conflict"
    assert body["detail"]["errors"][0]["code"] == "unknown_tag"
    assert _counts(isolated_db) == (0, 32, 0)


def test_oversized_import_returns_413(isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.kpi_v7.imports.MAX_IMPORT_BYTES", 8)
    client = _client()
    response = client.post(
        "/api/v7/kpi/imports",
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "kpi_import_too_large"
    assert response.json()["detail"]["failure_kind"] == "too_large"
    assert _counts(isolated_db) == (0, 32, 0)


def test_import_replay_audit_trace_matches_idempotency_record(isolated_db: Path) -> None:
    client = _client()
    headers = {"Idempotency-Key": "import-key-5"}
    client.post(
        "/api/v7/kpi/imports",
        headers=headers,
        files={"file": ("preset.csv", CSV.encode("utf-8"), "text/csv")},
    )

    with sqlite3.connect(isolated_db) as connection:
        connection.row_factory = sqlite3.Row
        audit = connection.execute(
            "SELECT actor, idempotency_operation, idempotency_key, request_fingerprint, response_status "
            "FROM kpi_v7_config_audits"
        ).fetchone()
        record = connection.execute(
            "SELECT actor, idempotency_operation, idempotency_key, request_fingerprint, response_status "
            "FROM kpi_v7_idempotency_records"
        ).fetchone()

    assert audit is not None and record is not None
    assert tuple(audit) == tuple(record)
    assert audit["idempotency_key"] == "import-key-5"
    assert audit["response_status"] == 201
