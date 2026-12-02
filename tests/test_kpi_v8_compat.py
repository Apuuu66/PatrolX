"""KPI v8 兼容收尾：v7 冻结标注、旧任务只读回归与一次性升级提示。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from app.models.db import AuthSession
from app.services.auth import get_current_user
from tests.openapi_loader import load_openapi

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = REPO_ROOT / "docs/api/openapi.yaml"
UPGRADE_NOTICE_MESSAGE = "v8 不迁移、不导出 v7 配置，请重新导入资源目录"


def _client(*, role: str) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}",
        username=f"test-{role}",
        role=role,
    )
    return TestClient(app)


def _openapi() -> dict[str, Any]:
    return load_openapi()


def test_all_v7_kpi_operations_are_frozen_in_openapi() -> None:
    document = _openapi()
    operations: list[tuple[str, str, dict[str, Any]]] = []
    for path, path_item in document["paths"].items():
        if not path.startswith("/api/v7/kpi"):
            continue
        for method, operation in path_item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                operations.append((method.upper(), path, operation))
    assert operations, "OpenAPI 缺少 v7 KPI 契约"
    for method, path, operation in operations:
        assert operation.get("deprecated") is True, f"{method} {path} 未标注 deprecated"
        assert "冻结" in operation.get("description", ""), f"{method} {path} 缺少冻结说明"


def test_upgrade_notice_contract_and_one_time_ack(isolated_db: Path) -> None:
    client = _client(role="admin")
    first = client.get("/api/v8/kpi/upgrade-notice")
    assert first.status_code == 200, first.text
    assert first.json() == {
        "required": True,
        "message": UPGRADE_NOTICE_MESSAGE,
        "acknowledged_at": None,
    }

    acked = client.post("/api/v8/kpi/upgrade-notice")
    assert acked.status_code == 200, acked.text
    payload = acked.json()
    assert payload["required"] is False
    assert payload["message"] == UPGRADE_NOTICE_MESSAGE
    assert isinstance(payload["acknowledged_at"], str)
    assert payload["acknowledged_at"].endswith("Z")
    assert client.get("/api/v8/kpi/upgrade-notice").json() == payload

    with sqlite3.connect(isolated_db) as connection:
        audits = connection.execute(
            "SELECT action, actor FROM kpi_v8_audits WHERE entity_type = ?",
            ("kpi_v8_setting",),
        ).fetchall()
        settings = connection.execute(
            "SELECT setting_key, value FROM kpi_v8_settings WHERE setting_key = ?",
            ("v8_upgrade_notice",),
        ).fetchall()
    assert audits == [("acknowledged", "test-admin")]
    assert len(settings) == 1


def test_upgrade_notice_viewer_can_read_but_not_ack(isolated_db: Path) -> None:
    viewer = _client(role="viewer")
    assert viewer.get("/api/v8/kpi/upgrade-notice").status_code == 200
    assert viewer.post("/api/v8/kpi/upgrade-notice").status_code == 403
    with sqlite3.connect(isolated_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM kpi_v8_settings").fetchone()[0] == 0


def test_v7_task_result_read_paths_keep_old_contract_shape(isolated_db: Path, tmp_path: Path, monkeypatch) -> None:
    """旧任务结果走 v7 只读入口时保持原契约字段，且不读取 v8 结果。"""
    from app.core.config import settings
    from tests.test_kpi_v7_query import _published_task
    from tests.test_kpi_v7_snapshot import TASK_ID

    output_root = tmp_path / "output"
    monkeypatch.setattr(settings, "output_dir", output_root)
    task_root = _published_task(tmp_path)
    (task_root / "kpi_v8").mkdir(parents=True, exist_ok=True)
    (task_root / "kpi_v8" / "summary.json").write_text("malformed", encoding="utf-8")

    client = _client(role="viewer")
    summary = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/summary")
    metrics = client.get(f"/api/v7/kpi/tasks/{TASK_ID}/metrics")
    assert summary.status_code == 200, summary.text
    assert metrics.status_code == 200, metrics.text
    assert metrics.json()["items"][0]["metric"]["metric_id"] == "SUCCESS_RATE"
