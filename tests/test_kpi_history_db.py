"""KPI 历史查询只依赖 SQLite 核心结果，不再读取 JSONL 点索引。"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime

from app.models.schemas import InspectionTask, RuleResult, RuleStatus, Summary, SystemInspection, TaskStats
from app.services import store
from app.services.kpi_history import get_history_trend, get_version_candidates, get_version_compare
from tests.baseline_helpers import setup_env
from tests.kpi_history_helpers import write_daily_history

KPI_CODE = "kpi.measurement_units"
COMPLETED_AT = datetime(2026, 9, 10, 12, tzinfo=UTC)


def _meta(task_id: str, *, completed_at: datetime, version: str = "V1", device_id: str = "device-a") -> InspectionTask:
    rule = RuleResult(
        code=KPI_CODE,
        name="测量单元",
        category="kpi",
        priority=1,
        execution_order=1,
        status=RuleStatus.PASS,
        severity="medium",
        executed_at=completed_at,
    )
    summary = Summary.model_validate({"total": 1, "pass": 1, "warn": 0, "fail": 0, "error": 0, "skip": 0})
    stats = TaskStats.model_validate({**summary.model_dump(by_alias=True), "systems": 1})
    return InspectionTask(
        task_id=task_id,
        name=task_id,
        mode="local",
        status="completed",
        trigger="api",
        created_at=completed_at,
        completed_at=completed_at,
        last_run_at=completed_at,
        duration_ms=60_000,
        stats=stats,
        system=SystemInspection(
            package_file=f"{task_id}.zip",
            package_checksum="d" * 64,
            version=version,
            status="completed",
            summary=summary,
            rules=[rule],
            customer={"device_id": device_id, "product": "UMF"} if device_id else {"product": "UMF"},
        ),
    )


def _record(
    task_id: str,
    *,
    value: float,
    measured_at: str = "2026-09-10T09:00:00+00:00",
    object_key: str = "pod-a",
    period_minutes: int | None = 15,
) -> dict[str, object]:
    return {
        "task_id": task_id,
        "measurement_unit_id": "MU",
        "metric_resource_id": "ME",
        "object_key": object_key,
        "period_minutes": period_minutes,
        "measured_at": measured_at,
        "value": value,
        "source_file": "data/metrics.csv",
        "line_number": 1,
    }


def test_history_queries_survive_scene_removal(tmp_path, monkeypatch) -> None:
    env = setup_env(tmp_path, monkeypatch)
    current = _meta("task-kpi-current", completed_at=COMPLETED_AT, version="V2")
    baseline = _meta("task-kpi-baseline", completed_at=datetime(2026, 9, 9, 12, tzinfo=UTC), version="V1")
    store.save_task_meta(env.output, baseline)
    store.save_task_meta(env.output, current)
    write_daily_history(baseline.task_id, [_record(baseline.task_id, value=100)], output=env.output)
    write_daily_history(current.task_id, [_record(current.task_id, value=120)], output=env.output)

    def snapshot() -> tuple[object, ...]:
        trend = get_history_trend(
            current.task_id,
            rule_code=KPI_CODE,
            measurement_unit_id="MU",
            metric_resource_id="ME",
            object_key="pod-a",
            period_minutes=15,
            output=env.output,
        )
        candidates = get_version_candidates(
            current.task_id,
            rule_code=KPI_CODE,
            measurement_unit_id="MU",
            metric_resource_id="ME",
            object_key="pod-a",
            period_minutes=15,
            output=env.output,
        )
        compare = get_version_compare(
            current.task_id,
            rule_code=KPI_CODE,
            measurement_unit_id="MU",
            metric_resource_id="ME",
            object_key="pod-a",
            period_minutes=15,
            baseline_task_id=baseline.task_id,
            output=env.output,
        )
        return trend.model_dump(mode="json"), candidates.model_dump(mode="json"), compare.model_dump(mode="json")

    before = snapshot()
    assert before[0]["match"]["status"] == "matched"
    assert before[0]["coverage"]["history_point_count"] == 1
    assert before[2]["match"]["status"] == "matched"
    assert [item["version"] for item in before[1]["items"]] == ["V1"]

    shutil.rmtree(env.task_dir(current.task_id))
    shutil.rmtree(env.task_dir(baseline.task_id))

    assert snapshot() == before


def test_legacy_jsonl_is_not_used_as_history_fallback(tmp_path, monkeypatch) -> None:
    env = setup_env(tmp_path, monkeypatch)
    current = _meta("task-jsonl-current", completed_at=COMPLETED_AT, version="V2")
    baseline = _meta("task-jsonl-baseline", completed_at=datetime(2026, 9, 9, 12, tzinfo=UTC), version="V1")
    store.save_task_meta(env.output, baseline)
    store.save_task_meta(env.output, current)
    write_daily_history(current.task_id, [_record(current.task_id, value=120)], output=env.output)
    legacy_path = env.task_dir(baseline.task_id) / "kpi" / "history" / "index.jsonl"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_text(json.dumps(_record(baseline.task_id, value=100)) + "\n", encoding="utf-8")

    result = get_history_trend(
        current.task_id,
        rule_code=KPI_CODE,
        measurement_unit_id="MU",
        metric_resource_id="ME",
        object_key="pod-a",
        period_minutes=15,
        output=env.output,
    )

    assert result.match.status == "no_history"
    assert result.match.reason_code == "history_candidate_index_missing"
