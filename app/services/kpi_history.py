"""KPI 跨任务历史趋势与单指标版本对比服务。"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import settings
from app.models.db import KpiMeasurementResource, session_factory
from app.models.schemas import (
    MeasurementBaselineSignificance,
    MeasurementHistoryBaselinePoint,
    MeasurementHistoryCoverage,
    MeasurementHistoryDateSeries,
    MeasurementHistoryMatch,
    MeasurementHistoryMatchStatus,
    MeasurementHistoryPoint,
    MeasurementHistoryTrend,
    MeasurementHistoryWindow,
    MeasurementVersionCandidate,
    MeasurementVersionCandidateList,
    MeasurementVersionCandidateTask,
    MeasurementVersionComparison,
    MeasurementVersionComparisonSummary,
    MeasurementVersionComparisonTask,
    MeasurementVersionDirection,
)
from app.services import task_db
from app.services.store import load_task_meta

KPI_RULE_CODE = "kpi.measurement_units"
HISTORY_WINDOW_DAYS = 7
MIN_BASELINE_SAMPLES = 3
_UTC8 = timezone(timedelta(hours=8))

IndexRecord = dict[str, Any]
DailyAggregateRow = dict[str, Any]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _load_task_db_first(task_id: str, output: Path) -> object | None:
    """任务元数据优先读 SQLite；仅旧现场未回填时回退 task.json。"""
    task = task_db.get_task_summary(task_id)
    if task is not None:
        return task
    return load_task_meta(output, task_id)


def _task_status_value(task: object) -> str:
    status = getattr(task, "status", None)
    return str(getattr(status, "value", status))


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _task_completed_value(task: object) -> datetime | None:
    return _ensure_utc(getattr(task, "completed_at", None))


def _task_device_value(task: object) -> str | None:
    """从任务详情或任务行视图读取设备 ID。"""
    device_id = getattr(task, "device_id", None)
    if device_id is None:
        system = getattr(task, "system", None)
        customer = getattr(system, "customer", None) if system is not None else None
        device_id = customer.get("device_id") if isinstance(customer, dict) else None
    return str(device_id).strip() if device_id else None


def _normalize_network_element_type(value: object) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().upper()
    return normalized or None


def _task_network_element_type(task: object, task_id: str) -> str | None:
    """集中解析任务网元类型，避免历史查询散落默认产品名。"""
    product = _normalize_network_element_type(getattr(task, "customer_product", None))
    if product is not None:
        return product

    rule_type = _normalize_network_element_type(getattr(task, "rule_network_element_type", None))
    if rule_type is not None:
        return rule_type

    system = getattr(task, "system", None)
    customer = getattr(system, "customer", None) if system is not None else None
    if isinstance(customer, dict):
        product = _normalize_network_element_type(customer.get("product"))
        if product is not None:
            return product

    identity = task_db.get_task_identity(task_id)
    if identity is None:
        return None
    return _normalize_network_element_type(identity.product or identity.rule_network_element_type)


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _ensure_utc(parsed)


def _parse_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _task_version(task: object) -> str | None:
    """读取任务系统版本；空值统一为版本未知。"""
    version = getattr(task, "version", None)
    if version is None:
        version = getattr(task, "customer_version", None)
    if version is None:
        version = getattr(getattr(task, "system", None), "version", None)
    if not isinstance(version, str) or not version.strip():
        return None
    return version.strip()


def _daily_projection(row: DailyAggregateRow) -> IndexRecord | None:
    """把单日聚合投影为趋势所需的单个代表点。"""
    measured_at = _parse_datetime(row.get("last_valid_at"))
    data_date = _parse_date(row.get("data_date"))
    value = row.get("value_latest")
    if measured_at is None or data_date is None or value is None:
        return None
    try:
        numeric_value = float(value)
    except (TypeError, ValueError):
        return None
    return {
        "task_id": str(row["task_id"]),
        "network_element_type": str(row.get("network_element_type") or ""),
        "source_rule_code": str(row.get("source_rule_code") or ""),
        "measurement_unit_id": str(row["measurement_unit_id"]),
        "metric_resource_id": str(row["metric_resource_id"]),
        "object_key": str(row.get("object_key") or "__all__"),
        "period_minutes": row.get("period_minutes"),
        "data_date": data_date,
        "measured_at": measured_at,
        "value": numeric_value,
        "value_sum": float(row["value_sum"]) if row.get("value_sum") is not None else None,
        "valid_count": int(row.get("valid_count") or 0),
        "source_file": str(row.get("primary_source_file") or ""),
        "line_number": None,
    }


def _project_daily_rows(rows: list[DailyAggregateRow]) -> list[IndexRecord]:
    projected = [record for row in rows if (record := _daily_projection(row)) is not None]
    return sorted(projected, key=lambda item: (item["measured_at"], item["task_id"]))


def _sum_valid_counts(records: list[IndexRecord]) -> int:
    return sum(max(int(record.get("valid_count") or 0), 0) for record in records)


def _weighted_mean(records: list[IndexRecord]) -> float | None:
    total = 0.0
    weight = 0
    for record in records:
        count = int(record.get("valid_count") or 0)
        value_sum = record.get("value_sum")
        if count <= 0 or value_sum is None:
            continue
        total += float(value_sum)
        weight += count
    return total / weight if weight else None


def _point_from_record(record: IndexRecord) -> MeasurementHistoryPoint:
    measured_at = record["measured_at"]
    data_date = record["data_date"]
    return MeasurementHistoryPoint(
        measured_at=measured_at,
        date=data_date.isoformat(),
        time_label=measured_at.strftime("%H:%M"),
        value=record["value"],
        task_id=record["task_id"],
        source_file=record["source_file"],
        line_number=record["line_number"],
    )


def _baseline_for_time(
    time_label: str,
    current_by_label: dict[str, IndexRecord],
    history_by_label: dict[str, list[IndexRecord]],
) -> MeasurementHistoryBaselinePoint:
    samples = history_by_label.get(time_label, [])
    current_record = current_by_label.get(time_label)
    current_value = float(current_record["value"]) if current_record is not None else None
    sample_values = [float(record["value"]) for record in samples]
    if len(sample_values) < MIN_BASELINE_SAMPLES:
        significance = MeasurementBaselineSignificance.INSUFFICIENT
        baseline_value = statistics.median(sample_values) if sample_values else None
    else:
        baseline_value = statistics.median(sample_values)
        deviation = current_value - baseline_value if current_value is not None else None
        abs_values = [abs(value - baseline_value) for value in sample_values]
        median_abs_dev = statistics.median(abs_values)
        threshold = max(
            3 * 1.4826 * median_abs_dev,
            0.1 * max(abs(baseline_value), median_abs_dev),
            1e-9,
        )
        if deviation is None or abs(deviation) <= threshold:
            significance = MeasurementBaselineSignificance.NORMAL
        else:
            significance = (
                MeasurementBaselineSignificance.HIGHER if deviation > 0 else MeasurementBaselineSignificance.LOWER
            )
    deviation = current_value - baseline_value if current_value is not None and baseline_value is not None else None
    deviation_ratio = (
        deviation / abs(baseline_value)
        if deviation is not None and baseline_value is not None and baseline_value != 0
        else None
    )
    return MeasurementHistoryBaselinePoint(
        time_label=time_label,
        baseline_value=baseline_value,
        current_value=current_value,
        deviation=deviation,
        deviation_ratio=deviation_ratio,
        sample_count=_sum_valid_counts(samples),
        date_count=len({record["data_date"] for record in samples}),
        significance=significance,
    )


def _task_has_daily_aggregates(task_id: str, *, network_element_type: str, rule_code: str) -> bool:
    return bool(
        task_db.list_kpi_daily_aggregate_task_ids_v6(
            {task_id},
            network_element_type=network_element_type,
            source_rule_code=rule_code,
        )
    )


def _dimension_records(
    task_id: str,
    *,
    network_element_type: str,
    source_rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
) -> list[IndexRecord] | None:
    """返回任务单维度的日代表点；``None`` 表示任务完全没有日聚合。"""
    if not _task_has_daily_aggregates(
        task_id,
        network_element_type=network_element_type,
        rule_code=source_rule_code,
    ):
        return None
    rows = task_db.list_kpi_daily_aggregates_v6(
        task_id,
        network_element_type=network_element_type,
        source_rule_code=source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
    )
    return _project_daily_rows(rows)


def _candidate_dimension_rows(
    task_ids: set[str],
    *,
    network_element_type: str,
    source_rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
    start_date: date | None,
    end_date: date | None,
) -> dict[str, list[IndexRecord]]:
    grouped = task_db.list_kpi_daily_aggregates_v6_for_tasks(
        task_ids,
        network_element_type=network_element_type,
        source_rule_code=source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
        start_date=start_date,
        end_date=end_date,
    )
    return {task_id: _project_daily_rows(rows) for task_id, rows in grouped.items()}


def get_history_trend(
    task_id: str,
    *,
    rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
    output: Path | None = None,
) -> MeasurementHistoryTrend:
    """组装单指标、单对象、单周期的 7 天历史趋势。"""
    output = output or settings.output
    current_task = _load_task_db_first(task_id, output)
    if current_task is None:
        raise FileNotFoundError(output / task_id / "task.json")

    device_id = _task_device_value(current_task)
    network_element_type = _task_network_element_type(current_task, task_id)
    completed_at = _task_completed_value(current_task)
    current_index_available = bool(
        network_element_type
        and _task_has_daily_aggregates(
            task_id,
            network_element_type=network_element_type,
            rule_code=rule_code,
        )
    )

    current_records: list[IndexRecord] = []
    current_dimension_rows = 0
    if current_index_available and network_element_type is not None:
        raw_current_rows = task_db.list_kpi_daily_aggregates_v6(
            task_id,
            network_element_type=network_element_type,
            source_rule_code=rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            object_key=object_key,
            period_minutes=period_minutes,
        )
        current_dimension_rows = len(raw_current_rows)
        current_records = _project_daily_rows(raw_current_rows)

    anchor = max((record["measured_at"] for record in current_records), default=None)
    window_end_date = (
        anchor.astimezone(_UTC8).date()
        if anchor is not None
        else (
            completed_at.astimezone(_UTC8).date() if completed_at is not None else _utc_now().astimezone(_UTC8).date()
        )
    )
    start_date = window_end_date - timedelta(days=HISTORY_WINDOW_DAYS - 1)
    window = MeasurementHistoryWindow(
        end_date=window_end_date.isoformat(),
        start_date=start_date.isoformat(),
        days=HISTORY_WINDOW_DAYS,
        anchor_measured_at=anchor or completed_at or _utc_now(),
    )

    match_status = MeasurementHistoryMatchStatus.MATCHED
    reason_code: str | None = None
    message = ""
    if not current_index_available:
        match_status = MeasurementHistoryMatchStatus.DEGRADED
        reason_code = "history_index_missing"
        message = "历史索引缺失，无法对比历史趋势"
    elif not device_id:
        match_status = MeasurementHistoryMatchStatus.DEGRADED
        reason_code = "device_id_missing"
        message = "当前任务未填写设备 ID，无法匹配历史任务"
    elif current_dimension_rows == 0:
        match_status = MeasurementHistoryMatchStatus.DEGRADED
        reason_code = "metric_dimension_missing"
        message = "当前任务没有指定指标、对象和周期的有效趋势点"
    elif not current_records:
        match_status = MeasurementHistoryMatchStatus.DEGRADED
        reason_code = "current_measurement_time_missing"
        message = "当前任务没有有效 KPI 测量时间"
    elif completed_at is None:
        match_status = MeasurementHistoryMatchStatus.DEGRADED
        reason_code = "current_measurement_time_missing"
        message = "当前任务缺少完成时间，无法确定历史候选范围"

    history_records: list[IndexRecord] = []
    candidate_reason_counts: dict[str, int] = defaultdict(int)
    outside_window_dates: list[date] = []
    completed_by_task: dict[str, datetime] = {}

    if (
        match_status == MeasurementHistoryMatchStatus.MATCHED
        and device_id
        and network_element_type
        and current_records
        and completed_at is not None
    ):
        candidate_views = task_db.list_task_records_for_device(device_id)
        eligible: list[task_db.TaskRecordView] = []
        for candidate in candidate_views:
            if candidate.task_id == task_id:
                completed_by_task[candidate.task_id] = completed_at
                continue
            candidate_completed_at = _ensure_utc(candidate.completed_at)
            if candidate.status != "completed" or candidate_completed_at is None:
                candidate_reason_counts["not_completed"] += 1
                continue
            if candidate_completed_at > completed_at:
                candidate_reason_counts["after_current"] += 1
                continue
            completed_by_task[candidate.task_id] = candidate_completed_at
            eligible.append(candidate)

        eligible_ids = {candidate.task_id for candidate in eligible}
        matched_by_task = _candidate_dimension_rows(
            eligible_ids,
            network_element_type=network_element_type,
            source_rule_code=rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            object_key=object_key,
            period_minutes=period_minutes,
            start_date=start_date,
            end_date=window_end_date,
        )
        tasks_with_aggregates = task_db.list_kpi_daily_aggregate_task_ids_v6(
            eligible_ids,
            network_element_type=network_element_type,
            source_rule_code=rule_code,
        )
        unmatched_ids = eligible_ids - {candidate_id for candidate_id, rows in matched_by_task.items() if rows}
        same_unit_metric_by_task = (
            task_db.list_kpi_daily_aggregates_v6_for_tasks(
                unmatched_ids,
                network_element_type=network_element_type,
                source_rule_code=rule_code,
                measurement_unit_id=measurement_unit_id,
                metric_resource_id=metric_resource_id,
            )
            if unmatched_ids
            else {}
        )

        for candidate in eligible:
            matched = matched_by_task.get(candidate.task_id, [])
            if matched:
                history_records.extend(matched)
                continue
            if candidate.task_id not in tasks_with_aggregates:
                candidate_reason_counts["index_missing"] += 1
                continue
            same_unit_metric = same_unit_metric_by_task.get(candidate.task_id, [])
            if not same_unit_metric:
                candidate_reason_counts["unit_or_metric_missing"] += 1
                continue
            same_dimension = [
                row
                for row in same_unit_metric
                if str(row.get("object_key") or "__all__") == (object_key or "__all__")
                and row.get("period_minutes") == period_minutes
            ]
            if not same_dimension:
                candidate_reason_counts["object_or_period_mismatch"] += 1
                continue
            projected_same_dimension = _project_daily_rows(same_dimension)
            if not projected_same_dimension:
                candidate_reason_counts["index_empty"] += 1
                continue
            candidate_reason_counts["time_outside_window"] += 1
            outside_window_dates.extend(record["data_date"] for record in projected_same_dimension)

    # 同日同时间标签跨任务只保留完成时间最新的任务；相同完成时间按 task_id 倒序。
    grouped_records: dict[tuple[date, str], list[IndexRecord]] = defaultdict(list)
    for record in history_records:
        grouped_records[(record["data_date"], record["measured_at"].strftime("%H:%M"))].append(record)
    deduped_history: list[IndexRecord] = []
    for key in sorted(grouped_records):
        winner = max(
            grouped_records[key],
            key=lambda item: (
                completed_by_task.get(item["task_id"], datetime.min.replace(tzinfo=UTC)),
                item["task_id"],
            ),
        )
        deduped_history.append(winner)

    source_tasks = sorted({record["task_id"] for record in deduped_history})
    history_task_count = len(source_tasks)
    history_by_date: dict[date, list[IndexRecord]] = defaultdict(list)
    for record in deduped_history:
        history_by_date[record["data_date"]].append(record)
    history_series = [
        MeasurementHistoryDateSeries(
            date=day.isoformat(),
            source_task_ids=sorted({record["task_id"] for record in records}),
            points=[_point_from_record(record) for record in sorted(records, key=lambda item: item["measured_at"])],
        )
        for day, records in sorted(history_by_date.items())
    ]

    current_points = [_point_from_record(record) for record in current_records]
    current_by_label: dict[str, IndexRecord] = {}
    for record in current_records:
        current_by_label[record["measured_at"].strftime("%H:%M")] = record
    history_by_label: dict[str, list[IndexRecord]] = defaultdict(list)
    for record in deduped_history:
        history_by_label[record["measured_at"].strftime("%H:%M")].append(record)
    baseline_points = [
        _baseline_for_time(label, current_by_label, history_by_label)
        for label in sorted(set(current_by_label) | set(history_by_label))
    ]

    if match_status == MeasurementHistoryMatchStatus.MATCHED and not history_task_count:
        match_status = MeasurementHistoryMatchStatus.NO_HISTORY
        if candidate_reason_counts:
            detail_by_cause = {
                "not_completed": "未完成或缺少完成时间",
                "after_current": "完成时间晚于当前任务",
                "index_missing": "历史索引缺失",
                "index_empty": "历史索引为空或无效",
                "unit_or_metric_missing": "没有该测量单元或指标",
                "object_or_period_mismatch": "对象或周期不一致",
            }
            details = [
                f"{label} {candidate_reason_counts[cause]} 个"
                for cause, label in detail_by_cause.items()
                if candidate_reason_counts.get(cause)
            ]
            time_count = candidate_reason_counts.get("time_outside_window", 0)
            if time_count:
                latest_outside_date = max(outside_window_dates).isoformat()
                details.append(
                    f"数据时间不在当前 {HISTORY_WINDOW_DAYS} 天窗口"
                    f"（{start_date.isoformat()} ~ {window_end_date.isoformat()}），"
                    f"最近为 {latest_outside_date}，共 {time_count} 个"
                )
            reason_codes = {
                "not_completed": "history_candidate_not_completed",
                "after_current": "history_candidate_after_current",
                "index_missing": "history_candidate_index_missing",
                "index_empty": "history_index_empty",
                "unit_or_metric_missing": "history_candidate_unit_or_metric_missing",
                "object_or_period_mismatch": "history_candidate_object_or_period_mismatch",
                "time_outside_window": "history_time_outside_window",
            }
            reason_code = (
                reason_codes[next(iter(candidate_reason_counts))]
                if len(candidate_reason_counts) == 1
                else "history_candidate_mismatch"
            )
            message = f"同设备有 {sum(candidate_reason_counts.values())} 个任务未进入对比：{'；'.join(details)}。"
        else:
            reason_code = None
            message = "未找到可对比的历史任务"

    coverage = MeasurementHistoryCoverage(
        history_task_count=history_task_count,
        history_date_count=len(history_by_date),
        history_point_count=len(deduped_history),
        current_point_count=len(current_points),
        latest_history_date=max(history_by_date).isoformat() if history_by_date else None,
    )
    return MeasurementHistoryTrend(
        task_id=task_id,
        rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        device_id=device_id,
        object_key=object_key,
        period_minutes=period_minutes,
        window=window,
        match=MeasurementHistoryMatch(status=match_status, reason_code=reason_code, message=message),
        coverage=coverage,
        current_points=current_points,
        history_series=history_series,
        baseline_points=baseline_points,
        source_tasks=source_tasks,
    )


def _version_task(task_id: str, task: object) -> MeasurementVersionComparisonTask:
    return MeasurementVersionComparisonTask(
        task_id=task_id,
        completed_at=_ensure_utc(getattr(task, "completed_at", None)),
        version=_task_version(task),
        version_known=_task_version(task) is not None,
    )


def _candidate_tasks_for_device(task_id: str, device_id: str) -> list[task_db.TaskRecordView]:
    """只读 SQLite 任务行读取同设备已完成候选。"""
    return [
        candidate
        for candidate in task_db.list_task_records_for_device(device_id)
        if candidate.task_id != task_id and candidate.status == "completed" and candidate.completed_at is not None
    ]


def get_version_candidates(
    task_id: str,
    *,
    rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
    output: Path | None = None,
) -> MeasurementVersionCandidateList:
    """按设备读取已完成历史任务的系统版本候选。"""
    output = output or settings.output
    if rule_code != KPI_RULE_CODE:
        raise ValueError(f"不支持的规则: {rule_code}")
    current_task = _load_task_db_first(task_id, output)
    if current_task is None:
        raise FileNotFoundError(output / task_id / "task.json")
    device_id = _task_device_value(current_task)
    grouped: dict[str | None, list[task_db.TaskRecordView]] = defaultdict(list)
    if device_id:
        for candidate in _candidate_tasks_for_device(task_id, device_id):
            grouped[_task_version(candidate)].append(candidate)

    items: list[MeasurementVersionCandidate] = []
    for version, candidates in grouped.items():
        ordered = sorted(
            candidates,
            key=lambda item: (_ensure_utc(item.completed_at) or datetime.min.replace(tzinfo=UTC), item.task_id),
            reverse=True,
        )
        candidate_models = [
            MeasurementVersionCandidateTask(
                task_id=candidate.task_id,
                completed_at=_ensure_utc(candidate.completed_at),
                version=version,
                version_known=version is not None,
            )
            for candidate in ordered
        ]
        items.append(
            MeasurementVersionCandidate(
                version=version,
                version_known=version is not None,
                latest_task_id=candidate_models[0].task_id,
                latest_completed_at=candidate_models[0].completed_at or _utc_now(),
                task_count=len(candidate_models),
                tasks=candidate_models,
            )
        )
    items.sort(key=lambda item: (item.version is None, item.version or ""))
    return MeasurementVersionCandidateList(
        task_id=task_id,
        rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        device_id=device_id,
        current_version=_task_version(current_task),
        items=items,
    )


def _metric_direction(metric_resource_id: str) -> str | None:
    """读取指标目录中的业务方向；目录缺失时按中性方向解释。"""
    with session_factory() as session:
        row = session.get(KpiMeasurementResource, metric_resource_id)
        return row.direction if row is not None else None


def _version_summary(
    current_records: list[IndexRecord],
    baseline_records: list[IndexRecord],
    *,
    current_version: str | None,
    baseline_version: str | None,
    metric_direction: str | None = None,
) -> MeasurementVersionComparisonSummary:
    """按有效点数加权计算版本均值与涨跌摘要。"""
    current_value = _weighted_mean(current_records)
    baseline_value = _weighted_mean(baseline_records)
    baseline_sample_count = _sum_valid_counts(baseline_records)
    sample_count = _sum_valid_counts(current_records) + baseline_sample_count
    absolute_change = (
        current_value - baseline_value if current_value is not None and baseline_value is not None else None
    )
    change_ratio = (
        absolute_change / abs(baseline_value)
        if absolute_change is not None and baseline_value is not None and baseline_value != 0
        else None
    )
    direction = MeasurementVersionDirection.UNKNOWN
    if absolute_change is None or current_value is None or baseline_value is None:
        message = "缺少当前或基线有效数据，无法计算版本对比摘要。"
    elif baseline_sample_count < MIN_BASELINE_SAMPLES:
        message = f"基线样本不足 {MIN_BASELINE_SAMPLES} 个，暂不输出版本涨跌结论。"
    elif abs(absolute_change) <= 1e-9:
        direction = MeasurementVersionDirection.FLAT
        message = f"当前版本均值与基线版本均值基本持平，均为 {baseline_value:.4g}。"
    elif absolute_change > 0:
        direction = MeasurementVersionDirection.UP
        message = f"当前版本均值较基线版本均值上涨 {absolute_change:.4g}（{change_ratio * 100:.2f}%）。"
        if metric_direction == "lower_better":
            message += "指标越低越好，属于恶化。"
    else:
        direction = MeasurementVersionDirection.DOWN
        message = f"当前版本均值较基线版本均值下降 {abs(absolute_change):.4g}（{abs(change_ratio) * 100:.2f}%）。"
        if metric_direction == "lower_better":
            message += "指标越低越好，属于改善。"

    unknown_parts = []
    if current_version is None:
        unknown_parts.append("当前任务")
    if baseline_version is None:
        unknown_parts.append("基线任务")
    if unknown_parts:
        message += f"{'、'.join(unknown_parts)}版本未知。"
    return MeasurementVersionComparisonSummary(
        current_value=current_value,
        baseline_value=baseline_value,
        absolute_change=absolute_change,
        change_ratio=change_ratio,
        direction=direction,
        sample_count=sample_count,
        message=message,
    )


def get_version_compare(
    task_id: str,
    *,
    rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
    baseline_task_id: str,
    output: Path | None = None,
) -> MeasurementVersionComparison:
    """组装同设备、不同系统版本的单指标任务对比。"""
    output = output or settings.output
    if rule_code != KPI_RULE_CODE:
        raise ValueError(f"不支持的规则: {rule_code}")
    current_task = _load_task_db_first(task_id, output)
    if current_task is None:
        raise FileNotFoundError(output / task_id / "task.json")

    device_id = _task_device_value(current_task)
    network_element_type = _task_network_element_type(current_task, task_id)
    current_version = _task_version(current_task)
    current_task_model = _version_task(task_id, current_task)
    current_records: list[IndexRecord] = []
    baseline_records: list[IndexRecord] = []
    baseline_task: object | None = None
    baseline_task_id_safe = baseline_task_id
    reason_code: str | None = None
    message = ""

    def finish(
        status: MeasurementHistoryMatchStatus,
        summary: MeasurementVersionComparisonSummary | None = None,
    ) -> MeasurementVersionComparison:
        nonlocal message
        if status == MeasurementHistoryMatchStatus.DEGRADED:
            label = {
                "device_id_missing": "当前任务设备 ID 缺失，无法进行同设备版本对比",
                "current_index_missing": "当前任务历史索引缺失",
                "current_metric_dimension_missing": "当前任务没有指定指标、对象和周期的有效趋势点",
                "baseline_task_not_found": "基线任务不存在或元数据无效",
                "baseline_device_mismatch": "基线任务设备 ID 与当前任务不一致",
                "baseline_task_not_completed": "基线任务未完成或缺少完成时间",
                "baseline_same_version": "版本相同，不能作为版本对比基线",
                "baseline_index_missing": "基线任务索引缺失",
                "baseline_index_empty": "基线任务历史索引为空或无效",
                "baseline_object_or_period_mismatch": "基线任务没有该测量单元、指标、对象或周期的有效数据",
            }.get(reason_code or "", "版本对比不可用")
            message = message or label
        elif status == MeasurementHistoryMatchStatus.NO_HISTORY and not message:
            message = "基线任务没有可对比的数据点"
        return MeasurementVersionComparison(
            task_id=task_id,
            baseline_task_id=baseline_task_id_safe,
            rule_code=rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            device_id=device_id,
            object_key=object_key,
            period_minutes=period_minutes,
            current_version=current_version,
            baseline_version=_task_version(baseline_task) if baseline_task is not None else None,
            current_task=current_task_model,
            baseline_task=_version_task(baseline_task_id_safe, baseline_task) if baseline_task is not None else None,
            current_points=[_point_from_record(record) for record in current_records],
            baseline_points=[_point_from_record(record) for record in baseline_records],
            summary=summary
            or MeasurementVersionComparisonSummary(
                direction=MeasurementVersionDirection.UNKNOWN,
                sample_count=0,
                message="版本对比不可用。",
            ),
            match=MeasurementHistoryMatch(status=status, reason_code=reason_code, message=message),
        )

    if not device_id:
        reason_code = "device_id_missing"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)
    if not network_element_type:
        reason_code = "current_index_missing"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)

    baseline_task = _load_task_db_first(baseline_task_id_safe, output)
    if baseline_task is None:
        reason_code = "baseline_task_not_found"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)
    if _task_device_value(baseline_task) != device_id:
        reason_code = "baseline_device_mismatch"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)
    if _task_status_value(baseline_task) != "completed" or _task_completed_value(baseline_task) is None:
        reason_code = "baseline_task_not_completed"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)

    baseline_version = _task_version(baseline_task)
    if current_version is not None and baseline_version is not None and current_version == baseline_version:
        reason_code = "baseline_same_version"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)

    current_state = _dimension_records(
        task_id,
        network_element_type=network_element_type,
        source_rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
    )
    if current_state is None:
        reason_code = "current_index_missing"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)
    current_records = current_state
    if not current_records:
        reason_code = "current_metric_dimension_missing"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)

    baseline_state = _dimension_records(
        baseline_task_id_safe,
        network_element_type=network_element_type,
        source_rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
    )
    if baseline_state is None:
        reason_code = "baseline_index_missing"
        return finish(MeasurementHistoryMatchStatus.DEGRADED)
    baseline_records = baseline_state
    if not baseline_records:
        reason_code = "baseline_object_or_period_mismatch"
        message = "基线任务没有该测量单元、指标、对象或周期的有效数据"
        return finish(MeasurementHistoryMatchStatus.NO_HISTORY)

    summary = _version_summary(
        current_records,
        baseline_records,
        current_version=current_version,
        baseline_version=baseline_version,
        metric_direction=_metric_direction(metric_resource_id),
    )
    if current_version is None or baseline_version is None:
        message = "当前或基线任务版本未知，以下为同设备任务级对比。"
        return finish(MeasurementHistoryMatchStatus.MATCHED, summary)
    return finish(MeasurementHistoryMatchStatus.MATCHED, summary)


def validate_history_model(payload: MeasurementHistoryTrend) -> MeasurementHistoryTrend:
    """保留显式模型校验入口，避免服务测试绕过响应模型。"""
    try:
        return MeasurementHistoryTrend.model_validate(payload.model_dump(mode="json"))
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc
