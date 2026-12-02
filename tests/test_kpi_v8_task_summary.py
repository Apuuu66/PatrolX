"""KPI v8 任务摘要聚合与一致性集成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import (
    InspectionTask,
    Priority,
    RuleCategory,
    RuleResult,
    RuleStatus,
    Severity,
    SystemInspection,
    SystemStatus,
    TaskMode,
    TaskStats,
    TaskStatus,
    TaskTrigger,
)
from app.services.store import (
    load_rule_result,
    save_rule_result,
    save_system,
    save_task_meta,
    summary_task,
)
from tests.baseline_helpers import setup_env

client = TestClient(app)
RULE_CODE = "kpi.measurement_units"
GENERATED_AT = "2026-12-03T00:00:00Z"


def _summary(counts_metric_results: int = 1, units_total: int = 1) -> dict[str, object]:
    return {
        "schema_version": "patrolx.kpi.result.v8/1",
        "task_id": "task-v8-summary",
        "generated_at": GENERATED_AT,
        "config_version": "config_v1",
        "rule_version": "8.0.0",
        "status": "ready",
        "state_reason": None,
        "counts": {
            "units_total": units_total,
            "metrics_total": 2,
            "metric_results_total": counts_metric_results,
            "needs_attention_total": 0,
            "no_data_total": 0,
            "conflict_total": 0,
            "ignored_columns_total": 0,
        },
        "pending_total": 0,
        "units": [
            {
                "unit_id": "MU_POD_METRIC_UNIT",
                "code": "Pod Metric Unit",
                "name_zh": "Pod 指标单元",
                "object_count": 1,
                "metrics_total": 1,
                "needs_attention_total": 0,
                "metrics": [
                    {
                        "unit_id": "MU_POD_METRIC_UNIT",
                        "source_column_key": "cpu_usage",
                        "object_key": "pod-a",
                        "object_name": "pod-a",
                        "evaluated_period": "15m",
                        "data_status": "with_data",
                        "judgment": {
                            "status": "pass",
                            "need_action": False,
                            "threshold_source": "preset",
                            "baseline_source": "none",
                            "sustained_points": 1,
                            "sustained_required": 3,
                        },
                        "quality": {"total_rows": 1, "reliable_rows": 1, "invalid_rows": 0, "missing_rows": 0},
                    }
                ],
            }
        ],
    }


def _snapshot() -> dict[str, object]:
    return {
        "schema_version": "patrolx.kpi.snapshot.v8/1",
        "task_id": "task-v8-summary",
        "stats": {
            "units_total": 1,
            "columns_total": 2,
            "objects_total": 1,
            "ignored_columns_total": 0,
            "discovered_metric_columns": 1,
            "metric_conflicts": 0,
        },
    }


def _result() -> RuleResult:
    return RuleResult(
        code=RULE_CODE,
        name="测量单元巡检",
        category=RuleCategory.KPI,
        priority=Priority.P1,
        execution_order=1,
        status=RuleStatus.PASS,
        severity=Severity.MEDIUM,
        summary="KPI v8 检查通过",
        metadata={"metric_result_count": 2},
    )


def _task_with_result(result: RuleResult) -> InspectionTask:
    now = "2026-12-03T00:00:00Z"
    system = SystemInspection(
        package_file="fixture.zip",
        status=SystemStatus.COMPLETED,
        summary={"total": 1, "pass": 1, "warn": 0, "fail": 0, "error": 0, "skip": 0},
        rules=[result],
    )
    return InspectionTask(
        task_id="task-v8-summary",
        name="KPI v8 摘要",
        mode=TaskMode.LOCAL,
        status=TaskStatus.COMPLETED,
        trigger=TaskTrigger.CLI,
        created_at=now,
        completed_at=now,
        stats=TaskStats(total=1, pass_=1, warn=0, fail=0, error=0, skip=0, systems=1),
        system=system,
    )


def test_task_summary_and_api_expose_compact_kpi_v8_summary(tmp_path: Path, monkeypatch) -> None:
    """任务摘要与 API 均可读取压缩后的 v8 摘要，明细仍留在规则结果。"""
    setup_env(tmp_path, monkeypatch)
    task_dir = tmp_path / "output" / "task-v8-summary"
    kpi_dir = task_dir / "kpi_v8"
    kpi_dir.mkdir(parents=True)
    (kpi_dir / "snapshot.json").write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    (kpi_dir / "summary.json").write_text(json.dumps(_summary(), ensure_ascii=False), encoding="utf-8")

    result = _result()
    output_dir = tmp_path / "output"
    save_rule_result(output_dir, "task-v8-summary", result)
    task = _task_with_result(result)
    save_task_meta(output_dir, task)

    stored = load_rule_result(output_dir, "task-v8-summary", RULE_CODE)
    assert stored is not None
    compact = stored.metadata.get("kpi_v8_summary")
    assert isinstance(compact, dict)
    assert compact["counts"] == _summary()["counts"]
    assert compact["status"] == "ready"
    assert compact["units"]
    assert all("metrics" not in unit for unit in compact["units"])

    save_system(output_dir, "task-v8-summary", task.system)
    system_payload = json.loads((task_dir / "system.json").read_text(encoding="utf-8"))
    system_rule = next(item for item in system_payload["rules"] if item["code"] == RULE_CODE)
    assert system_rule["metadata"]["kpi_v8_summary"] == compact

    task_payload = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    task_rule = next(item for item in task_payload["system"]["rules"] if item["code"] == RULE_CODE)
    assert task_rule["metadata"]["kpi_v8_summary"] == compact

    response = client.get("/api/v2/tasks/task-v8-summary/system")
    assert response.status_code == 200
    api_rule = next(item for item in response.json()["rules"] if item["code"] == RULE_CODE)
    assert api_rule["metadata"]["kpi_v8_summary"] == compact


def test_save_rule_result_rejects_summary_inconsistent_with_snapshot(tmp_path: Path) -> None:
    """摘要聚合必须在保存前校验快照计数，不一致时 fail-closed。"""
    task_dir = tmp_path / "task-v8-summary"
    kpi_dir = task_dir / "kpi_v8"
    kpi_dir.mkdir(parents=True)
    (kpi_dir / "snapshot.json").write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    (kpi_dir / "summary.json").write_text(
        json.dumps(_summary(units_total=2), ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="KPI v8 摘要与快照计数不一致"):
        save_rule_result(tmp_path, "task-v8-summary", _result())

    assert not (task_dir / "rules" / f"{RULE_CODE}.json").exists()


def test_summary_task_preserves_compact_kpi_metadata() -> None:
    """任务摘要只保留 v8 聚合元数据，不把逐指标明细放大到 task.json。"""
    result = _result()
    result = result.model_copy(
        update={
            "metadata": {
                "kpi_v8_summary": {
                    "status": "ready",
                    "counts": {"metric_results_total": 2},
                    "units": [{"unit_id": "MU_POD_METRIC_UNIT", "metrics_total": 2}],
                }
            }
        }
    )
    summarized = summary_task(_task_with_result(result))

    assert summarized.system is not None
    rule = summarized.system.rules[0]
    assert rule.metadata["kpi_v8_summary"]["counts"]["metric_results_total"] == 2
    assert rule.metadata["kpi_v8_summary"]["units"][0].get("metrics") is None


def test_save_task_meta_preserves_existing_summary_when_summary_file_missing(tmp_path: Path) -> None:
    """summary 文件缺失时不能因保存链路清洗掉已有的紧凑聚合。"""
    compact = {
        "status": "ready",
        "counts": {"metric_results_total": 1},
        "units": [{"unit_id": "MU_POD_METRIC_UNIT", "metrics_total": 1}],
    }
    result = _result()
    result = result.model_copy(update={"metadata": {"kpi_v8_summary": compact}})
    task = _task_with_result(result)

    save_task_meta(tmp_path, task)

    payload = json.loads((tmp_path / task.task_id / "task.json").read_text(encoding="utf-8"))
    rule = next(item for item in payload["system"]["rules"] if item["code"] == RULE_CODE)
    assert rule["metadata"]["kpi_v8_summary"] == compact
