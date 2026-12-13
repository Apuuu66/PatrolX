"""KPI 判定器：消费 prepare 冻结快照，生成可追溯的单元与任务结果。"""

from __future__ import annotations

import csv
import math
import os
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import structlog

from app.models.kpi import (
    KpiMetricResult,
    KpiObjectResult,
    KpiTaskSnapshot,
    KpiTaskSummary,
    KpiTaskSummaryUnit,
    KpiUnitResult,
    KpiWorstSample,
    MetricStatus,
    TaskKpiStatus,
)
from app.services.kpi.formats import ResolvedFormatSpec, load_formats
from app.services.kpi.snapshot import load_snapshot

logger = structlog.get_logger(__name__)

_RESULTS_DIR_NAME = "kpi/results"
_SUMMARY_FILE_NAME = "kpi/summary.json"

_METRIC_STATUS_RANK = {
    MetricStatus.FAIL: 0,
    MetricStatus.WARN: 1,
    MetricStatus.PASS: 2,
    MetricStatus.UNRELIABLE: 3,
    MetricStatus.NO_DATA: 4,
    MetricStatus.NOT_JUDGED: 5,
}

_UNIT_STATUS_RANK = {
    TaskKpiStatus.FAIL: 0,
    TaskKpiStatus.WARN: 1,
    TaskKpiStatus.PASS: 2,
    TaskKpiStatus.NO_DATA: 3,
    TaskKpiStatus.SKIP: 4,
}


@dataclass(slots=True)
class _Sample:
    """一条采样；不可靠样本保留用于状态，但不参与阈值判定。"""

    value: float | None
    start_time: str
    unreliable: bool = False


@dataclass(slots=True)
class _ObjectData:
    dimensions: list[str] = field(default_factory=list)
    rows: int = 0
    unreliable_rows: int = 0
    samples: dict[str, list[_Sample]] = field(default_factory=dict)


def _atomic_write_json(path: Path, payload: KpiUnitResult | KpiTaskSummary) -> None:
    """临时文件 + 原子替换，避免读取方看到半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(payload.model_dump_json(indent=2, by_alias=True), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _decode(data_dir: Path, path: str) -> str:
    """统一解码 UTF-8 / GB18030。"""
    raw = (data_dir / path).read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError as gb_exc:
            raise ValueError(f"无法解码：{exc}; {gb_exc}") from gb_exc


def _column_index(header: list[str], predicate: Any) -> int | None:
    for index, name in enumerate(header):
        if predicate(name):
            return index
    return None


def _metric_index(header: list[str], column_name: str) -> int | None:
    exact = header.index(column_name) if column_name in header else None
    if exact is not None:
        return exact
    lowered = column_name.strip().casefold()
    for index, name in enumerate(header):
        if name.strip().casefold() == lowered:
            return index
    return None


def _numeric(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        number = float(Decimal(value.strip()))
    except (Decimal.InvalidOperation, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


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
    """fail > warn > pass；没有判定时区分 unreliable / no_data / not_judged。"""
    for status in (MetricStatus.FAIL, MetricStatus.WARN, MetricStatus.PASS):
        if status in statuses:
            return status
    for status in (MetricStatus.UNRELIABLE, MetricStatus.NO_DATA, MetricStatus.NOT_JUDGED):
        if status in statuses:
            return status
    return MetricStatus.NO_DATA


def _rule_status(statuses: list[MetricStatus]) -> TaskKpiStatus:
    """任务状态与单元状态使用同一最差聚合语义。"""
    unit_statuses = [_unit_status_of(status) for status in statuses]
    if not unit_statuses:
        return TaskKpiStatus.SKIP
    return min(unit_statuses, key=lambda status: _UNIT_STATUS_RANK[status])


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


def _is_worse_sample(status: MetricStatus, value: float, threshold: Any, samples: list[KpiWorstSample]) -> bool:
    """选出与最终状态一致的极值；同类状态下 above 取最大，below 取最小。"""
    expected = [
        _status(sample.value, threshold.comparison.value, threshold.warn_value, threshold.fail_value)
        for sample in samples
    ]
    return status in expected


def _worst_sample(
    samples: list[KpiWorstSample], comparison: str, status: MetricStatus, threshold: Any
) -> KpiWorstSample | None:
    matched = [
        sample
        for sample in samples
        if _status(sample.value, threshold.comparison.value, threshold.warn_value, threshold.fail_value) is status
    ]
    if not matched:
        return None
    if comparison == "below":
        return min(matched, key=lambda item: item.value)
    return max(matched, key=lambda item: item.value)


def _parse_file(
    path: str,
    data_dir: Path,
    formats: ResolvedFormatSpec,
    metrics: list[Any],
) -> tuple[dict[str, _ObjectData], bool]:
    """解析一个文件并按对象、指标收集样本；失败返回空数据。"""
    rows = list(csv.reader(_decode(data_dir, path).splitlines()))
    header_index = next(
        (index for index, row in enumerate(rows) if any(formats.matches_period_column(cell) for cell in row)), None
    )
    if header_index is None:
        raise ValueError("找不到周期表头")
    header = rows[header_index]
    period_index = _column_index(header, formats.matches_period_column)
    reliability_index = _column_index(header, formats.is_quality_column)
    start_time_index = _column_index(header, formats.is_time_column)
    if period_index is None:
        raise ValueError("周期列索引缺失")

    dimensions: list[int] = []
    for index in range(period_index):
        if not formats.is_time_column(header[index]) and not formats.is_quality_column(header[index]):
            dimensions.append(index)

    objects: dict[str, _ObjectData] = {}
    metric_indexes = [(metric, _metric_index(header, metric.column_name)) for metric in metrics]
    for raw_row in rows[header_index + 1 :]:
        if not raw_row:
            continue
        values = [raw_row[index].strip() for index in dimensions if index < len(raw_row)]
        nonempty = [value for value in values if value]
        object_key = "|".join(nonempty) if nonempty else "__all__"
        data = objects.setdefault(object_key, _ObjectData(dimensions=nonempty))
        data.rows += 1
        if reliability_index is not None and reliability_index < len(raw_row):
            if raw_row[reliability_index].strip().casefold() in {"unreliable", "不可靠"}:
                data.unreliable_rows += 1
        start_time = (
            raw_row[start_time_index].strip()
            if start_time_index is not None and start_time_index < len(raw_row)
            else ""
        )
        for metric, metric_index in metric_indexes:
            if metric_index is None or metric.ignored:
                continue
            sample_value = _numeric(raw_row[metric_index] if metric_index < len(raw_row) else None)
            unreliable = (
                reliability_index is not None
                and reliability_index < len(raw_row)
                and raw_row[reliability_index].strip().casefold() in {"unreliable", "不可靠"}
            )
            if sample_value is not None or unreliable:
                data.samples.setdefault(metric.metric_id, []).append(
                    _Sample(value=sample_value, start_time=start_time, unreliable=unreliable)
                )
    return objects, True


def _evaluate_metric(data: _ObjectData, metric: Any, path: str) -> KpiMetricResult:
    """把一个对象的一个指标聚合为最差状态与证据。"""
    samples = data.samples.get(metric.metric_id, [])
    if not samples:
        return KpiMetricResult(
            metric_id=metric.metric_id,
            column_name=metric.column_name,
            status=MetricStatus.NO_DATA,
            missing_rows=data.rows,
        )
    unreliable_rows = sum(sample.unreliable for sample in samples)
    reliable_samples = [sample for sample in samples if not sample.unreliable]

    threshold = metric.threshold
    if threshold is None:
        return KpiMetricResult(
            metric_id=metric.metric_id,
            column_name=metric.column_name,
            status=MetricStatus.UNRELIABLE if not reliable_samples else MetricStatus.NOT_JUDGED,
            worst_value=reliable_samples[0].value if reliable_samples else None,
            unreliable_rows=unreliable_rows,
            missing_rows=data.rows - len(samples),
        )

    if not reliable_samples:
        return KpiMetricResult(
            metric_id=metric.metric_id,
            column_name=metric.column_name,
            status=MetricStatus.UNRELIABLE,
            unreliable_rows=unreliable_rows,
            missing_rows=data.rows - len(samples),
        )
    statuses = [
        _status(sample.value, threshold.comparison.value, threshold.warn_value, threshold.fail_value)
        for sample in reliable_samples
    ]
    status = _aggregate_status(statuses)
    if status in {MetricStatus.UNRELIABLE, MetricStatus.NO_DATA}:
        worst_value = None
        worst_sample = None
    else:
        worst_value = (
            min(sample.value for sample in reliable_samples)
            if threshold.comparison.value == "below"
            else max(sample.value for sample in reliable_samples)
        )
        evidence = [
            KpiWorstSample(path=path, start_time=sample.start_time, value=sample.value, threshold=threshold)
            for sample in reliable_samples
        ]
        worst_sample = _worst_sample(evidence, threshold.comparison.value, status, threshold)
    return KpiMetricResult(
        metric_id=metric.metric_id,
        column_name=metric.column_name,
        status=status,
        worst_value=worst_value,
        worst_sample=worst_sample,
        unreliable_rows=unreliable_rows,
        missing_rows=data.rows - len(samples),
    )


def _evaluate_unit(snapshot: KpiTaskSnapshot, unit: Any, data_dir: Path, formats: ResolvedFormatSpec) -> KpiUnitResult:
    """按单元读取全部选中文件并聚合；单文件失败不中断任务。"""
    active_metrics = [metric for metric in unit.metrics if not metric.ignored]
    object_data: dict[str, _ObjectData] = {}
    parsed_files = 0
    for path in unit.files:
        try:
            file_objects, _ok = _parse_file(path, data_dir, formats, active_metrics)
        except Exception as exc:
            logger.warning(
                "kpi_result_file_parse_failed",
                task_id=snapshot.task_id,
                unit_code=unit.unit_code,
                path=path,
                error=str(exc),
            )
            continue
        parsed_files += 1
        for key, data in file_objects.items():
            current = object_data.setdefault(key, _ObjectData(dimensions=data.dimensions))
            if not current.dimensions:
                current.dimensions = data.dimensions
            current.rows += data.rows
            current.unreliable_rows += data.unreliable_rows
            for metric_id, samples in data.samples.items():
                current.samples.setdefault(metric_id, []).extend(samples)

    objects: list[KpiObjectResult] = []
    object_statuses: list[MetricStatus] = []
    for key in sorted(object_data):
        data = object_data[key]
        metric_results = [_evaluate_metric(data, metric, next(iter(unit.files), "")) for metric in active_metrics]
        status = _aggregate_status([result.status for result in metric_results])
        object_statuses.append(status)
        objects.append(
            KpiObjectResult(
                object_key=key,
                dimensions=data.dimensions,
                status=status,
                metrics=metric_results,
            )
        )

    if not object_statuses:
        object_statuses = [MetricStatus.NO_DATA]
    return KpiUnitResult(
        unit_code=unit.unit_code,
        revision=unit.revision,
        period_minutes=unit.period_minutes,
        status=_aggregate_status(object_statuses),
        objects=objects,
        display_only_metrics=sum(metric.threshold is None for metric in active_metrics),
        unreliable_rows=sum(data.unreliable_rows for data in object_data.values()),
    )


@dataclass(frozen=True, slots=True)
class KpiEvaluation:
    """一次快照评估产物。"""

    results: tuple[KpiUnitResult, ...]
    summary: KpiTaskSummary


def evaluate_snapshot(snapshot: KpiTaskSnapshot, task_dir: Path) -> KpiEvaluation:
    """评估全部冻结单元；先写单元结果，最后原子写 summary。"""
    formats = load_formats(None).resolve(snapshot.network_element_type)
    results = tuple(_evaluate_unit(snapshot, unit, task_dir, formats) for unit in snapshot.units)
    summary_units = []
    for unit, result in zip(snapshot.units, results, strict=True):
        summary_units.append(
            KpiTaskSummaryUnit(
                unit_code=result.unit_code,
                name=unit.name_zh or unit.name_en,
                status=result.status,
                period_minutes=result.period_minutes,
                judged_metrics=sum(metric.threshold is not None for metric in unit.metrics if not metric.ignored),
                display_only_metrics=result.display_only_metrics,
                fail_objects=sum(obj.status is MetricStatus.FAIL for obj in result.objects),
                warn_objects=sum(obj.status is MetricStatus.WARN for obj in result.objects),
                new_metrics=unit.registered_new_metric_count,
            )
        )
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
        units=summary_units,
    )
    for result in results:
        _atomic_write_json(task_dir / _RESULTS_DIR_NAME / f"{result.unit_code}.json", result)
    _atomic_write_json(task_dir / _SUMMARY_FILE_NAME, summary)
    return KpiEvaluation(results=results, summary=summary)


__all__ = ["KpiEvaluation", "evaluate_snapshot", "load_snapshot"]
