"""KPI 采样时间线与趋势序列构建。"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import timedelta
from typing import Any

from app.models.kpi import (
    KpiTimelineBucket,
    KpiTimelineMetric,
    KpiTimelineResponse,
    KpiTrendDaily,
    KpiTrendHourly,
    KpiTrendPoint,
    KpiTrendResponse,
    KpiUnreliableCause,
    MetricStatus,
    TrendAggregation,
    TrendGranularity,
)
from app.services.kpi.aggregation import aggregate, default_aggregation
from app.services.kpi.reader import UnitRow

TIMELINE_HOURLY_LIMIT = 720


def _metric_status(
    metric: Any, rows: list[UnitRow], warn_value: float | None, fail_value: float | None
) -> MetricStatus:
    """返回一组行中最差判定状态；无值 / 不可靠分别收敛。"""
    threshold = metric.threshold
    if threshold is None:
        if rows and all(row.unreliable for row in rows):
            return MetricStatus.UNRELIABLE
        return MetricStatus.NOT_JUDGED
    values = [
        row.values[metric.metric_id]
        for row in rows
        if not row.unreliable and row.values.get(metric.metric_id) is not None
    ]
    if not values:
        return MetricStatus.UNRELIABLE
    comparison = threshold.comparison.value
    statuses = []
    for value in values:
        if comparison == "below":
            statuses.append(
                MetricStatus.FAIL
                if fail_value is not None and value < fail_value
                else MetricStatus.WARN
                if warn_value is not None and value < warn_value
                else MetricStatus.PASS
            )
        else:
            statuses.append(
                MetricStatus.FAIL
                if fail_value is not None and value > fail_value
                else MetricStatus.WARN
                if warn_value is not None and value > warn_value
                else MetricStatus.PASS
            )
    if MetricStatus.FAIL in statuses:
        return MetricStatus.FAIL
    if MetricStatus.WARN in statuses:
        return MetricStatus.WARN
    return MetricStatus.PASS


def _cause_counts(rows: list[UnitRow]) -> list[KpiUnreliableCause]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if row.unreliable:
            counts[row.cause or "unspecified"] += 1
    return [
        KpiUnreliableCause(cause=cause, rows=count)
        for cause, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def build_timeline(
    unit_rows: list[UnitRow],
    window: list[UnitRow],
    metrics: list[Any],
    *,
    unit_code: str,
) -> KpiTimelineResponse:
    """从判定窗口构建采样时间线；超过 720 个周期按小时聚合。"""
    rows = sorted(window, key=lambda row: (row.start_at, row.start_time))
    period_count = len({row.start_time for row in rows})
    hourly = period_count > TIMELINE_HOURLY_LIMIT
    buckets: list[KpiTimelineBucket] = []
    if rows:
        if hourly:
            grouped: dict[str, list[UnitRow]] = defaultdict(list)
            for row in rows:
                if row.start_at is None:
                    continue
                key = row.start_at.replace(minute=0, second=0, microsecond=0)
                grouped[key.isoformat(timespec="seconds")].append(row)
            for key in sorted(grouped):
                grouped_rows = grouped[key]
                start = key
                end = (row.start_at for row in grouped_rows if row.start_at is not None)
                max_end = max(end) + timedelta(minutes=60)
                buckets.append(
                    KpiTimelineBucket(
                        start_time=start,
                        end_time=max_end.isoformat(timespec="seconds"),
                        rows=len(grouped_rows),
                        periods=len({row.start_time for row in grouped_rows}),
                        unreliable_rows=sum(row.unreliable for row in grouped_rows),
                        status="unreliable" if any(row.unreliable for row in grouped_rows) else "pass",
                    )
                )
        else:
            grouped = defaultdict(list)
            for row in rows:
                grouped[row.start_time].append(row)
            for key in sorted(grouped, key=lambda value: next(row.start_at for row in grouped[value])):
                grouped_rows = grouped[key]
                end = grouped_rows[0].end_time or (
                    grouped_rows[0].start_at + timedelta(minutes=grouped_rows[0].period_minutes)
                ).isoformat(timespec="seconds")
                buckets.append(
                    KpiTimelineBucket(
                        start_time=key,
                        end_time=end,
                        rows=len(grouped_rows),
                        periods=len({row.start_time for row in grouped_rows}),
                        unreliable_rows=sum(row.unreliable for row in grouped_rows),
                        status="unreliable" if any(row.unreliable for row in grouped_rows) else "pass",
                    )
                )

    unreliable_metrics: list[KpiTimelineMetric] = []
    for metric in metrics:
        if metric.threshold is None:
            continue
        metric_rows = [row for row in rows if row.values.get(metric.metric_id) is not None or row.unreliable]
        metric_unreliable = [row for row in metric_rows if row.unreliable]
        if not metric_unreliable:
            continue
        unreliable_metrics.append(
            KpiTimelineMetric(
                metric_id=metric.metric_id,
                column_name=metric.column_name,
                display_name=metric.display_name,
                unreliable_rows=len(metric_unreliable),
                status=_metric_status(
                    metric,
                    metric_rows,
                    metric.threshold.warn_value,
                    metric.threshold.fail_value,
                ),
                causes=_cause_counts(metric_unreliable),
            )
        )
    unreliable_metrics.sort(key=lambda item: (-item.unreliable_rows, item.display_name.casefold()))
    return KpiTimelineResponse(
        unit_code=unit_code,
        period_minutes=rows[0].period_minutes if rows else 15,
        window_start=rows[0].start_time if rows else None,
        window_end=rows[-1].start_time if rows else None,
        sample_rows=len(rows),
        period_count=period_count,
        unreliable_rows=sum(row.unreliable for row in rows),
        unreliable_periods=len({row.start_time for row in rows if row.unreliable}),
        unreliable_causes=_cause_counts(rows),
        unreliable_metrics=unreliable_metrics,
        hourly=hourly,
        buckets=buckets,
    )


def build_trend(
    unit_rows: list[UnitRow],
    window: list[UnitRow],
    metric: Any,
    aggregation: TrendAggregation | None = None,
    granularity: TrendGranularity = TrendGranularity.HOUR,
    *,
    unit_code: str,
    active_metrics: list[Any],
) -> KpiTrendResponse:
    """构建指标趋势、统计值、日健康度与按天汇总。"""
    rows = sorted(window, key=lambda row: (row.start_at, row.start_time))
    threshold = metric.threshold
    selected = aggregation or default_aggregation(threshold, metric.column_name)
    reliable_rows = [row for row in rows if not row.unreliable and row.values.get(metric.metric_id) is not None]

    if granularity is TrendGranularity.PERIOD:
        grouped: dict[str, list[UnitRow]] = defaultdict(list)
        for row in reliable_rows:
            grouped[row.start_time].append(row)
        ordered_keys = sorted(grouped, key=lambda key: next(row.start_at for row in grouped[key]))
    else:
        grouped = defaultdict(list)
        for row in reliable_rows:
            if row.start_at is None:
                continue
            key = row.start_at.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
            grouped[key].append(row)
        ordered_keys = sorted(grouped)

    def sample_status(row: UnitRow) -> MetricStatus:
        if threshold is None:
            return MetricStatus.NOT_JUDGED
        return _metric_status(metric, [row], threshold.warn_value, threshold.fail_value)

    points: list[KpiTrendPoint] = []
    point_values: list[float] = []
    fail_periods = 0
    warn_periods = 0
    for key in ordered_keys:
        bucket_rows = grouped[key]
        values = [row.values[metric.metric_id] for row in bucket_rows if row.values.get(metric.metric_id) is not None]
        value = aggregate(values, selected)
        if value is not None:
            point_values.append(value)
        if granularity is TrendGranularity.PERIOD:
            statuses = [sample_status(row) for row in bucket_rows]
            period_statuses = statuses
        else:
            per_period: dict[str, MetricStatus] = defaultdict(lambda: MetricStatus.PASS)
            rank = {
                MetricStatus.FAIL: 0,
                MetricStatus.WARN: 1,
                MetricStatus.PASS: 2,
                MetricStatus.NOT_JUDGED: 3,
            }
            for row in bucket_rows:
                current_status = sample_status(row)
                if rank[current_status] < rank[per_period[row.start_time]]:
                    per_period[row.start_time] = current_status
            period_statuses = list(per_period.values())
        bucket_fail = sum(status is MetricStatus.FAIL for status in period_statuses)
        bucket_warn = sum(status is MetricStatus.WARN for status in period_statuses)
        bucket_pass = sum(status is MetricStatus.PASS for status in period_statuses)
        fail_periods += bucket_fail
        warn_periods += bucket_warn
        points.append(
            KpiTrendPoint(
                start_time=key,
                rows=len(bucket_rows),
                value=value,
                fail_periods=bucket_fail,
                warn_periods=bucket_warn,
                pass_periods=bucket_pass,
            )
        )

    peak = max(points, key=lambda item: item.value if item.value is not None else -math.inf) if point_values else None
    lowest = min(points, key=lambda item: item.value if item.value is not None else math.inf) if point_values else None
    mean = statistics.fmean(point_values) if point_values else None

    hourly: list[KpiTrendHourly] = []
    if rows and rows[0].period_minutes >= 60:
        period_buckets: dict[str, list[UnitRow]] = defaultdict(list)
        for row in rows:
            period_buckets[row.start_time].append(row)
        for key in sorted(period_buckets, key=lambda value: next(row.start_at for row in period_buckets[value])):
            bucket_rows = period_buckets[key]
            statuses = [
                sample_status(row)
                for row in bucket_rows
                if not row.unreliable and row.values.get(metric.metric_id) is not None
            ]
            if statuses:
                status = _aggregate(statuses)
            elif any(row.unreliable for row in bucket_rows):
                status = MetricStatus.UNRELIABLE
            else:
                status = MetricStatus.NO_DATA
            hourly.append(
                KpiTrendHourly(
                    start_time=key,
                    status=status,
                    fail_periods=sum(status is MetricStatus.FAIL for status in statuses),
                    warn_periods=sum(status is MetricStatus.WARN for status in statuses),
                    pass_periods=sum(status is MetricStatus.PASS for status in statuses),
                    unreliable_periods=sum(row.unreliable for row in bucket_rows),
                )
            )
    elif rows and rows[0].start_at is not None and rows[-1].start_at is not None:
        cursor = rows[0].start_at.replace(minute=0, second=0, microsecond=0)
        end = rows[-1].start_at
        while cursor <= end:
            key = cursor.isoformat(timespec="seconds")
            bucket_rows = grouped.get(key, [])
            statuses = [sample_status(row) for row in bucket_rows]
            if statuses:
                status = _aggregate(statuses)
            elif any(
                row.unreliable
                for row in rows
                if row.start_at and row.start_at.replace(minute=0, second=0, microsecond=0) == cursor
            ):
                status = MetricStatus.UNRELIABLE
            else:
                status = MetricStatus.NO_DATA
            hourly.append(
                KpiTrendHourly(
                    start_time=key,
                    status=status,
                    fail_periods=sum(status_value is MetricStatus.FAIL for status_value in statuses),
                    warn_periods=sum(status_value is MetricStatus.WARN for status_value in statuses),
                    pass_periods=sum(status_value is MetricStatus.PASS for status_value in statuses),
                    unreliable_periods=sum(row.unreliable for row in bucket_rows),
                )
            )
            cursor += timedelta(hours=1)

    daily_rows: dict[str, list[UnitRow]] = defaultdict(list)
    for row in rows:
        if row.start_at is None:
            continue
        daily_rows[row.start_at.date().isoformat()].append(row)
    judged_metrics = sum(item.threshold is not None for item in active_metrics)
    daily: list[KpiTrendDaily] = []
    for date in sorted(daily_rows):
        date_rows = daily_rows[date]
        fail_period_count = 0
        per_period: dict[str, list[UnitRow]] = defaultdict(list)
        for row in date_rows:
            if not row.unreliable:
                per_period[row.start_time].append(row)
        for period_rows in per_period.values():
            if any(sample_status(row) is MetricStatus.FAIL for row in period_rows):
                fail_period_count += 1
        daily.append(
            KpiTrendDaily(
                date=date,
                sample_rows=len(date_rows),
                period_count=len({row.start_time for row in date_rows}),
                judged_metrics=judged_metrics,
                fail_periods=fail_period_count,
            )
        )

    return KpiTrendResponse(
        unit_code=unit_code,
        metric_id=metric.metric_id,
        column_name=metric.column_name,
        display_name=metric.display_name,
        granularity=granularity,
        aggregation=selected,
        threshold=threshold,
        window_start=rows[0].start_time if rows else None,
        window_end=rows[-1].start_time if rows else None,
        points=points,
        peak=peak,
        lowest=lowest,
        mean=mean,
        fail_periods=fail_periods,
        warn_periods=warn_periods,
        hourly=hourly,
        daily=daily,
    )


def _aggregate(statuses: list[MetricStatus]) -> MetricStatus:
    for status in (MetricStatus.FAIL, MetricStatus.WARN, MetricStatus.PASS):
        if status in statuses:
            return status
    for status in (MetricStatus.UNRELIABLE, MetricStatus.NO_DATA, MetricStatus.NOT_JUDGED):
        if status in statuses:
            return status
    return MetricStatus.NO_DATA


__all__ = ["build_timeline", "build_trend", "TIMELINE_HOURLY_LIMIT"]
