"""KPI 日健康详情的任务查询与证据组装。"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from typing import Any

from app.core.config import settings
from app.models.schemas import InspectionTask, RuleResult
from app.services import task_db
from app.services.kpi_daily_health import (
    UTC8,
    DailyPoint,
    MetricDailyHealthConfig,
    build_metric_daily_health,
    date_in_utc8,
)
from app.services.kpi_measurement_units import KpiMeasurementError
from app.services.kpi_metric_maintenance import get_metric_maintenance_config
from app.services.store import load_rule_result


def _load_rule(task_id: str, rule_code: str) -> RuleResult | None:
    rule = task_db.get_rule_result(task_id, rule_code)
    if rule is not None:
        return rule
    try:
        return load_rule_result(settings.output, task_id, rule_code)
    except (OSError, ValueError):
        return None


def _daily_health_metadata(rule: RuleResult) -> dict[str, Any]:
    raw = (rule.metadata or {}).get("daily_health")
    if not isinstance(raw, dict):
        raise KpiMeasurementError(
            "kpi_daily_health_not_available",
            "该任务由旧版巡检器生成，缺少日健康结论；请重跑任务后查看",
            404,
        )
    try:
        data_date = date.fromisoformat(str(raw.get("data_date")))
    except ValueError as exc:
        raise KpiMeasurementError(
            "kpi_daily_health_not_available",
            "日健康结论缺少有效数据日期；请重跑任务后查看",
            404,
        ) from exc
    metrics = raw.get("metrics")
    if not isinstance(metrics, list):
        raise KpiMeasurementError(
            "kpi_daily_health_not_available",
            "日健康结论缺少指标范围；请重跑任务后查看",
            404,
        )
    return {**raw, "data_date": data_date}


def _require_metric_scope(
    metadata: dict[str, Any],
    measurement_unit_id: str,
    metric_resource_id: str,
) -> dict[str, Any]:
    for item in metadata.get("metrics", []):
        if not isinstance(item, dict):
            continue
        if (
            item.get("measurement_unit_id") == measurement_unit_id
            and item.get("metric_resource_id") == metric_resource_id
        ):
            return item
    raise KpiMeasurementError(
        "kpi_daily_health_metric_not_found",
        "该测量单元指标不在本次巡检的日健康范围内",
        404,
    )


def _network_element_type(task_id: str, task: InspectionTask) -> str:
    customer = task.system.customer if task.system is not None else {}
    raw_product = customer.get("product")
    if raw_product is not None and str(raw_product).strip():
        return str(raw_product).strip().upper()
    identity = task_db.get_task_identity(task_id)
    if identity is not None and identity.product:
        return identity.product
    raise KpiMeasurementError(
        "kpi_daily_health_scope_unavailable",
        "任务缺少 KPI 网元类型，请重跑任务后查看",
        404,
    )


def _as_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _as_datetime(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _source_files(row: dict[str, Any]) -> tuple[str, ...]:
    raw = row.get("source_files")
    if not isinstance(raw, list):
        return ()
    return tuple(sorted(str(item) for item in raw if item))


def _raw_value(row: dict[str, Any]) -> float | None:
    weighted_sum = _as_float(row.get("raw_value_sum"))
    weight_sum = _as_float(row.get("raw_value_weight_sum"))
    if weighted_sum is not None and weight_sum not in (None, 0.0):
        return weighted_sum / weight_sum
    return _as_float(row.get("value_latest"))


def _aggregate_key(row: dict[str, Any]) -> tuple[str, int | None, datetime] | None:
    row_date = row.get("data_date")
    if not isinstance(row_date, date):
        return None
    period = row.get("period_minutes")
    return (
        str(row.get("object_key") or "__all__"),
        int(period) if isinstance(period, int) else None,
        datetime.combine(row_date, time.min, tzinfo=UTC8),
    )


def _row_point(
    row: dict[str, Any],
    *,
    value: float | None,
    preaggregated: bool,
    raw_value: float | None = None,
) -> DailyPoint | None:
    if value is None:
        return None
    row_date = row.get("data_date")
    if not isinstance(row_date, date):
        return None
    primary_source = row.get("primary_source_file")
    return DailyPoint(
        object_key=str(row.get("object_key") or "__all__"),
        # 日聚合使用 UTC+8 自然日作为稳定配对键，真实首末时间保留在证据字段中。
        measured_at=datetime.combine(row_date, time.min, tzinfo=UTC8),
        period_minutes=(int(row["period_minutes"]) if isinstance(row.get("period_minutes"), int) else None),
        value=value,
        raw_value=raw_value,
        source_file=str(primary_source) if primary_source else None,
        # 固化日行代表一个对象/周期/日；原子配对点固定计为一次配对。
        valid_count=(int(row["valid_count"]) if preaggregated and isinstance(row.get("valid_count"), int) else 1),
        first_measured_at=_as_datetime(row.get("first_valid_at")),
        last_measured_at=_as_datetime(row.get("last_valid_at")),
        source_files=_source_files(row),
        preaggregated=preaggregated,
        value_sum=_as_float(row.get("value_sum")) if preaggregated else None,
        value_min=_as_float(row.get("value_min")) if preaggregated else None,
        value_max=_as_float(row.get("value_max")) if preaggregated else None,
        value_latest=_as_float(row.get("value_latest")) if preaggregated else None,
    )


def _query_metric_points(
    task_id: str,
    rule_code: str,
    measurement_unit_id: str,
    metric_resource_ids: Iterable[str],
    *,
    network_element_type: str,
    numerator_metric_id: str | None,
    denominator_metric_id: str | None,
    start_date: date,
    end_date: date,
) -> dict[str, list[DailyPoint]]:
    """从 SQLite 日聚合构造日健康所需点，不读取 Parquet 或 JSONL。"""
    metric_ids = tuple(dict.fromkeys(metric_resource_ids))
    if not metric_ids:
        return {}
    rows = task_db.list_kpi_daily_aggregates_v6(
        task_id,
        network_element_type=network_element_type,
        source_rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        start_date=start_date,
        end_date=end_date,
    )
    selected = [row for row in rows if row.get("metric_resource_id") in metric_ids]
    result: dict[str, list[DailyPoint]] = {metric_id: [] for metric_id in metric_ids}
    primary_metric_id = metric_ids[0]

    # 派生日行自身携带分子/分母总量时优先使用，避免依赖额外的明细指标日行。
    direct_pair_keys: set[tuple[str, int | None, datetime]] = set()
    for row in selected:
        if row.get("metric_resource_id") != primary_metric_id:
            continue
        key = _aggregate_key(row)
        if (
            key is not None
            and _as_float(row.get("numerator_sum")) is not None
            and _as_float(row.get("denominator_sum")) is not None
            and int(row.get("paired_count") or 0) > 0
        ):
            direct_pair_keys.add(key)

    for row in selected:
        metric_id = str(row["metric_resource_id"])
        point = _row_point(
            row,
            value=_as_float(row.get("value_latest")),
            preaggregated=True,
            raw_value=_raw_value(row),
        )
        if point is not None:
            result[metric_id].append(point)

        key = _aggregate_key(row)
        if key is None:
            continue
        if metric_id == primary_metric_id and key in direct_pair_keys:
            numerator = _as_float(row.get("numerator_sum"))
            denominator = _as_float(row.get("denominator_sum"))
            if numerator_metric_id is not None:
                numerator_point = _row_point(row, value=numerator, preaggregated=False)
                if numerator_point is not None:
                    result.setdefault(numerator_metric_id, []).append(numerator_point)
            if denominator_metric_id is not None:
                denominator_point = _row_point(row, value=denominator, preaggregated=False)
                if denominator_point is not None:
                    result.setdefault(denominator_metric_id, []).append(denominator_point)
            continue
        if metric_id not in {numerator_metric_id, denominator_metric_id} or key in direct_pair_keys:
            continue
        daily_total = _as_float(row.get("value_sum"))
        if daily_total is None:
            daily_total = _as_float(row.get("value_latest"))
        pair_point = _row_point(row, value=daily_total, preaggregated=False)
        if pair_point is not None:
            result[metric_id].append(pair_point)
    return result


def _group_keys(points: Iterable[DailyPoint], day: date) -> set[tuple[str, int | None]]:
    return {(point.object_key, point.period_minutes) for point in points if date_in_utc8(point.measured_at) == day}


def _missing_yesterday_keys(
    points_by_metric: dict[str, list[DailyPoint]],
    required_metrics: Iterable[str],
    *,
    data_date: date,
) -> dict[str, set[tuple[str, int | None]]]:
    yesterday = data_date - timedelta(days=1)
    missing: dict[str, set[tuple[str, int | None]]] = {}
    for metric_id in required_metrics:
        points = points_by_metric.get(metric_id, [])
        target_keys = _group_keys(points, data_date)
        available_keys = _group_keys(points, yesterday)
        absent = target_keys - available_keys
        if absent:
            missing[metric_id] = absent
    return missing


def _history_points(
    task: InspectionTask,
    *,
    rule_code: str,
    measurement_unit_id: str,
    missing: dict[str, set[tuple[str, int | None]]],
    yesterday: date,
    network_element_type: str,
    numerator_metric_id: str | None,
    denominator_metric_id: str | None,
) -> dict[str, list[DailyPoint]]:
    """从同设备、同网元类型最近完成任务补齐缺失的昨日对象/周期证据。"""
    if not missing:
        return {}
    system = task.system
    customer = system.customer if system is not None and isinstance(system.customer, dict) else {}
    device_id = str(customer.get("device_id") or "").strip()
    completed_before = task.completed_at or task.last_run_at or task.created_at
    if not device_id or completed_before is None:
        return {}

    candidate_ids = task_db.list_previous_completed_task_ids(
        device_id,
        completed_before=completed_before,
    )
    for candidate_id in candidate_ids:
        identity = task_db.get_task_identity(candidate_id)
        if identity is None or identity.product != network_element_type:
            continue
        queried = _query_metric_points(
            candidate_id,
            rule_code,
            measurement_unit_id,
            missing,
            network_element_type=network_element_type,
            numerator_metric_id=numerator_metric_id,
            denominator_metric_id=denominator_metric_id,
            start_date=yesterday,
            end_date=yesterday,
        )
        candidate_points: dict[str, list[DailyPoint]] = {}
        for metric_id, keys in missing.items():
            matching = [
                point for point in queried.get(metric_id, []) if (point.object_key, point.period_minutes) in keys
            ]
            if matching:
                candidate_points[metric_id] = matching
        if all(metric_id in candidate_points for metric_id in missing):
            return candidate_points
    return {}


def _metric_config(config: dict[str, Any]) -> MetricDailyHealthConfig:
    return MetricDailyHealthConfig(
        measurement_unit_id=str(config["measurement_unit_id"]),
        metric_resource_id=str(config["metric_resource_id"]),
        name_zh=str(config["name_zh"]),
        role=config["role"],
        direction=config["direction"],
        warning_threshold=config["warning_threshold"],
        critical_threshold=config["critical_threshold"],
        daily_aggregation=config["daily_aggregation"],
        daily_change_threshold=config["daily_change_threshold"],
        daily_change_threshold_unit=config["daily_change_threshold_unit"],
        is_percentage=bool(config["is_percentage"]),
        zero_semantics=config["zero_semantics"],
        consistency_tolerance=float(config["consistency_tolerance"]),
        numerator_metric_id=config.get("numerator_metric_id"),
        denominator_metric_id=config.get("denominator_metric_id"),
        template=config.get("template", "success_rate"),
        config_source=config["config_source"],
        enabled=bool(config["enabled"]),
        object_match_mode=config.get("object_match_mode", "exact"),
    )


def get_kpi_daily_health_metric(
    task_id: str,
    rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
) -> dict[str, Any]:
    """按需组装单指标日健康详情，不扫描原始点文件。"""
    task = task_db.get_task(task_id)
    if task is None:
        raise KpiMeasurementError("not_found", "任务不存在", 404)
    rule = _load_rule(task_id, rule_code)
    if rule is None:
        raise KpiMeasurementError("not_found", "规则结果不存在", 404)
    metadata = _daily_health_metadata(rule)
    _require_metric_scope(metadata, measurement_unit_id, metric_resource_id)

    config_payload = get_metric_maintenance_config(measurement_unit_id, metric_resource_id)
    config = _metric_config(config_payload)
    data_date: date = metadata["data_date"]
    network_element_type = _network_element_type(task_id, task)

    metric_ids = [metric_resource_id]
    if config.role == "derived" and config.numerator_metric_id and config.denominator_metric_id:
        metric_ids.extend([config.numerator_metric_id, config.denominator_metric_id])
    points_by_metric = _query_metric_points(
        task_id,
        rule_code,
        measurement_unit_id,
        metric_ids,
        network_element_type=network_element_type,
        numerator_metric_id=config.numerator_metric_id if config.role == "derived" else None,
        denominator_metric_id=config.denominator_metric_id if config.role == "derived" else None,
        start_date=data_date - timedelta(days=6),
        end_date=data_date,
    )

    required_metrics = (
        [config.numerator_metric_id, config.denominator_metric_id]
        if config.role == "derived"
        and config.numerator_metric_id is not None
        and config.denominator_metric_id is not None
        else [metric_resource_id]
    )
    missing = _missing_yesterday_keys(
        points_by_metric,
        required_metrics,
        data_date=data_date,
    )
    history = _history_points(
        task,
        rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        missing=missing,
        yesterday=data_date - timedelta(days=1),
        network_element_type=network_element_type,
        numerator_metric_id=config.numerator_metric_id if config.role == "derived" else None,
        denominator_metric_id=config.denominator_metric_id if config.role == "derived" else None,
    )
    for metric_id, points in history.items():
        points_by_metric.setdefault(metric_id, []).extend(points)

    if config.role == "derived":
        result = build_metric_daily_health(
            config,
            points_by_metric.get(metric_resource_id, []),
            numerator_points=points_by_metric.get(str(config.numerator_metric_id), []),
            denominator_points=points_by_metric.get(str(config.denominator_metric_id), []),
            raw_rate_points=points_by_metric.get(metric_resource_id, []),
            anchor_date=data_date,
        )
    else:
        result = build_metric_daily_health(
            config,
            points_by_metric.get(metric_resource_id, []),
            anchor_date=data_date,
        )
    return {
        "task_id": task_id,
        "rule_code": rule_code,
        "measurement_unit_id": measurement_unit_id,
        "metric_resource_id": metric_resource_id,
        **result,
    }
