"""KPI 判定器：以测量单元为对象生成 10.1.0 结果与任务摘要。"""

from __future__ import annotations

import os
import shutil
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from app.models.kpi import (
    KpiAlertItem,
    KpiMetricResult,
    KpiTaskSnapshot,
    KpiTaskSummary,
    KpiTaskSummaryUnit,
    KpiThreshold,
    KpiUnitResult,
    KpiUnitSnapshot,
    KpiUnreliableCause,
    KpiWorstSample,
    MetricStatus,
    TaskKpiStatus,
)
from app.services.kpi.formats import ResolvedFormatSpec, load_formats
from app.services.kpi.reader import UnitRow, read_unit_rows
from app.services.kpi.snapshot import load_snapshot
from app.services.kpi.window import select_window

logger = structlog.get_logger(__name__)

_RESULTS_DIR_NAME = "kpi/results"
_CACHE_DIR_NAME = "kpi/cache"
_SUMMARY_FILE_NAME = "kpi/summary.json"

_METRIC_STATUS_RANK = {
    MetricStatus.FAIL: 0,
    MetricStatus.WARN: 1,
    MetricStatus.UNRELIABLE: 2,
    MetricStatus.NO_DATA: 3,
    MetricStatus.NOT_JUDGED: 4,
    MetricStatus.PASS: 5,
}

_UNIT_STATUS_RANK = {
    TaskKpiStatus.FAIL: 0,
    TaskKpiStatus.WARN: 1,
    TaskKpiStatus.PASS: 2,
    TaskKpiStatus.NO_DATA: 3,
    TaskKpiStatus.SKIP: 4,
}


