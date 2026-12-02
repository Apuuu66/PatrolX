"""KPI v8 任务摘要聚合与一致性校验。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

KPI_RULE_CODE = "kpi.measurement_units"
SUMMARY_METADATA_KEY = "kpi_v8_summary"
_SUMMARY_DIR_NAME = "kpi_v8"
_SUMMARY_FILE_NAME = "summary.json"
_SNAPSHOT_FILE_NAME = "snapshot.json"
_COMPACT_UNIT_FIELDS = (
    "unit_id",
    "code",
    "name_zh",
    "object_count",
    "metrics_total",
    "needs_attention_total",
)


class KpiSummaryError(ValueError):
    """摘要聚合输入缺失、非法或与快照计数不一致。"""


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise KpiSummaryError(f"KPI v8 文件不可读: {path.name}") from exc
    if not isinstance(payload, dict):
        raise KpiSummaryError(f"KPI v8 文件结构非法: {path.name}")
    return payload


def _count(payload: Mapping[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise KpiSummaryError(f"KPI v8 摘要计数非法: {key}")
    return value


def _validate_against_snapshot(summary: Mapping[str, Any], snapshot: Mapping[str, Any]) -> None:
    summary_counts = summary.get("counts")
    snapshot_stats = snapshot.get("stats")
    if not isinstance(summary_counts, Mapping) or not isinstance(snapshot_stats, Mapping):
        raise KpiSummaryError("KPI v8 摘要与快照计数不一致")

    cross_file_counts = {
        "units_total": "units_total",
        "metrics_total": "columns_total",
        "ignored_columns_total": "ignored_columns_total",
        "conflict_total": "metric_conflicts",
    }
    mismatches: dict[str, dict[str, int]] = {}
    for summary_key, snapshot_key in cross_file_counts.items():
        summary_value = _count(summary_counts, summary_key)
        snapshot_value = _count(snapshot_stats, snapshot_key)
        if summary_value != snapshot_value:
            mismatches[summary_key] = {"summary": summary_value, "snapshot": snapshot_value}
    if mismatches:
        raise KpiSummaryError("KPI v8 摘要与快照计数不一致", {"mismatches": mismatches})


def _validate_internal_counts(summary: Mapping[str, Any]) -> None:
    counts = summary.get("counts")
    units = summary.get("units")
    if not isinstance(counts, Mapping) or not isinstance(units, list):
        raise KpiSummaryError("KPI v8 摘要结构非法")

    unit_count = _count(counts, "units_total")
    if unit_count != len(units):
        raise KpiSummaryError("KPI v8 摘要与逐单元计数不一致", {"field": "units_total"})

    metric_results = 0
    needs_attention = 0
    no_data = 0
    for unit in units:
        if not isinstance(unit, Mapping):
            raise KpiSummaryError("KPI v8 摘要单元结构非法")
        metrics = unit.get("metrics")
        if not isinstance(metrics, list):
            raise KpiSummaryError("KPI v8 摘要单元缺少指标结果")
        unit_metrics_total = _count(unit, "metrics_total")
        unit_needs_attention = _count(unit, "needs_attention_total")
        if unit_metrics_total != len(metrics) or unit_needs_attention != sum(
            isinstance(metric, Mapping) and bool(metric.get("judgment", {}).get("need_action")) for metric in metrics
        ):
            raise KpiSummaryError("KPI v8 摘要与逐指标计数不一致", {"unit_id": unit.get("unit_id")})
        metric_results += unit_metrics_total
        needs_attention += unit_needs_attention
        no_data += sum(isinstance(metric, Mapping) and metric.get("data_status") == "no_data" for metric in metrics)
    if _count(counts, "metric_results_total") != metric_results:
        raise KpiSummaryError("KPI v8 摘要与逐指标计数不一致", {"field": "metric_results_total"})
    if _count(counts, "needs_attention_total") != needs_attention:
        raise KpiSummaryError("KPI v8 摘要与逐指标计数不一致", {"field": "needs_attention_total"})
    if _count(counts, "no_data_total") != no_data:
        raise KpiSummaryError("KPI v8 摘要与逐指标质量计数不一致", {"field": "no_data_total"})


def validate_task_summary(summary: Mapping[str, Any], snapshot: Mapping[str, Any]) -> None:
    """校验摘要、逐单元/逐指标计数和快照冻结计数的一致性。"""
    if summary.get("task_id") != snapshot.get("task_id"):
        raise KpiSummaryError("KPI v8 摘要与快照任务不一致")
    _validate_against_snapshot(summary, snapshot)
    _validate_internal_counts(summary)


def compact_task_summary(summary: Mapping[str, Any]) -> dict[str, Any]:
    """生成任务摘要使用的 v8 聚合；逐指标明细不进入 task.json。"""
    units = summary.get("units")
    if not isinstance(units, list):
        raise KpiSummaryError("KPI v8 摘要单元结构非法")
    compact_units: list[dict[str, Any]] = []
    for unit in units:
        if not isinstance(unit, Mapping):
            raise KpiSummaryError("KPI v8 摘要单元结构非法")
        compact_units.append({key: unit.get(key) for key in _COMPACT_UNIT_FIELDS})
    return {
        "schema_version": summary.get("schema_version"),
        "task_id": summary.get("task_id"),
        "generated_at": summary.get("generated_at"),
        "config_version": summary.get("config_version"),
        "status": summary.get("status"),
        "state_reason": summary.get("state_reason"),
        "counts": summary.get("counts"),
        "pending_total": summary.get("pending_total"),
        "units": compact_units,
    }


def attach_task_summary(result: Any, task_dir: Path) -> Any:
    """读取并校验 ``kpi_v8/summary.json`` 后挂载紧凑聚合。"""
    if getattr(result, "code", None) != KPI_RULE_CODE:
        return result
    metadata = dict(getattr(result, "metadata", {}))
    existing_summary = metadata.get(SUMMARY_METADATA_KEY)
    summary_path = task_dir / _SUMMARY_DIR_NAME / _SUMMARY_FILE_NAME
    if not summary_path.is_file():
        if existing_summary is not None:
            metadata[SUMMARY_METADATA_KEY] = existing_summary
        return result.model_copy(update={"metadata": metadata})
    summary = _read_json(summary_path)
    snapshot = _read_json(task_dir / _SUMMARY_DIR_NAME / _SNAPSHOT_FILE_NAME)
    validate_task_summary(summary, snapshot)
    metadata[SUMMARY_METADATA_KEY] = compact_task_summary(summary)
    return result.model_copy(update={"metadata": metadata})
