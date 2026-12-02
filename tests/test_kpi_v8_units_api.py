"""KPI v8 动态测量单元 API 集成测试。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.db import session_factory
from app.models.kpi_v8 import KpiMeasurementUnitV8
from app.services.auth import get_current_user
from app.services.kpi_v8 import resources as resources_service
from app.services.kpi_v8.repository import upsert_resource, upsert_unit_fragment


def _client(*, role: str = "admin") -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSessionStub(
        token=f"test-token-{role}", username=f"test-{role}", role=role
    )
    return TestClient(app)


class AuthSessionStub:
    """与服务层 AuthSession 结构兼容的测试会话。"""

    def __init__(self, *, token: str, username: str, role: str) -> None:
        self.token = token
        self.username = username
        self.role = role


def _seed_unit(
    unit_id: str,
    *,
    code: str,
    name_zh: str,
    name_en: str,
    source: str = "manual",
    fragment: str | None = None,
    fragment_override: bool = True,
) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        resource, _ = upsert_resource(
            session,
            resource_id=unit_id,
            resource_type="MU",
            resource_code=code,
            name_zh=name_zh,
            name_en=name_en,
            semantic_key=resources_service.normalize_text_key(name_en),
            source=source,
            created_at=now,
            updated_at=now,
        )
        if fragment is not None:
            upsert_unit_fragment(
                session,
                unit_resource_id=resource.resource_id,
                fragment=fragment,
                origin="manual" if fragment_override else "derived",
                fragment_override=fragment_override,
                created_at=now,
                updated_at=now,
            )
        session.commit()


def _write_snapshot(
    output_root: Path,
    unit_id: str,
    *,
    columns: list[dict[str, object]],
    task_id: str = "task-latest",
) -> None:
    path = output_root / task_id / "kpi_v8" / "snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "task_id": task_id,
        "published_at": "2026-12-03T00:00:00Z",
        "units": [{"unit_id": unit_id, "code": "unit", "columns": columns}],
        "pending": [],
    }
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")


def _column(key: str, *, files: list[str]) -> dict[str, object]:
    return {
        "source_column_key": key,
        "raw_header": key,
        "semantic_key": key,
        "match_state": "matched",
        "ignored": False,
        "source_files": files,
        "data_status": "undecidable",
    }


def test_unit_list_is_dynamic_and_observed_from_latest_snapshot(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    output_root = tmp_path / "output"
    _seed_unit(
        "MU_POD",
        code="pod_metric_unit",
        name_zh="Pod 指标测量单元",
        name_en="Pod Metric Unit",
        source="preset",
        fragment="pod_metric_unit",
    )
    _seed_unit("MU_SESSION", code="call_session", name_zh="会话单元", name_en="Session Unit")
    _write_snapshot(
        output_root,
        "MU_POD",
        columns=[_column("cpu", files=["pod_15_0.csv", "pod_15_1.csv"]), _column("memory", files=["pod_15_0.csv"])],
    )
    client = _client()

    page = client.get("/api/v8/kpi/measurement-units", params={"page": 1, "page_size": 1})
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 2
    assert len(page.json()["items"]) == 1

    all_units = client.get("/api/v8/kpi/measurement-units")
    assert all_units.status_code == 200
    items = all_units.json()["items"]
    pod = next(item for item in items if item["unit_id"] == "MU_POD")
    unit = KpiMeasurementUnitV8.model_validate(pod)
    assert unit.fragment == "pod_metric_unit"
    assert unit.fragment_override is True
    assert unit.last_matched_file_count == 2
    assert [column.source_column_key for column in unit.observed_columns] == ["cpu", "memory"]
    assert unit.observed_columns[0].source_files == ["pod_15_0.csv", "pod_15_1.csv"]
    session_unit = next(item for item in items if item["unit_id"] == "MU_SESSION")
    assert session_unit["observed_columns"] == []
    assert session_unit["last_matched_file_count"] == 0

    filtered = client.get("/api/v8/kpi/measurement-units", params={"keyword": "session"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["unit_id"] == "MU_SESSION"


def test_manual_unit_create_and_patch_are_admin_only(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _seed_unit(
        "MU_EXISTING",
        code="existing_unit",
        name_zh="既有单元",
        name_en="Existing Unit",
        fragment="existing_fragment",
    )
    client = _client()
    payload = {
        "code": "custom unit",
        "fragment": "custom-file-marker",
        "name_zh": "自定义单元",
        "name_en": "Custom Unit",
    }

    viewer_create = _client(role="viewer").post("/api/v8/kpi/measurement-units", json=payload)
    assert viewer_create.status_code == 403
    assert viewer_create.json()["code"] == "kpi_write_forbidden"

    created = client.post("/api/v8/kpi/measurement-units", json=payload)
    assert created.status_code == 201, created.text
    unit = KpiMeasurementUnitV8.model_validate(created.json())
    assert unit.unit_id == "MU_CUSTOM_UNIT"
    assert unit.fragment == "custom-file-marker"
    assert unit.fragment_override is True
    assert unit.enabled is True

    duplicate = client.post("/api/v8/kpi/measurement-units", json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "kpi_unit_conflict"

    patch = client.patch(
        "/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT",
        json={"fragment": "renamed-marker", "enabled": False},
    )
    assert patch.status_code == 200, patch.text
    updated = KpiMeasurementUnitV8.model_validate(patch.json())
    assert updated.fragment == "renamed-marker"
    assert updated.fragment_override is True
    assert updated.enabled is False

    viewer_patch = _client(role="viewer").patch(
        "/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT",
        json={"enabled": True},
    )
    assert viewer_patch.status_code == 403

    conflict = client.patch(
        "/api/v8/kpi/measurement-units/MU_CUSTOM_UNIT",
        json={"fragment": "existing_fragment"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "kpi_unit_conflict"

    missing = client.patch("/api/v8/kpi/measurement-units/MU_MISSING", json={"enabled": True})
    assert missing.status_code == 404
    assert missing.json()["code"] == "kpi_unit_not_found"


def test_import_does_not_rewrite_overridden_fragment(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    csv_payload = ("resource_id,name_zh,name_en\nMU_NETWORK_UNIT,网络测量单元,Network Unit\n").encode()
    import_result = resources_service.import_resources(
        resources_service.runtime_engine(), csv_payload, mode="commit", actor="import-admin"
    )
    assert import_result.status == "committed"
    client = _client()
    patched = client.patch(
        "/api/v8/kpi/measurement-units/MU_NETWORK_UNIT",
        json={"fragment": "manual-network"},
    )
    assert patched.status_code == 200, patched.text

    replay = resources_service.import_resources(
        resources_service.runtime_engine(),
        ("resource_id,name_zh,name_en\nMU_NETWORK_UNIT,网络测量单元新版,Network Unit v2\n").encode(),
        mode="commit",
        actor="import-admin",
    )
    assert replay.status == "committed"

    unit = KpiMeasurementUnitV8.model_validate(client.get("/api/v8/kpi/measurement-units/MU_NETWORK_UNIT").json())
    assert unit.name_en == "Network Unit v2"
    assert unit.fragment == "manual-network"
    assert unit.fragment_override is True
