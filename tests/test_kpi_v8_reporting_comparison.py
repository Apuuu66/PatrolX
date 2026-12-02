"""KPI v8 结果 API、报告/导出、跨任务对比与清理回归。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app
from app.models.db import init_db, session_factory
from app.models.schemas import Summary, SystemInspection, SystemStatus
from app.services.auth import AuthSession, get_current_user
from app.services.report import render_report
from app.services.task_data_purge import claim_purge_job, enqueue_purge_job, run_purge_job


class AuthSessionStub(AuthSession):
    """测试认证会话。"""


def _client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSessionStub(
        token="test-token", username="test-admin", role="admin"
    )
    return TestClient(app)


def _metric(unit_id: str = "MU_POD", *, value: float | None = 99.95, need_action: bool = False) -> dict[str, object]:
    return {
        "unit_id": unit_id,
        "source_column_key": "call_success_rate",
        "metric_resource_id": "ME_211",
        "object_key": "pod-a",
        "object_name": "pod-a",
        "value": value,
        "unit": "%",
        "evaluated_period": "15m",
        "data_status": "with_data",
        "judgment": {
            "status": "pass" if not need_action else "warn",
            "need_action": need_action,
            "threshold_source": "preset",
            "baseline_source": "none",
            "sustained_points": 1,
            "sustained_required": 3,
        },
        "quality": {"total_rows": 2, "reliable_rows": 2, "invalid_rows": 0, "missing_rows": 0},
    }


def _summary(task_id: str, *, value: float | None = 99.95, need_action: bool = False) -> dict[str, object]:
    return {
        "schema_version": "patrolx.kpi.result.v8/1",
        "task_id": task_id,
        "generated_at": "2026-12-03T00:00:00Z",
        "config_version": f"cfg-{task_id}",
        "rule_version": "8.0.1",
        "status": "ready",
        "state_reason": None,
        "counts": {
            "units_total": 1,
            "metrics_total": 1,
            "metric_results_total": 1,
            "needs_attention_total": int(need_action),
            "no_data_total": 0,
            "conflict_total": 0,
            "ignored_columns_total": 0,
        },
        "pending_total": 0,
        "units": [
            {
                "unit_id": "MU_POD",
                "code": "pod_metric_unit",
                "name_zh": "Pod 指标单元",
                "object_count": 1,
                "metrics_total": 1,
                "needs_attention_total": int(need_action),
                "metrics": [_metric(value=value, need_action=need_action)],
            }
        ],
    }


def _snapshot(task_id: str) -> dict[str, object]:
    return {
        "schema_version": "patrolx.kpi.snapshot.v8/1",
        "task_id": task_id,
        "config_version": f"cfg-{task_id}",
        "published_at": "2026-12-03T00:00:00Z",
        "stats": {
            "units_total": 1,
            "columns_total": 1,
            "objects_total": 1,
            "ignored_columns_total": 0,
            "discovered_metric_columns": 1,
            "metric_conflicts": 0,
        },
        "units": [],
        "files": [],
        "pending": [],
        "ignored_files": [],
    }


def _write_result(output_root: Path, task_id: str, *, value: float | None = 99.95, need_action: bool = False) -> None:
    root = output_root / task_id / "kpi_v8"
    root.mkdir(parents=True, exist_ok=True)
    summary = _summary(task_id, value=value, need_action=need_action)
    (root / "summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    (root / "snapshot.json").write_text(json.dumps(_snapshot(task_id), ensure_ascii=False), encoding="utf-8")
    evidence = {
        "schema_version": "patrolx.kpi.evidence.v8/1",
        "task_id": task_id,
        "unit_id": "MU_POD",
        "source_column_key": "call_success_rate",
        "object_key": "pod-a",
        "file_path": "kpi/pod.csv",
        "evaluated_period": "15m",
        "points": [
            {
                "timestamp": "2026-12-03T00:00:00Z",
                "value": value,
                "reliability": "reliable",
                "cause": "",
                "included_in_calculation": value is not None,
            }
        ],
    }
    (root / "evidence" / "MU_POD" / "call_success_rate" / "pod-a.json").parent.mkdir(parents=True, exist_ok=True)
    (root / "evidence" / "MU_POD" / "call_success_rate" / "pod-a.json").write_text(
        json.dumps(evidence, ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture()
def output_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "output"
    root.mkdir()
    monkeypatch.setattr(settings, "output_dir", root)
    return root


def test_result_and_evidence_apis_return_frozen_summary(output_root: Path) -> None:
    client = _client()
    _write_result(output_root, "task-current")
    response = client.get("/api/v8/kpi/tasks/task-current/result")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["task_id"] == "task-current"
    assert payload["units"][0]["metrics"][0]["object_key"] == "pod-a"

    evidence = client.get("/api/v8/kpi/tasks/task-current/result/evidence/MU_POD/call_success_rate/pod-a")
    assert evidence.status_code == 200, evidence.text
    assert evidence.json()["points"][0]["value"] == 99.95


def test_result_api_uses_consistent_cleaned_state(output_root: Path) -> None:
    client = _client()
    output_root.mkdir(exist_ok=True)
    for path in ("/api/v8/kpi/tasks/task-cleaned/result", "/api/v8/kpi/tasks/task-cleaned/result/export"):
        response = client.get(path)
        assert response.status_code == 410
        assert response.json()["code"] == "kpi_result_gone"


def test_export_csv_and_excel_match_result_rows(output_root: Path) -> None:
    client = _client()
    _write_result(output_root, "task-export")
    csv = client.get("/api/v8/kpi/tasks/task-export/result/export", params={"format": "csv"})
    assert csv.status_code == 200
    assert csv.headers["content-type"].startswith("text/csv")
    assert "task_id,unit_id" in csv.text
    assert "task-export,MU_POD" in csv.text

    excel = client.get("/api/v8/kpi/tasks/task-export/result/export", params={"format": "excel"})
    assert excel.status_code == 200
    assert excel.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def test_comparison_reads_retained_snapshots(output_root: Path) -> None:
    client = _client()
    _write_result(output_root, "task-old", value=99.90)
    _write_result(output_root, "task-current", value=99.95)
    response = client.get(
        "/api/v8/kpi/tasks/task-current/comparison",
        params={"unit_id": "MU_POD", "source_column_key": "call_success_rate", "object_key": "pod-a", "limit": 2},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["task_id"] == "task-current"
    assert [item["task_id"] for item in payload["items"]] == ["task-old", "task-current"]
    assert [item["value"] for item in payload["items"]] == [99.90, 99.95]


def test_comparison_marks_cleaned_tasks(output_root: Path) -> None:
    client = _client()
    _write_result(output_root, "task-current")
    response = client.get(
        "/api/v8/kpi/tasks/task-current/comparison",
        params={"unit_id": "MU_POD", "source_column_key": "call_success_rate", "object_key": "pod-a"},
    )
    assert response.status_code == 200
    assert response.json()["items"] == [
        {
            "task_id": "task-current",
            "state": "available",
            "generated_at": "2026-12-03T00:00:00Z",
            "value": 99.95,
            "evaluated_period": "15m",
            "data_status": "with_data",
            "judgment_status": "pass",
            "need_action": False,
        }
    ]


def test_task_cleanup_removes_kpi_v8_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output_root = tmp_path / "output"
    upload_root = tmp_path / "uploads"
    output_root.mkdir()
    upload_root.mkdir()
    kpi_dir = output_root / "task-cleanup" / "kpi_v8"
    kpi_dir.mkdir(parents=True)
    (kpi_dir / "summary.json").write_text("{}", encoding="utf-8")
    upload_dir = upload_root / "task-cleanup"
    upload_dir.mkdir()

    monkeypatch.setattr(settings, "output_dir", output_root)
    monkeypatch.setattr(settings, "uploads_dir", upload_root)
    monkeypatch.setattr(settings, "sqlite_path", tmp_path / "patrolx.db")
    init_db()
    with session_factory() as session:
        job = enqueue_purge_job(
            "task-cleanup",
            job_kind="task_data",
            paths=(f"output:{'task-cleanup'}", f"uploads:{'task-cleanup'}"),
            session=session,
            commit=False,
        )
        session.commit()
    claimed = claim_purge_job(job.job_id)
    assert claimed is not None
    result = run_purge_job(job.job_id, root=output_root, uploads_root=upload_root)
    assert result.status == "completed"
    assert not kpi_dir.exists()
    assert not upload_dir.exists()


def test_html_report_renders_kpi_v8_summary_and_actions(tmp_path: Path) -> None:
    output_root = tmp_path / "output"
    _write_result(output_root, "task-report", need_action=True)
    system = SystemInspection(
        package_file="sample.zip",
        status=SystemStatus.COMPLETED,
        summary=Summary(total=0, pass_=0, warn=0, fail=0, error=0, skip=0),
        rules=[],
    )
    report_path = render_report(output_root, "task-report", system)
    report = report_path.read_text(encoding="utf-8")
    assert "<h2>KPI v8 巡检结果</h2>" in report
    assert "Pod 指标单元" in report
    assert "需处理" in report
    assert "<b>1</b> 项" in report
    assert "call_success_rate" in report
    assert "pod-a" in report
    assert "kpi_v8/evidence/MU_POD/call_success_rate/pod-a.json" in report
    assert "status-warn" in report


def test_html_report_omits_kpi_v8_when_result_cleaned(tmp_path: Path) -> None:
    output_root = tmp_path / "output"
    output_root.mkdir()
    system = SystemInspection(
        package_file="sample.zip",
        status=SystemStatus.COMPLETED,
        summary=Summary(total=0, pass_=0, warn=0, fail=0, error=0, skip=0),
        rules=[],
    )
    report_path = render_report(output_root, "task-cleaned-report", system)
    assert "KPI v8 巡检结果" not in report_path.read_text(encoding="utf-8")


def test_malformed_kpi_summary_returns_unsupported_and_report_omits_section(tmp_path: Path, output_root: Path) -> None:
    root = output_root / "task-invalid" / "kpi_v8"
    root.mkdir(parents=True)
    (root / "summary.json").write_text('{"schema_version":"bad","task_id":"task-invalid"}', encoding="utf-8")
    (root / "snapshot.json").write_text("{}", encoding="utf-8")
    client = _client()
    response = client.get("/api/v8/kpi/tasks/task-invalid/result")
    assert response.status_code == 422
    assert response.json()["code"] == "kpi_result_unsupported"

    system = SystemInspection(
        package_file="sample.zip",
        status=SystemStatus.COMPLETED,
        summary=Summary(total=0, pass_=0, warn=0, fail=0, error=0, skip=0),
        rules=[],
    )
    report_path = render_report(output_root, "task-invalid", system)
    assert "KPI v8 巡检结果" not in report_path.read_text(encoding="utf-8")
