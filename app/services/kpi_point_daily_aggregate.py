"""把 KPI Parquet 点流投影为 SQLite 日聚合，不改变既有判定语义。"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from app.services.kpi_daily_health import (
    DailyPoint,
    _deduplicate_points,
    _pair_derived_points,
    date_in_utc8,
)
from app.services.task_db import KpiDailyAggregateData, KpiScopeItemData

_UNREADABLE_VALUE_STATUSES = frozenset({"empty", "parse_error", "non_finite"})
_GroupKey = tuple[str, int | None, date]


@dataclass(frozen=True, slots=True)
class _RawPoint:
    metric_resource_id: str
    object_key: str
    period_minutes: int | None
    measured_at: datetime
    data_date: date
    value: float | None
    raw_value: float | None
    value_status: str
    source_file: str
    line_number: int
    column_index: int


def _as_datetime(value: object) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _as_float(value: object) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return float(value)


def _normalize_point(point: Mapping[str, Any]) -> _RawPoint | None:
    if point.get("time_status") != "valid":
        return None
    measured_at = _as_datetime(point.get("measured_at"))
    if measured_at is None:
        return None
    data_date = date_in_utc8(measured_at)
    if data_date == date(1970, 1, 1):
        return None
    metric_id = str(point.get("metric_resource_id") or "")
    if not metric_id:
        return None
    value_status = str(point.get("value_status") or "")
    value = _as_float(point.get("value"))
    raw_text = str(point.get("value_raw") or "").strip()
    try:
        raw_value = float(raw_text) if raw_text else _as_float(point.get("raw_value"))
    except ValueError:
        raw_value = None
    if value_status == "valid" and value is not None and not math.isfinite(value):
        value_status = "non_finite"
    if raw_value is not None and not math.isfinite(raw_value):
        raw_value = None
    period_value = point.get("period_minutes")
    return _RawPoint(
        metric_resource_id=metric_id,
        object_key=str(point.get("object_key") or "__all__"),
        period_minutes=(
            int(period_value) if isinstance(period_value, int) and not isinstance(period_value, bool) else None
        ),
        measured_at=measured_at,
        data_date=data_date,
        value=value if value_status == "valid" else None,
        raw_value=raw_value,
        value_status=value_status,
        source_file=str(point.get("source_file") or ""),
        line_number=int(point.get("line_number") or 0),
        column_index=int(point.get("column_index") or 0),
    )


def _group_key(point: _RawPoint) -> _GroupKey:
    return point.object_key, point.period_minutes, point.data_date


def _stable_order(point: _RawPoint) -> str:
    return json.dumps(
        {
            "data_date": point.data_date.isoformat(),
            "object_key": point.object_key,
            "period_minutes": point.period_minutes,
            "measured_at": point.measured_at.isoformat(),
            "source_file": point.source_file,
            "line_number": point.line_number,
            "column_index": point.column_index,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _source_files(points: Iterable[_RawPoint]) -> tuple[str, ...]:
    return tuple(sorted({point.source_file for point in points if point.source_file}))


def _unreadable_count(points: Iterable[_RawPoint]) -> int:
    return sum(1 for point in points if point.value_status in _UNREADABLE_VALUE_STATUSES)


def _status_counts(points: Iterable[_RawPoint]) -> Counter[str]:
    return Counter(point.value_status for point in points)


def _daily_points(points: Iterable[_RawPoint]) -> list[DailyPoint]:
    return _deduplicate_points(
        DailyPoint(
            object_key=point.object_key,
            measured_at=point.measured_at,
            period_minutes=point.period_minutes,
            value=point.value,
            raw_value=point.raw_value,
            source_file=point.source_file,
            unreadable=point.value is None,
        )
        for point in points
    )


def _base_aggregate(
    points: list[_RawPoint],
    *,
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
    data_date: date,
    now: datetime,
) -> KpiDailyAggregateData:
    deduplicated = _daily_points(points)
    valid = [point for point in deduplicated if point.value is not None]
    values = [float(point.value) for point in valid if point.value is not None]
    latest = valid[-1] if valid else None
    latest_raw = max(
        (
            point
            for point in points
            if latest is not None and point.value is not None and point.measured_at == latest.measured_at
        ),
        key=lambda point: (point.source_file, point.line_number, point.column_index),
        default=None,
    )
    statuses = _status_counts(points)
    unreadable = _unreadable_count(points)
    sources = _source_files(points)
    return KpiDailyAggregateData(
        task_id=task_id,
        network_element_type=network_element_type,
        source_rule_code=source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
        data_date=data_date,
        raw_row_count=len(points),
        point_count=len(deduplicated),
        valid_count=len(valid),
        zero_value_count=sum(1 for value in values if value == 0.0),
        empty_count=statuses["empty"],
        not_applicable_count=statuses["zero_denominator"],
        parse_error_count=statuses["parse_error"],
        non_finite_count=statuses["non_finite"],
        invalid_time_count=0,
        unreadable_count=unreadable,
        has_unreadable=unreadable > 0,
        value_sum=sum(values) if values else None,
        value_min=min(values) if values else None,
        value_max=max(values) if values else None,
        value_latest=(float(latest.value) if latest is not None and latest.value is not None else None),
        latest_point_order=(_stable_order(latest_raw) if latest_raw is not None else None),
        first_valid_at=(min(point.measured_at for point in valid) if valid else None),
        last_valid_at=(max(point.measured_at for point in valid) if valid else None),
        numerator_sum=None,
        denominator_sum=None,
        numerator_count=0,
        denominator_count=0,
        paired_count=0,
        zero_denominator_count=0,
        both_zero_count=0,
        raw_value_sum=None,
        raw_value_weight_sum=None,
        raw_pair_count=0,
        source_files=sources,
        primary_source_file=(sources[0] if sources else None),
        created_at=now,
        updated_at=now,
    )


def _pair_source_points(
    numerator_points: list[DailyPoint],
    denominator_points: list[DailyPoint],
) -> list[tuple[DailyPoint, DailyPoint]]:
    return _pair_derived_points(numerator_points, denominator_points)


def _derived_aggregate(
    *,
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    measurement_unit_id: str,
    scope_item: KpiScopeItemData,
    object_key: str,
    period_minutes: int | None,
    data_date: date,
    numerator_raw: list[_RawPoint],
    denominator_raw: list[_RawPoint],
    numerator_points: list[DailyPoint],
    denominator_points: list[DailyPoint],
    now: datetime,
) -> KpiDailyAggregateData | None:
    pairs = _pair_source_points(numerator_points, denominator_points)
    if not pairs:
        return None
    paired_times = {(item.object_key, item.period_minutes, item.measured_at) for pair in pairs for item in pair}
    paired_numerator_raw = [
        point for point in numerator_raw if (point.object_key, point.period_minutes, point.measured_at) in paired_times
    ]
    paired_denominator_raw = [
        point
        for point in denominator_raw
        if (point.object_key, point.period_minutes, point.measured_at) in paired_times
    ]
    paired_raw = [*paired_numerator_raw, *paired_denominator_raw]
    valid_pairs = [
        (numerator, denominator)
        for numerator, denominator in pairs
        if numerator.value is not None and denominator.value is not None and denominator.value != 0
    ]
    derived_values = [
        float(numerator.value) / float(denominator.value) * 100
        for numerator, denominator in valid_pairs
        if numerator.value is not None and denominator.value is not None
    ]
    numerator_sum = sum(float(numerator.value) for numerator, _ in pairs if numerator.value is not None)
    denominator_sum = sum(float(denominator.value) for _, denominator in pairs if denominator.value is not None)
    raw_weights = [
        denominator.value
        for numerator, denominator in pairs
        if numerator.raw_value is not None and denominator.value is not None and denominator.value > 0
    ]
    raw_value_sum = sum(
        float(numerator.raw_value) * float(denominator.value)
        for numerator, denominator in pairs
        if numerator.raw_value is not None and denominator.value is not None and denominator.value > 0
    )
    statuses = _status_counts(paired_raw)
    unreadable = _unreadable_count(paired_raw)
    sources = _source_files(paired_raw)
    latest_pair = max(
        valid_pairs,
        key=lambda pair: (pair[0].measured_at, pair[0].source_file or "", pair[1].source_file or ""),
        default=None,
    )
    latest_raw = max(
        (
            point
            for point in paired_numerator_raw
            if latest_pair is not None and point.measured_at == latest_pair[0].measured_at
        ),
        key=lambda point: (point.source_file, point.line_number, point.column_index),
        default=None,
    )
    return KpiDailyAggregateData(
        task_id=task_id,
        network_element_type=network_element_type,
        source_rule_code=source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=scope_item.metric_resource_id,
        object_key=object_key,
        period_minutes=period_minutes,
        data_date=data_date,
        raw_row_count=len(paired_raw),
        point_count=len(pairs),
        valid_count=len(derived_values),
        zero_value_count=sum(1 for value in derived_values if value == 0.0),
        empty_count=statuses["empty"],
        not_applicable_count=sum(1 for _, denominator in pairs if denominator.value == 0),
        parse_error_count=statuses["parse_error"],
        non_finite_count=statuses["non_finite"],
        invalid_time_count=0,
        unreadable_count=unreadable,
        has_unreadable=unreadable > 0,
        value_sum=sum(derived_values) if derived_values else None,
        value_min=min(derived_values) if derived_values else None,
        value_max=max(derived_values) if derived_values else None,
        value_latest=(
            float(latest_pair[0].value) / float(latest_pair[1].value) * 100
            if latest_pair is not None and latest_pair[0].value is not None and latest_pair[1].value not in (None, 0)
            else None
        ),
        latest_point_order=(_stable_order(latest_raw) if latest_raw is not None else None),
        first_valid_at=min((pair[0].measured_at for pair in valid_pairs), default=None),
        last_valid_at=max((pair[0].measured_at for pair in valid_pairs), default=None),
        numerator_sum=numerator_sum,
        denominator_sum=denominator_sum,
        numerator_count=len(pairs),
        denominator_count=len(pairs),
        paired_count=len(pairs),
        zero_denominator_count=sum(1 for _, denominator in pairs if denominator.value == 0),
        both_zero_count=sum(1 for numerator, denominator in pairs if numerator.value == 0 and denominator.value == 0),
        raw_value_sum=(raw_value_sum if raw_weights else None),
        raw_value_weight_sum=(sum(float(value) for value in raw_weights) if raw_weights else None),
        raw_pair_count=len(raw_weights),
        source_files=sources,
        primary_source_file=(sources[0] if sources else None),
        created_at=now,
        updated_at=now,
    )


def build_kpi_daily_aggregates(
    points: Iterable[Mapping[str, Any]],
    *,
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    scope_items: Iterable[KpiScopeItemData],
    created_at: datetime | None = None,
) -> list[KpiDailyAggregateData]:
    """按任务冻结配置把点流固化为日聚合，派生指标只做精确三元组配对。"""
    now = (created_at or datetime.now(UTC)).astimezone(UTC)
    scopes = list(scope_items)
    scope_by_metric = {item.metric_resource_id: item for item in scopes}
    grouped: dict[tuple[str, _GroupKey], list[_RawPoint]] = defaultdict(list)
    for raw_point in points:
        point = _normalize_point(raw_point)
        if point is None or point.metric_resource_id not in scope_by_metric:
            continue
        grouped[(point.metric_resource_id, _group_key(point))].append(point)

    rows: list[KpiDailyAggregateData] = []
    for scope_item in scopes:
        role = str(scope_item.config_snapshot.get("role") or scope_item.metric_kind or "base")
        if role == "derived":
            continue
        for (metric_id, (object_key, period_minutes, data_date)), group_points in sorted(grouped.items()):
            if metric_id != scope_item.metric_resource_id:
                continue
            rows.append(
                _base_aggregate(
                    group_points,
                    task_id=task_id,
                    network_element_type=network_element_type,
                    source_rule_code=source_rule_code,
                    measurement_unit_id=scope_item.measurement_unit_id,
                    metric_resource_id=scope_item.metric_resource_id,
                    object_key=object_key,
                    period_minutes=period_minutes,
                    data_date=data_date,
                    now=now,
                )
            )

    for scope_item in scopes:
        role = str(scope_item.config_snapshot.get("role") or scope_item.metric_kind or "base")
        if role != "derived":
            continue
        numerator_metric_id = scope_item.config_snapshot.get("numerator_metric_id")
        denominator_metric_id = scope_item.config_snapshot.get("denominator_metric_id")
        if not isinstance(numerator_metric_id, str) or not isinstance(denominator_metric_id, str):
            continue
        group_keys = sorted(
            {key for metric_id, key in grouped if metric_id in {numerator_metric_id, denominator_metric_id}},
            key=lambda item: (item[2], item[0], item[1] is None, item[1] or 0),
        )
        for object_key, period_minutes, data_date in group_keys:
            numerator_raw = grouped.get((numerator_metric_id, (object_key, period_minutes, data_date)), [])
            denominator_raw = grouped.get((denominator_metric_id, (object_key, period_minutes, data_date)), [])
            row = _derived_aggregate(
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code=source_rule_code,
                measurement_unit_id=scope_item.measurement_unit_id,
                scope_item=scope_item,
                object_key=object_key,
                period_minutes=period_minutes,
                data_date=data_date,
                numerator_raw=numerator_raw,
                denominator_raw=denominator_raw,
                numerator_points=_daily_points(numerator_raw),
                denominator_points=_daily_points(denominator_raw),
                now=now,
            )
            if row is not None:
                rows.append(row)

    return sorted(
        rows,
        key=lambda row: (
            row.data_date,
            row.metric_resource_id,
            row.object_key,
            row.period_minutes is None,
            row.period_minutes or 0,
        ),
    )
