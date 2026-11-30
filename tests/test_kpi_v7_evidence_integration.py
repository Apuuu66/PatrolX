"""T029：KPI v7 单证据集成边界。

覆盖三天窗口、有效点计数、对象边界、来源行号、冻结基线和 evidence 损坏；
断言发布侧 fail-closed，读取侧证据失败不影响 summary/result 快照。
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.models.db import TaskRecord
from app.services.kpi_v7 import evidence, query, snapshot
from tests.test_kpi_v7_snapshot import (
    EVIDENCE_ID_1,
    GENERATION_1,
    RESULT_ID_1,
    RESULT_ID_2,
    TASK_ID,
    _draft,
)


def _seed_task() -> None:
    from app.models.db import session_factory

    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=TASK_ID,
                name=TASK_ID,
                mode="online",
                status="completed",
                trigger="api",
                package_file=f"{TASK_ID}.zip",
                customer={"product": "UMF"},
                package_kind="inspection",
                stats={},
                created_at=datetime.now(UTC),
            )
        )
        session.commit()


def _publish(tmp_path: Path, draft: snapshot.SnapshotDraft | None = None) -> Path:
    _seed_task()
    task_root = tmp_path / "output" / TASK_ID
    snapshot.publish_snapshot(task_root, draft or _draft(GENERATION_1, row_count=2))
    return task_root


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _cpu_draft() -> snapshot.SnapshotDraft:
    """把合成草稿改成 CPU 指标，以覆盖 configured 基线冻结。"""
    draft = _draft(GENERATION_1, row_count=1)
    unit = draft.config_snapshot["measurement_units"][0]
    metric = unit["metrics"][0]
    metric.update(
        {
            "metric_definition_id": "metric-cpu",
            "metric_id": "CPU_USAGE",
            "name_zh": "CPU 使用率",
            "name_en": "CPU Usage",
            "unit_code": "percent",
            "display_unit": "%",
            "primary_behavior": "cpu_guard",
            "source_column": "CPU_USAGE",
        }
    )
    unit["bindings"][0]["metric_definition_id"] = "metric-cpu"
    unit["bindings"][0]["source_column"] = "CPU_USAGE"
    draft.summary["config_snapshot_sha256"] = _sha256(snapshot.canonical_json_bytes(draft.config_snapshot))
    draft.summary["primary_behavior_counts"]["success_rate"] = 0
    draft.summary["primary_behavior_counts"]["cpu_guard"] = 1
    row = draft.rows[0]
    row["metric"].update(
        {
            "metric_definition_id": "metric-cpu",
            "metric_id": "CPU_USAGE",
            "name_zh": "CPU 使用率",
            "name_en": "CPU Usage",
            "unit_code": "percent",
            "display_unit": "%",
            "source_column": "CPU_USAGE",
        }
    )
    row["primary_behavior"] = "cpu_guard"
    row["primary_behavior_label"] = "CPU 使用率"
    row["status"] = "attention"
    row["status_reason"] = "cpu_above_baseline"
    row["today"]["aggregation"] = "max"
    row["today"]["unit"] = "percent"
    for item in row["trend"]:
        item["aggregation"] = "max"
    row["baseline"] = {
        "status": "configured",
        "value_percent": 95.0,
        "frozen_at": "2026-09-18T09:00:00.000Z",
    }
    target = draft.evidences[EVIDENCE_ID_1]
    target["metric"].update(
        {
            "metric_definition_id": "metric-cpu",
            "metric_id": "CPU_USAGE",
            "name_zh": "CPU 使用率",
            "name_en": "CPU Usage",
            "unit_code": "percent",
            "display_unit": "%",
            "primary_behavior": "cpu_guard",
            "source_column": "CPU_USAGE",
        }
    )
    target["baseline"] = dict(row["baseline"])
    return draft


def _result_row(task_root: Path, result_id: str) -> dict[str, Any]:
    result = json.loads((task_root / "kpi" / "generations" / GENERATION_1 / "result.json").read_text(encoding="utf-8"))
    for descriptor in result["result_shards"]:
        shard = json.loads(
            (task_root / "kpi" / "generations" / GENERATION_1 / descriptor["path"]).read_text(encoding="utf-8")
        )
        for row in shard["rows"]:
            if row["result_id"] == result_id:
                return row
    raise AssertionError(f"未找到 result row: {result_id}")


def test_evidence_window_is_three_days_and_points_stay_inside(tmp_path: Path, isolated_db: Path) -> None:
    task_root = _publish(tmp_path)

    payload = evidence.read_active_evidence(task_root, RESULT_ID_1)

    start = _parse_utc(payload.window.start_at)
    end = _parse_utc(payload.window.end_at)
    assert (end - start).days == 3
    assert payload.window.timezone == "Asia/Shanghai"
    for point in payload.points:
        assert start <= _parse_utc(point.star_at) <= end


def test_evidence_summary_counts_reflect_effective_points(tmp_path: Path, isolated_db: Path) -> None:
    draft = _draft(GENERATION_1, row_count=1)
    target = draft.evidences[EVIDENCE_ID_1]
    excluded = dict(target["points"][0])
    excluded["included_in_calculation"] = False
    excluded["exclusion_reason"] = "not_reliable"
    excluded["reliability"] = "NotReliable"
    target["points"].append(excluded)
    target["summary"]["point_count"] = 2
    target["summary"]["effective_point_count"] = 1
    target["summary"]["not_reliable_count"] = 1
    task_root = _publish(tmp_path, draft)

    payload = evidence.read_active_evidence(task_root, RESULT_ID_1)

    assert payload.summary.point_count == len(payload.points) == 2
    assert payload.summary.effective_point_count == 1
    assert payload.summary.not_reliable_count == 1


def test_evidence_rejects_point_outside_three_day_window(tmp_path: Path, isolated_db: Path) -> None:
    draft = _draft(GENERATION_1, row_count=1)
    draft.evidences[EVIDENCE_ID_1]["points"][0]["star_at"] = "2026-09-14T10:00:00.000Z"
    task_root = tmp_path / "output" / TASK_ID

    with pytest.raises(snapshot.KpiSnapshotError):
        snapshot.publish_snapshot(task_root, draft)

    assert not (task_root / "kpi" / "current.json").exists()
    assert not (task_root / "kpi" / "generations" / GENERATION_1).exists()


def test_evidence_rejects_point_from_other_object(tmp_path: Path, isolated_db: Path) -> None:
    draft = _draft(GENERATION_1, row_count=1)
    draft.evidences[EVIDENCE_ID_1]["points"][0]["object_key"] = "pod-b"
    task_root = tmp_path / "output" / TASK_ID

    with pytest.raises(snapshot.KpiSnapshotError):
        snapshot.publish_snapshot(task_root, draft)

    assert not (task_root / "kpi" / "current.json").exists()


def test_evidence_preserves_source_line_and_frozen_baseline(tmp_path: Path, isolated_db: Path) -> None:
    draft = _cpu_draft()
    draft.evidences[EVIDENCE_ID_1]["points"][0]["source_line"] = 42
    task_root = _publish(tmp_path, draft)

    payload = evidence.read_active_evidence(task_root, RESULT_ID_1)

    assert payload.points[0].source_line == 42
    assert payload.baseline.model_dump() == _result_row(task_root, RESULT_ID_1)["baseline"]


def test_corrupt_evidence_does_not_affect_result_snapshot(tmp_path: Path, isolated_db: Path) -> None:
    task_root = _publish(tmp_path)
    evidence_path = task_root / "kpi" / "generations" / GENERATION_1 / "evidence" / f"{EVIDENCE_ID_1}.json"
    evidence_path.write_text('{"tampered": true}', encoding="utf-8")

    summary = query.get_task_summary(task_root, TASK_ID)
    metrics = query.list_metric_results(task_root, TASK_ID, view="all", page=1, page_size=50)
    with pytest.raises(query.KpiEvidenceUnavailableError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)
    healthy = query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_2)

    assert summary.generation_id == GENERATION_1
    assert metrics.total == 2
    assert error_info.value.detail["reason"] == "file_corrupt"
    assert error_info.value.detail["result_id"] == RESULT_ID_1
    assert error_info.value.detail["object_key"] == "pod-a"
    assert healthy.result_id == RESULT_ID_2
