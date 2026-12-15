"""全新环境识别测量单元的集成测试（US1 / SC-001）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select, text

from tests.baseline_helpers import Env, load_rule, setup_env
from tests.fixtures.make_real_package import build_kpi_046_unit_base_fixture


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    return setup_env(tmp_path, monkeypatch, assign_rules_to="UMF")


def test_empty_database_discovers_four_candidates_and_kpi_skips(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.cli import run_task
    from app.models.db import KpiUnitCandidate, session_factory

    package = build_kpi_046_unit_base_fixture(env.uploads)
    task = run_task(
        package,
        task_id="task-kpi-046-empty",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )
    result = load_rule(env, task.task_id, "kpi.measurement_units")
    assert result["status"] == "skip"
    assert result["skip_reason"]
    assert "没有" in result["skip_reason"] and "测量单元" in result["skip_reason"]

    snapshot = (env.task_dir(task.task_id) / "prepared/kpi.measurement_units/snapshot.json").read_text(encoding="utf-8")
    print("SNAPSHOT", snapshot)
    assert '"schema_version": "1"' in snapshot

    with session_factory() as session:
        rows = session.scalars(select(KpiUnitCandidate).order_by(KpiUnitCandidate.display_name)).all()
        assert [row.display_name for row in rows] == [
            "Call Session 5 0",
            "Container Metric Unit",
            "Media Metric Unit",
            "Pod Metric Unit",
        ]
        assert all(row.status == "pending" for row in rows)
        assert all(row.network_element_types == ["UMF"] for row in rows)
        assert all(row.occurrence_count >= 1 for row in rows)


def test_confirmed_candidates_rebuild_evaluates_thresholds(env: Env) -> None:
    """确认候选并设置阈值后重跑：状态聚合与判定产物落盘。"""
    from app.cli import run_task
    from app.models.db import KpiUnitCandidate, session_factory
    from app.models.kpi import KpiCandidateConfirmCreate
    from app.services.kpi.units import confirm_create

    package = build_kpi_046_unit_base_fixture(env.uploads)
    run_task(
        package,
        task_id="task-kpi-046-before-confirm",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )

    with session_factory() as session:
        candidates = session.scalars(select(KpiUnitCandidate).where(KpiUnitCandidate.status == "pending")).all()
    assert len(candidates) == 4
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

    # 确认后必须先执行一次 prepare，让指标按正式单元自动登记；阈值冻结发生在下一轮快照。
    run_task(
        package,
        task_id="task-kpi-046-register",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )

    from app.models.kpi import KpiThresholdPutRequest
    from app.services.kpi.thresholds import put_threshold

    with session_factory() as session:
        metrics = session.execute(
            text("SELECT metric_id, column_name FROM kpi_metrics WHERE column_name IN (:cpu, :memory, :call)"),
            {"cpu": "CPU Usage(%)", "memory": "Memory Usage(%)", "call": "Call Success Rate(%)"},
        ).all()
    metric_ids = {column_name: metric_id for metric_id, column_name in metrics}
    put_threshold(
        metric_ids["CPU Usage(%)"],
        KpiThresholdPutRequest(comparison="above", warn_value=90, fail_value=95),
    )
    put_threshold(
        metric_ids["Memory Usage(%)"],
        KpiThresholdPutRequest(comparison="above", warn_value=75, fail_value=95),
    )
    put_threshold(
        metric_ids["Call Success Rate(%)"],
        KpiThresholdPutRequest(comparison="below", warn_value=99),
    )

    task = run_task(
        package,
        task_id="task-kpi-046-confirmed",
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )
    result = load_rule(env, task.task_id, "kpi.measurement_units")
    assert result["status"] == "fail"

    task_dir = env.task_dir(task.task_id)
    summary = json.loads((task_dir / "kpi/summary.json").read_text(encoding="utf-8"))
    assert summary["counts"]["matched_units"] == 4
    assert summary["counts"]["files_matched"] == 7
    assert summary["counts"]["files_other_fragment"] == 2
    assert summary["counts"]["files_other_period"] == 1
    snapshot = json.loads((task_dir / "prepared/kpi.measurement_units/snapshot.json").read_text(encoding="utf-8"))
    assert sum(len(unit["files"]) for unit in snapshot["units"]) == 4
    assert {item["unit_code"] for item in summary["units"]} == {
        "call_session_5_0",
        "pod_metric_unit",
        "container_metric_unit",
        "media_metric_unit",
    }
    assert [item["period_minutes"] for item in summary["units"] if item["unit_code"] == "pod_metric_unit"] == [15]
    pod_result = json.loads((task_dir / "kpi/results/pod_metric_unit.json").read_text(encoding="utf-8"))
    assert pod_result["objects"][0]["object_key"] == "__all__"
    assert pod_result["status"] == "fail"
    assert pod_result["unreliable_rows"] == 1
    metric_status = {item["column_name"]: item["status"] for item in pod_result["objects"][0]["metrics"]}
    assert metric_status["CPU Usage(%)"] == "pass"
    object_statuses = {item["object_key"]: item["status"] for item in pod_result["objects"]}
    assert object_statuses["pod-b|node-a"] == "warn"
    assert object_statuses["pod-c|node-a"] == "fail"
    assert metric_status["Physical Memory Usage(%)"] == "not_judged"
    pod_c = next(item for item in pod_result["objects"] if item["object_key"] == "pod-c|node-a")
    failed_cpu = next(item for item in pod_c["metrics"] if item["column_name"] == "CPU Usage(%)")
    assert failed_cpu["worst_sample"]["path"].endswith("Pod_Metric_Unit_15_0_202612140900.csv")
    assert failed_cpu["worst_sample"]["value"] == 95.6

    for unit_code in ("call_session_5_0", "pod_metric_unit", "container_metric_unit", "media_metric_unit"):
        unit_result_path = task_dir / "kpi/results" / f"{unit_code}.json"
        assert unit_result_path.is_file(), unit_result_path
        unit_result = json.loads(unit_result_path.read_text(encoding="utf-8"))
        assert unit_result["unit_code"] == unit_code
        assert unit_result["status"] in {"fail", "warn", "pass", "not_judged"}
        assert isinstance(unit_result["objects"], list)

    assert len(list((task_dir / "kpi/results").glob("*.json"))) == 4


def test_same_task_reruns_prepare_after_unit_confirmation(env: Env) -> None:
    """同任务重跑必须感知测量单元基础数据变化，而不是命中旧 prepare 缓存。"""
    from app.cli import run_task
    from app.models.db import KpiUnitCandidate, session_factory
    from app.models.kpi import KpiCandidateConfirmCreate
    from app.services.kpi.units import confirm_create

    package = build_kpi_046_unit_base_fixture(env.uploads)
    task_id = "task-kpi-046-rerun"
    run_task(
        package,
        task_id=task_id,
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )

    with session_factory() as session:
        candidate = session.scalars(
            select(KpiUnitCandidate).where(KpiUnitCandidate.display_name == "Pod Metric Unit")
        ).one()
    confirm_create(
        candidate.name_norm,
        KpiCandidateConfirmCreate(
            mode="create",
            unit_code="pod_metric_unit",
            name_en="Pod Metric Unit",
            network_element_types=["UMF"],
        ),
    )

    run_task(
        package,
        task_id=task_id,
        customer={"province": "北京", "operator": "移动", "product": "UMF"},
    )

    snapshot = json.loads(
        (env.task_dir(task_id) / "prepared/kpi.measurement_units/snapshot.json").read_text(encoding="utf-8")
    )
    assert [unit["unit_code"] for unit in snapshot["units"]] == ["pod_metric_unit"]
    assert snapshot["counts"]["matched_units"] == 1
    result = load_rule(env, task_id, "kpi.measurement_units")
    assert result["status"] == "skip"
    assert result["skip_reason"] == "threshold_judgment_not_ready"
    metric_values = {item["key"]: item["value"] for item in result["metrics"]}
    assert metric_values["judged_metrics"] == 0
    assert metric_values["display_only_metrics"] == 2
    logs = [
        json.loads(line) for line in (env.task_dir(task_id) / "execution.log").read_text(encoding="utf-8").splitlines()
    ]
    assert any(event["message"] == "prepare_cache_rebuild" for event in logs)
