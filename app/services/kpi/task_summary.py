"""KPI 任务摘要挂载：任务列表只读取紧凑聚合，不加载逐对象结果。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.models.kpi import KpiTaskSummary, TaskKpiStatus
from app.services.kpi.snapshot import load_snapshot

KPI_RULE_CODE = "kpi.measurement_units"
SUMMARY_METADATA_KEY = "kpi_summary"
_SUMMARY_FILE_NAME = "kpi/summary.json"
_UNIT_FIELDS = (
    "unit_code",
    "name",
    "status",
    "period_minutes",
    "judged_metrics",
    "display_only_metrics",
    "ignored_metrics",
    "fail_metrics",
    "warn_metrics",
    "key_metrics",
    "new_metrics",
)


class KpiSummaryError(ValueError):
    """KPI 摘要缺失、非法或与快照不一致。"""


def _load_summary(task_dir: Path) -> KpiTaskSummary | None:
    path = task_dir / _SUMMARY_FILE_NAME
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise KpiSummaryError("KPI 摘要不可读取") from exc
    return KpiTaskSummary.model_validate(payload)


def _status(value: str) -> TaskKpiStatus:
    try:
        return TaskKpiStatus(value)
    except ValueError as exc:
        raise KpiSummaryError("KPI 规则状态非法") from exc


def _compact(summary: KpiTaskSummary) -> dict[str, Any]:
    return {
        "task_id": summary.task_id,
        "rule_version": summary.rule_version,
        "network_element_type": summary.network_element_type,
        "generated_at": summary.generated_at.isoformat(),
        "rule_status": summary.rule_status.value,
        "skip_reason": summary.skip_reason,
        "counts": summary.counts.model_dump(mode="json"),
        "window_start": summary.window_start,
        "window_end": summary.window_end,
        "sample_rows": summary.sample_rows,
        "period_count": summary.period_count,
        "unreliable_rows": summary.unreliable_rows,
        "unreliable_periods": summary.unreliable_periods,
        "judged_metrics": summary.judged_metrics,
        "display_only_metrics": summary.display_only_metrics,
        "ignored_metrics": summary.ignored_metrics,
        "fail_metrics": summary.fail_metrics,
        "warn_metrics": summary.warn_metrics,
        "alerts": [item.model_dump(mode="json") for item in summary.alerts],
        "units": [unit.model_dump(mode="json") for unit in summary.units],
    }


def attach_task_summary(result: Any, task_dir: Path) -> Any:
    """为 KPI 规则结果挂载紧凑摘要；其他规则原样返回。"""
    if getattr(result, "code", None) != KPI_RULE_CODE:
        return result
    if not (task_dir / "prepared" / KPI_RULE_CODE / "snapshot.json").is_file():
        return result
    try:
        snapshot = load_snapshot(task_dir / "prepared")
    except Exception as exc:
        raise KpiSummaryError("KPI 快照不可读取") from exc

    summary = _load_summary(task_dir)
    if summary is None:
        status_value = getattr(result, "status", None)
        status = _status(status_value.value if status_value is not None else "skip")
        summary = KpiTaskSummary(
            task_id=snapshot.task_id,
            rule_version=snapshot.rule_version,
            network_element_type=snapshot.network_element_type,
            generated_at=snapshot.frozen_at,
            rule_status=status,
            skip_reason=getattr(result, "skip_reason", None),
            counts=snapshot.counts,
            units=[],
        )
    if summary.task_id != snapshot.task_id:
        raise KpiSummaryError("KPI 摘要与快照任务不一致")
    if summary.counts != snapshot.counts:
        raise KpiSummaryError("KPI 摘要与快照计数不一致")

    metadata = dict(getattr(result, "metadata", {}))
    metadata[SUMMARY_METADATA_KEY] = _compact(summary)
    return result.model_copy(update={"metadata": metadata})
