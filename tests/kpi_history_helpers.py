"""KPI 历史技术分析测试助手：只写 SQLite 日聚合，不再生成 JSONL 点索引。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from app.services import task_db

_UTC8 = timezone(timedelta(hours=8))


def _parse_measured_at(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def write_daily_history(
    task_id: str,
    records: list[dict[str, Any]],
    *,
    output: object | None = None,
) -> None:
    """把测试点按 UTC+8 自然日聚合为 SQLite 日统计并整任务替换。"""
    del output
    grouped: dict[tuple[object, ...], list[dict[str, Any]]] = {}
    for raw in records:
        measured_at = _parse_measured_at(raw["measured_at"])
        source_file = str(raw.get("source_file") or "daily.csv")
        line_number = int(raw.get("line_number") or 0)
        column_index = int(raw.get("column_index") or 0)
        network_element_type = str(raw.get("network_element_type") or "UMF").strip().upper()
        source_rule_code = str(raw.get("source_rule_code") or "kpi.measurement_units")
        measurement_unit_id = str(raw["measurement_unit_id"])
        metric_resource_id = str(raw["metric_resource_id"])
        object_key = str(raw.get("object_key") or "__all__")
        period_minutes = raw.get("period_minutes")
        data_date = measured_at.astimezone(_UTC8).date()
        key = (
            network_element_type,
            source_rule_code,
            measurement_unit_id,
            metric_resource_id,
            object_key,
            period_minutes,
            data_date,
        )
        grouped.setdefault(key, []).append(
            {
                "measured_at": measured_at,
                "value": float(raw["value"]),
                "source_file": source_file,
                "line_number": line_number,
                "column_index": column_index,
            }
        )

    rows: list[task_db.KpiDailyAggregateData] = []
    for key, points in sorted(grouped.items(), key=lambda item: item[0]):
        (
            network_element_type,
            source_rule_code,
            measurement_unit_id,
            metric_resource_id,
            object_key,
            period_minutes,
            data_date,
        ) = key
        ordered = sorted(
            points,
            key=lambda point: (
                point["measured_at"],
                point["source_file"],
                point["line_number"],
                point["column_index"],
            ),
        )
        latest = ordered[-1]
        values = [float(point["value"]) for point in ordered]
        source_files = tuple(sorted({str(point["source_file"]) for point in ordered}))
        latest_time = latest["measured_at"].isoformat()
        rows.append(
            task_db.KpiDailyAggregateData(
                task_id=task_id,
                network_element_type=str(network_element_type),
                source_rule_code=str(source_rule_code),
                measurement_unit_id=str(measurement_unit_id),
                metric_resource_id=str(metric_resource_id),
                object_key=str(object_key),
                period_minutes=period_minutes if period_minutes is None else int(period_minutes),
                data_date=data_date,
                raw_row_count=len(ordered),
                point_count=len(ordered),
                valid_count=len(ordered),
                zero_value_count=sum(value == 0.0 for value in values),
                empty_count=0,
                not_applicable_count=0,
                parse_error_count=0,
                non_finite_count=0,
                invalid_time_count=0,
                unreadable_count=0,
                has_unreadable=False,
                value_sum=sum(values),
                value_min=min(values),
                value_max=max(values),
                value_latest=float(latest["value"]),
                latest_point_order=(
                    f"{latest_time}|{latest['source_file']}|{latest['line_number']}|{latest['column_index']}"
                ),
                first_valid_at=ordered[0]["measured_at"],
                last_valid_at=latest["measured_at"],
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
                source_files=source_files,
                primary_source_file=str(latest["source_file"]),
                created_at=ordered[0]["measured_at"],
                updated_at=latest["measured_at"],
            )
        )
    task_db.replace_kpi_daily_aggregates_v6(task_id, rows)
