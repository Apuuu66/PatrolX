"""047 KPI 任务摘要契约测试。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from app.inspectors.base import Inspector
from app.models.kpi import (
    FileOutcome,
    KpiSnapshotCounts,
    KpiTaskSnapshot,
    KpiUnitFile,
)
from app.models.schemas import Priority, RuleCategory, RuleStatus, Severity
from app.services.kpi.task_summary import attach_task_summary
from app.services.unit_runtime import make_result

RULE_CODE = "kpi.measurement_units"


def _result(status: RuleStatus = RuleStatus.SKIP) -> object:
    rule = Inspector(
        code=RULE_CODE,
        name="KPI",
        category=RuleCategory.KPI,
        severity=Severity.MEDIUM,
        priority=Priority.P1,
        rule_version="10.0.0",
        description="",
        recommendation="",
    )
    return make_result(
        rule,
        status=status,
        summary="没有可用测量单元，等待导入或确认候选",
        skip_reason="没有可用测量单元，请先导入或确认候选",
        duration_ms=0,
    )


def _snapshot(task_dir: Path) -> None:
    payload = KpiTaskSnapshot(
        schema_version="1",
        rule_version="10.0.0",
        task_id="task-1",
        network_element_type="UMF",
        frozen_at=datetime.now(UTC),
        format_config_sha256="0" * 64,
        units=[],
        files=[KpiUnitFile(path="kpi/a.csv", outcome=FileOutcome.PENDING_CANDIDATE, period_minutes=15, fragment=0)],
        counts=KpiSnapshotCounts(files_pending_candidate=1, new_candidates=1),
    )
    path = task_dir / "prepared/kpi.measurement_units/snapshot.json"
    path.parent.mkdir(parents=True)
    path.write_text(payload.model_dump_json(), encoding="utf-8")


def test_skip_result_gets_compact_snapshot_summary(tmp_path: Path) -> None:
    task_dir = tmp_path
    _snapshot(task_dir)
    result = _result()
    attached = attach_task_summary(result, task_dir)
    summary = attached.metadata["kpi_summary"]
    assert summary["rule_status"] == "skip"
    assert summary["skip_reason"] == "没有可用测量单元，请先导入或确认候选"
    assert summary["counts"]["files_pending_candidate"] == 1
    assert summary["counts"]["new_candidates"] == 1
    assert summary["units"] == []


def test_existing_result_summary_is_compacted(tmp_path: Path) -> None:
    task_dir = tmp_path
    _snapshot(task_dir)
    payload = {
        "task_id": "task-1",
        "rule_version": "10.0.0",
        "network_element_type": "UMF",
        "generated_at": "2026-12-14T00:00:00+00:00",
        "rule_status": "warn",
        "skip_reason": None,
        "counts": {
            "matched_units": 0,
            "files_matched": 0,
            "files_pending_candidate": 1,
            "files_ignored_unit": 0,
            "files_unit_out_of_scope": 0,
            "files_unit_disabled": 0,
            "files_ne_type_mismatch": 0,
            "files_format_error": 0,
            "files_unrecognized": 0,
            "files_other_fragment": 0,
            "files_other_period": 0,
            "new_candidates": 1,
            "new_metrics": 0,
        },
        "units": [
            {
                "unit_code": "pod_metric_unit",
                "name": "Pod Metric Unit",
                "status": "warn",
                "period_minutes": 15,
                "judged_metrics": 1,
                "display_only_metrics": 0,
                "ignored_metrics": 0,
                "fail_metrics": 0,
                "warn_metrics": 1,
                "key_metrics": 0,
                "new_metrics": 0,
            }
        ],
    }
    path = task_dir / "kpi/summary.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    attached = attach_task_summary(_result(RuleStatus.WARN), task_dir)
    compact = attached.metadata["kpi_summary"]
    assert compact["rule_status"] == "warn"
    assert compact["units"][0]["unit_code"] == "pod_metric_unit"
    assert compact["units"][0]["warn_metrics"] == 1
    assert compact["fail_metrics"] == 0
    assert compact["alerts"] == []
    assert "objects" not in compact["units"][0]