def _atomic_write_json(path: Path, payload: KpiUnitResult | KpiTaskSummary) -> None:
    """临时文件 + 原子替换，避免读取方看到半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(payload.model_dump_json(indent=2, by_alias=True), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _status(value: float, comparison: str, warn_value: float | None, fail_value: float | None) -> MetricStatus:
    """按冻结阈值判定单个采样点。"""
    if comparison == "below":
        if fail_value is not None and value < fail_value:
            return MetricStatus.FAIL
        if warn_value is not None and value < warn_value:
            return MetricStatus.WARN
        return MetricStatus.PASS
    if fail_value is not None and value > fail_value:
        return MetricStatus.FAIL
    if warn_value is not None and value > warn_value:
        return MetricStatus.WARN
    return MetricStatus.PASS


def _aggregate_status(statuses: list[MetricStatus]) -> MetricStatus:
    """指标与单元均按最差状态聚合。"""
    for status in (MetricStatus.FAIL, MetricStatus.WARN, MetricStatus.PASS):
        if status in statuses:
            return status
    for status in (MetricStatus.UNRELIABLE, MetricStatus.NO_DATA, MetricStatus.NOT_JUDGED):
        if status in statuses:
            return status
    return MetricStatus.NO_DATA


def _rule_status(statuses: list[MetricStatus]) -> TaskKpiStatus:
    """任务状态与单元状态使用同一最差聚合语义。"""
    mapped = [_unit_status_of(status) for status in statuses]
    return min(mapped, key=lambda status: _UNIT_STATUS_RANK[status]) if mapped else TaskKpiStatus.SKIP


def _unit_status_of(status: MetricStatus) -> TaskKpiStatus:
    if status is MetricStatus.FAIL:
        return TaskKpiStatus.FAIL
    if status is MetricStatus.WARN:
        return TaskKpiStatus.WARN
    if status is MetricStatus.PASS:
        return TaskKpiStatus.PASS
    if status in {MetricStatus.UNRELIABLE, MetricStatus.NO_DATA}:
        return TaskKpiStatus.NO_DATA
    return TaskKpiStatus.SKIP


def _worst_sample(
    samples: list[KpiWorstSample], comparison: str, status: MetricStatus, threshold: KpiThreshold
) -> KpiWorstSample | None:
    matched = [
        sample
        for sample in samples
        if _status(sample.value, comparison, threshold.warn_value, threshold.fail_value) is status
    ]
    if not matched:
        return None
    if comparison == "below":
        return min(matched, key=lambda item: item.value)
    return max(matched, key=lambda item: item.value)


def _unreliable_causes(rows: list[UnitRow]) -> list[KpiUnreliableCause]:
    counts = Counter(row.cause or "unspecified" for row in rows if row.unreliable)
    return [
        KpiUnreliableCause(cause=cause, rows=count)
        for cause, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def _evaluate_metric(rows: list[UnitRow], metric: Any) -> KpiMetricResult:
    """把窗口内全部行视为同一对象，聚合一个指标结果。"""
    samples = [row for row in rows if row.values.get(metric.metric_id) is not None or row.unreliable]
    reliable_rows = [row for row in samples if not row.unreliable and row.values.get(metric.metric_id) is not None]
    unreliable_rows = sum(row.unreliable for row in samples)
    missing_rows = len(rows) - len(samples)
    threshold = metric.threshold
    common = {
        "metric_id": metric.metric_id,
        "column_name": metric.column_name,
        "display_name": metric.display_name,
        "name_zh": metric.name_zh,
        "key": metric.key,
        "threshold": threshold,
        "tags": metric.tags,
        "unreliable_rows": unreliable_rows,
        "missing_rows": missing_rows,
    }

    if reliable_rows:
        latest_row = max(reliable_rows, key=lambda row: (row.start_at, row.start_time))
        common.update(latest_value=latest_row.values[metric.metric_id], latest_time=latest_row.start_time)

    if threshold is None:
        return KpiMetricResult(
            **common,
            status=MetricStatus.UNRELIABLE if not reliable_rows else MetricStatus.NOT_JUDGED,
            worst_value=common.get("latest_value"),
            worst_time=common.get("latest_time"),
        )

    if not reliable_rows:
        return KpiMetricResult(**common, status=MetricStatus.UNRELIABLE)

    statuses = [
        _status(row.values[metric.metric_id], threshold.comparison.value, threshold.warn_value, threshold.fail_value)
        for row in reliable_rows
    ]
    status = _aggregate_status(statuses)
    worst_value: float | None = None
    worst_time: str | None = None
    worst_sample: KpiWorstSample | None = None
    if status is MetricStatus.PASS or status is MetricStatus.WARN or status is MetricStatus.FAIL:
        candidates = [
            (row.values[metric.metric_id], row.start_time)
            for row in reliable_rows
            if row.values[metric.metric_id] is not None
        ]
        if candidates:
            worst_value, worst_time = min(candidates) if threshold.comparison.value == "below" else max(candidates)
            evidence = [
                KpiWorstSample(
                    path=row.path,
                    start_time=row.start_time,
                    value=row.values[metric.metric_id],
                    threshold=threshold,
                )
                for row in reliable_rows
                if row.values[metric.metric_id] is not None
            ]
            worst_sample = _worst_sample(evidence, threshold.comparison.value, status, threshold)

    period_status: dict[str, MetricStatus] = defaultdict(lambda: MetricStatus.PASS)
    rank = {MetricStatus.FAIL: 0, MetricStatus.WARN: 1, MetricStatus.PASS: 2}
    for row in reliable_rows:
        sample_status = _status(
            row.values[metric.metric_id], threshold.comparison.value, threshold.warn_value, threshold.fail_value
        )
        key = row.start_time
        if rank[sample_status] < rank[period_status[key]]:
            period_status[key] = sample_status
    values = list(period_status.values())
    return KpiMetricResult(
        **common,
        status=status,
        worst_value=worst_value,
        worst_time=worst_time,
        worst_sample=worst_sample,
        fail_periods=sum(value is MetricStatus.FAIL for value in values),
        warn_periods=sum(value is MetricStatus.WARN for value in values),
    )


def _evaluate_unit(
    snapshot: KpiTaskSnapshot, unit: KpiUnitSnapshot, data_dir: Path, formats: ResolvedFormatSpec
) -> KpiUnitResult:
    """按单元读取、选窗、逐指标判定；单文件失败不中断任务。"""
    all_rows, invalid_time_rows = read_unit_rows(data_dir, unit, formats=formats)
    rows = select_window(all_rows, unit.period_minutes)
    active_metrics = [metric for metric in unit.metrics if not metric.ignored]
    metric_results = [_evaluate_metric(rows, metric) for metric in active_metrics]
    metric_results.sort(key=lambda item: (_METRIC_STATUS_RANK[item.status], item.display_name.casefold()))
    unreliable_rows = sum(row.unreliable for row in rows)
    unreliable_period_times = {row.start_time for row in rows if row.unreliable}
    return KpiUnitResult(
        unit_code=unit.unit_code,
        revision=unit.revision,
        period_minutes=unit.period_minutes,
        status=(
            _aggregate_status([result.status for result in metric_results]) if metric_results else MetricStatus.NO_DATA
        ),
        window_start=rows[0].start_time if rows else None,
        window_end=rows[-1].start_time if rows else None,
        sample_rows=len(rows),
        period_count=len({row.start_time for row in rows}),
        unreliable_rows=unreliable_rows,
        unreliable_periods=len(unreliable_period_times),
        unreliable_causes=_unreliable_causes(rows),
        invalid_time_rows=invalid_time_rows,
        judged_metrics=sum(metric.threshold is not None for metric in active_metrics),
        display_only_metrics=sum(metric.threshold is None for metric in active_metrics),
        ignored_metrics=sum(metric.ignored for metric in unit.metrics),
        metrics=metric_results,
    )


@dataclass(frozen=True, slots=True)
class KpiEvaluation:
    """一次快照评估产物。"""

    results: tuple[KpiUnitResult, ...]
    summary: KpiTaskSummary


def evaluate_snapshot(snapshot: KpiTaskSnapshot, task_dir: Path) -> KpiEvaluation:
    """评估全部冻结单元；写结果前清空只读序列缓存。"""
    formats = load_formats(None).resolve(snapshot.network_element_type)
    results = tuple(_evaluate_unit(snapshot, unit, task_dir, formats) for unit in snapshot.units)
    cache_dir = task_dir / _CACHE_DIR_NAME
    if cache_dir.exists():
        shutil.rmtree(cache_dir)

    summary_units: list[KpiTaskSummaryUnit] = []
    alerts: list[KpiAlertItem] = []
    for unit, result in zip(snapshot.units, results, strict=True):
        summary_units.append(
            KpiTaskSummaryUnit(
                unit_code=result.unit_code,
                name=unit.name_zh or unit.name_en,
                status=result.status,
                period_minutes=result.period_minutes,
                window_start=result.window_start,
                window_end=result.window_end,
                sample_rows=result.sample_rows,
                period_count=result.period_count,
                unreliable_rows=result.unreliable_rows,
                unreliable_periods=result.unreliable_periods,
                judged_metrics=result.judged_metrics,
                display_only_metrics=result.display_only_metrics,
                ignored_metrics=result.ignored_metrics,
                fail_metrics=sum(metric.status is MetricStatus.FAIL for metric in result.metrics),
                warn_metrics=sum(metric.status is MetricStatus.WARN for metric in result.metrics),
                key_metrics=sum(metric.key for metric in result.metrics),
                new_metrics=unit.registered_new_metric_count,
            )
        )
        for metric in result.metrics:
            if metric.status not in {MetricStatus.FAIL, MetricStatus.WARN} or metric.threshold is None:
                continue
            alerts.append(
                KpiAlertItem(
                    unit_code=result.unit_code,
                    unit_name=unit.name_zh or unit.name_en,
                    metric_id=metric.metric_id,
                    column_name=metric.column_name,
                    display_name=metric.display_name,
                    status=metric.status,
                    worst_value=metric.worst_value,
                    worst_time=metric.worst_time,
                    threshold=metric.threshold,
                    key=metric.key,
                )
            )

    def alert_sort_key(item: KpiAlertItem) -> tuple[Any, ...]:
        deviation = 0.0
        if item.worst_value is not None:
            fail_value = item.threshold.fail_value
            warn_value = item.threshold.warn_value
            boundary = fail_value if fail_value is not None else warn_value
            if boundary:
                deviation = abs(item.worst_value - boundary) / abs(boundary)
        return (
            0 if item.status is MetricStatus.FAIL else 1,
            -deviation,
            item.unit_code,
            item.column_name,
        )

    alerts.sort(key=alert_sort_key)
    unit_statuses = [result.status for result in results]
    rule_status = _rule_status(unit_statuses) if unit_statuses else TaskKpiStatus.SKIP
    summary = KpiTaskSummary(
        task_id=snapshot.task_id,
        rule_version=snapshot.rule_version,
        network_element_type=snapshot.network_element_type,
        generated_at=snapshot.frozen_at,
        rule_status=rule_status,
        skip_reason=None if rule_status is not TaskKpiStatus.SKIP else "threshold_judgment_not_ready",
        counts=snapshot.counts,
        window_start=min((result.window_start for result in results if result.window_start), default=None),
        window_end=max((result.window_end for result in results if result.window_end), default=None),
        sample_rows=sum(result.sample_rows for result in results),
        period_count=sum(result.period_count for result in results),
        unreliable_rows=sum(result.unreliable_rows for result in results),
        unreliable_periods=sum(result.unreliable_periods for result in results),
        judged_metrics=sum(result.judged_metrics for result in results),
        display_only_metrics=sum(result.display_only_metrics for result in results),
        ignored_metrics=sum(result.ignored_metrics for result in results),
        fail_metrics=sum(unit.fail_metrics for unit in summary_units),
        warn_metrics=sum(unit.warn_metrics for unit in summary_units),
        alerts=alerts,
        units=summary_units,
    )
    for result in results:
        _atomic_write_json(task_dir / _RESULTS_DIR_NAME / f"{result.unit_code}.json", result)
    _atomic_write_json(task_dir / _SUMMARY_FILE_NAME, summary)
    return KpiEvaluation(results=results, summary=summary)


__all__ = ["KpiEvaluation", "evaluate_snapshot", "load_snapshot"]
