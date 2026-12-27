"""046 KPI 任务结果 API：首屏、单元对象分页、文件归属与清理边界。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.db import KpiUnitCandidate, session_factory
from app.models.kpi import KpiCandidateConfirmCreate, KpiThresholdPutRequest
from app.services.auth import get_current_user
from app.services.kpi.thresholds import put_threshold
from app.services.kpi.units import confirm_create
from tests.baseline_helpers import Env, setup_env
from tests.fixtures.make_real_package import build_kpi_046_unit_base_fixture


class AuthSessionStub:
    token = "test-token"
    username = "admin"
    role = "admin"


@pytest.fixture()
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSessionStub()
    return TestClient(app)


@pytest.fixture()
def guest_client() -> TestClient:
    app = create_app()
    app.dependency_overrides.pop(get_current_user, None)
    return TestClient(app)


def _run_confirmed_task(env: Env) -> str:
    """用 046 固定样例走到阈值判定任务，避免在 API 测试里重复断言识别逻辑。"""
    from app.cli import run_task

    package = build_kpi_046_unit_base_fixture(env.uploads)
    run_task(
        package,
        task_id="task-kpi-046-results-before",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )
    with session_factory() as session:
        candidates = session.scalars(select(KpiUnitCandidate).where(KpiUnitCandidate.status == "pending")).all()
    for candidate in candidates:
        confirm_create(
            candidate.name_norm,
            KpiCandidateConfirmCreate(
                mode="create",
                unit_code=candidate.name_norm.replace(" ", "_"),
                name_en=candidate.display_name,
                network_element_types=["UMF"],
            ),
        )
    run_task(
        package,
        task_id="task-kpi-046-results-register",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )
    from sqlalchemy import text

    with session_factory() as session:
        metric_id = session.execute(
            text("SELECT metric_id FROM kpi_metrics WHERE column_name = :name"),
            {"name": "CPU Usage(%)"},
        ).scalar_one()
    put_threshold(metric_id, KpiThresholdPutRequest(comparison="above", warn_value=90, fail_value=95))
    run_task(
        package,
        task_id="task-kpi-046-results",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )
    return "task-kpi-046-results"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return setup_env(tmp_path, monkeypatch, assign_rules_to="UMF")


def test_kpi_result_api_reads_task_files_and_purged_state(env: Env, client: TestClient) -> None:
    """结果接口只读冻结产物；清理后必须返回 410 TASK_DATA_PURGED。"""
    task_id = _run_confirmed_task(env)

    response = client.get(f"/api/v1/kpi/tasks/{task_id}/result")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["task_id"] == task_id
    assert payload["rule_status"] == "fail"
    assert payload["network_element_type"] == "UMF"
    assert payload["counts"]["matched_units"] == 4
    assert len(payload["units"]) == 4

    unit_response = client.get(
        f"/api/v1/kpi/tasks/{task_id}/result/units/pod_metric_unit/metrics",
        params={"page_size": 50},
    )
    assert unit_response.status_code == 200, unit_response.text
    unit_payload = unit_response.json()
    assert unit_payload["unit_code"] == "pod_metric_unit"
    assert unit_payload["total"] == 2
    assert {item["column_name"] for item in unit_payload["items"]} == {"CPU Usage(%)", "Physical Memory Usage(%)"}
    assert next(item for item in unit_payload["items"] if item["column_name"] == "CPU Usage(%)")["status"] == "fail"

    from app.services.kpi.results import load_unit_result

    blank_result = load_unit_result(task_id, "pod_metric_unit")
    assert len(blank_result.metrics) == 2

    files_response = client.get(f"/api/v1/kpi/tasks/{task_id}/result/files", params={"outcome": "matched"})
    assert files_response.status_code == 200, files_response.text
    files = files_response.json()
    assert files["total"] == 7
    assert all(item["outcome"] == "matched" for item in files["items"])

    import shutil

    shutil.rmtree(env.task_dir(task_id) / "kpi")
    shutil.rmtree(env.task_dir(task_id) / "prepared/kpi.measurement_units")
    for path in (
        f"/api/v1/kpi/tasks/{task_id}/result",
        f"/api/v1/kpi/tasks/{task_id}/result/units/pod_metric_unit/metrics",
        f"/api/v1/kpi/tasks/{task_id}/result/files",
    ):
        response = client.get(path)
        assert response.status_code == 410, response.text
        assert response.json()["code"] == "TASK_DATA_PURGED"


def test_kpi_result_api_missing_task(env: Env, client: TestClient) -> None:
    response = client.get("/api/v1/kpi/tasks/missing-task/result")
    assert response.status_code == 404
    assert response.json()["code"] == "TASK_NOT_FOUND"


def test_kpi_result_api_is_guest_readable(env: Env, guest_client: TestClient) -> None:
    """KPI 任务结果是只读巡检产物，访客应与任务详情一样可直接查看。"""
    task_id = _run_confirmed_task(env)

    result = guest_client.get(f"/api/v1/kpi/tasks/{task_id}/result")
    assert result.status_code == 200, result.text
    assert result.json()["task_id"] == task_id

    metrics = guest_client.get(
        f"/api/v1/kpi/tasks/{task_id}/result/units/pod_metric_unit/metrics",
        params={"page_size": 50},
    )
    assert metrics.status_code == 200, metrics.text
    metric_id = metrics.json()["items"][0]["metric_id"]

    timeline = guest_client.get(
        f"/api/v1/kpi/tasks/{task_id}/result/units/pod_metric_unit/timeline",
    )
    assert timeline.status_code == 200, timeline.text

    trend = guest_client.get(
        f"/api/v1/kpi/tasks/{task_id}/result/units/pod_metric_unit/trend",
        params={"metric_id": metric_id},
    )
    assert trend.status_code == 200, trend.text

    files = guest_client.get(
        f"/api/v1/kpi/tasks/{task_id}/result/files",
        params={"outcome": "matched"},
    )
    assert files.status_code == 200, files.text
