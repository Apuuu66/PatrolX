"""KPI v7 五类主行为判定。

evaluator 只消费 parser 的规范化结果与任务冻结配置，不重新打开 CSV、不查询
可变配置，也不生成派生指标。判定口径固定为：

- CPU：当天最大值严格大于冻结基线才需处理；
- 成功率：当天最低值低于 100% 才需处理；
- 失败数：当天有效点合计大于 0 才需处理；
- 内存：只展示最近 3 天趋势，不进入需处理；
- 仅展示：不因数值进入需处理。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.models.kpi_v7 import (
    KpiAggregationV7,
    KpiBaselineStatusV7,
    KpiMetricResultBaselineV7,
    KpiMetricResultDataQualityV7,
    KpiMetricResultTodayV7,
    KpiMetricResultTrendPointV7,
    KpiPrimaryBehaviorV7,
    KpiResultStatusV7,
    KpiTagRefV7,
    KpiUnitCodeV7,
)
from app.services.kpi_v7.parser import (
    EFFECTIVE_RELIABILITY,
    RULE_VERSION,
    WINDOW_DAYS,
    WINDOW_TIMEZONE,
    ParsedPoint,
    ParsedTask,
)

PRIMARY_BEHAVIOR_LABELS: dict[KpiPrimaryBehaviorV7, str] = {
    KpiPrimaryBehaviorV7.DISPLAY_ONLY: "仅展示",
    KpiPrimaryBehaviorV7.SUCCESS_RATE: "成功率关注",
    KpiPrimaryBehaviorV7.FAILURE_COUNT: "失败数关注",
    KpiPrimaryBehaviorV7.CPU_GUARD: "CPU 看护",
    KpiPrimaryBehaviorV7.MEMORY_GUARD: "内存看护",
}

AGGREGATIONS: dict[KpiPrimaryBehaviorV7, KpiAggregationV7] = {
    KpiPrimaryBehaviorV7.CPU_GUARD: KpiAggregationV7.MAX,
    KpiPrimaryBehaviorV7.SUCCESS_RATE: KpiAggregationV7.MIN,
    KpiPrimaryBehaviorV7.FAILURE_COUNT: KpiAggregationV7.SUM,
    KpiPrimaryBehaviorV7.MEMORY_GUARD: KpiAggregationV7.LATEST,
    KpiPrimaryBehaviorV7.DISPLAY_ONLY: KpiAggregationV7.LATEST,
}

TEAM_FOCUS_TAG_CODE = "team_focus"


@dataclass(frozen=True, slots=True)
class MetricEvaluation:
    """单个对象与指标绑定的判定结果。"""

    measurement_unit_id: str
    object_key: str
    object_display_name: str
    metric_definition_id: str
    metric_id: str
    metric_name_zh: str
    metric_name_en: str
    unit_code: KpiUnitCodeV7
    display_unit: str | None
    source_column: str
    primary_behavior: KpiPrimaryBehaviorV7
    primary_behavior_label: str
    additional_tags: tuple[KpiTagRefV7, ...]
    is_team_focus: bool
    status: KpiResultStatusV7
    status_reason: str | None
    status_detail: str | None
    today: KpiMetricResultTodayV7
    trend: tuple[KpiMetricResultTrendPointV7, ...]
    baseline: KpiMetricResultBaselineV7
    data_quality: KpiMetricResultDataQualityV7


@dataclass(frozen=True, slots=True)
class TaskEvaluation:
    """任务级判定结果集合；顺序由冻结配置决定且稳定。"""

    results: tuple[MetricEvaluation, ...]
    rule_version: str = RULE_VERSION

    @property
    def needs_attention(self) -> tuple[MetricEvaluation, ...]:
        return tuple(item for item in self.results if item.status == KpiResultStatusV7.ATTENTION)


def _behavior(value: KpiPrimaryBehaviorV7 | str) -> KpiPrimaryBehaviorV7:
    return value if isinstance(value, KpiPrimaryBehaviorV7) else KpiPrimaryBehaviorV7(value)


def _unit_code(value: object) -> KpiUnitCodeV7:
    try:
        return KpiUnitCodeV7(str(value))
    except ValueError:
        return KpiUnitCodeV7.UNKNOWN


def _parse_number(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return number


def _is_effective_point(point: ParsedPoint, parsed: ParsedTask) -> bool:
    if point.start_at is None or point.volume != 0:
        return False
    if point.reliability != EFFECTIVE_RELIABILITY or point.cause.strip():
        return False
    if point.period_minutes is not None and point.period_minutes != point.file_period_minutes:
        return False
    return parsed.window is None or parsed.window.contains(point.start_at)


def _aggregate(behavior: KpiPrimaryBehaviorV7, points: Sequence[tuple[ParsedPoint, float]]) -> float | None:
    if not points:
        return None
    values = [value for _, value in points]
    if behavior == KpiPrimaryBehaviorV7.CPU_GUARD:
        return max(values)
    if behavior == KpiPrimaryBehaviorV7.SUCCESS_RATE:
        return min(values)
    if behavior == KpiPrimaryBehaviorV7.FAILURE_COUNT:
        return math.fsum(values)
    latest = max(points, key=lambda item: (item[0].start_at, item[0].relative_path, item[0].source_row))
    return latest[1]


def _daily_aggregates(
    behavior: KpiPrimaryBehaviorV7,
    effective: Sequence[tuple[ParsedPoint, float]],
    parsed: ParsedTask,
) -> dict[date, tuple[float, int]]:
    if parsed.window is None:
        return {}
    buckets: dict[date, list[tuple[ParsedPoint, float]]] = {}
    for point, value in effective:
        local_date = point.start_at.astimezone(WINDOW_TIMEZONE).date()  # type: ignore[union-attr]
        buckets.setdefault(local_date, []).append((point, value))
    result: dict[date, tuple[float, int]] = {}
    for offset in range(WINDOW_DAYS):
        day = parsed.window.start_date + timedelta(days=offset)
        items = buckets.get(day)
        if not items:
            continue
        aggregated = _aggregate(behavior, items)
        if aggregated is not None:
            result[day] = (aggregated, len(items))
    return result


def _baseline(
    behavior: KpiPrimaryBehaviorV7,
    baseline_value: float | None,
    baseline_frozen_at: str | None,
) -> KpiMetricResultBaselineV7:
    if behavior != KpiPrimaryBehaviorV7.CPU_GUARD:
        return KpiMetricResultBaselineV7(status=KpiBaselineStatusV7.NOT_APPLICABLE)
    if baseline_value is None:
        return KpiMetricResultBaselineV7(status=KpiBaselineStatusV7.MISSING)
    return KpiMetricResultBaselineV7(
        status=KpiBaselineStatusV7.CONFIGURED,
        value=baseline_value,
        frozen_at=baseline_frozen_at,
    )


def _status_detail(
    behavior: KpiPrimaryBehaviorV7,
    status: KpiResultStatusV7,
    reason: str | None,
    today_value: float | None,
    baseline_value: float | None,
) -> str | None:
    if reason == "file_parse_error":
        return "来源文件解析失败，无法判定。"
    if reason == "invalid_metric_value":
        return "来源列没有有效数值，无法判定。"
    if reason == "no_valid_start_time":
        return "任务没有有效 StarTime，无法确定三天窗口。"
    if reason == "no_effective_points":
        return "窗口内没有可用于判定的有效点。"
    if reason == "no_baseline":
        return "未配置冻结基线，无法判定 CPU 是否需处理。"
    if reason == "memory_trend_display_only":
        return "内存仅展示最近 3 天趋势，不进入需处理。"
    if reason == "display_only":
        return "仅展示指标不参与需处理判定。"
    if today_value is None:
        return None
    if behavior == KpiPrimaryBehaviorV7.CPU_GUARD:
        if status == KpiResultStatusV7.ATTENTION:
            return f"当天最大 CPU {today_value:.3f}%，高于冻结基线 {baseline_value:.3f}%。"  # type: ignore[arg-type]
        return f"当天最大 CPU {today_value:.3f}%，未超过冻结基线 {baseline_value:.3f}%。"  # type: ignore[arg-type]
    if behavior == KpiPrimaryBehaviorV7.SUCCESS_RATE:
        if status == KpiResultStatusV7.ATTENTION:
            return f"当天最低成功率 {today_value:.3f}%，低于 100%。"
        return f"当天最低成功率 {today_value:.3f}%，未低于 100%。"
    if behavior == KpiPrimaryBehaviorV7.FAILURE_COUNT:
        if status == KpiResultStatusV7.ATTENTION:
            return f"当天失败数合计 {today_value:g}，大于 0。"
        return f"当天失败数合计 {today_value:g}，未大于 0。"
    return None


def evaluate_metric(
    parsed: ParsedTask,
    *,
    measurement_unit_id: str,
    object_key: str,
    display_name: str,
    metric_definition_id: str,
    metric_id: str,
    name_zh: str,
    name_en: str,
    unit_code: KpiUnitCodeV7 | str,
    display_unit: str | None,
    source_column: str,
    primary_behavior: KpiPrimaryBehaviorV7 | str,
    baseline_value: float | None = None,
    baseline_frozen_at: str | None = None,
    additional_tags: Sequence[KpiTagRefV7] = (),
) -> MetricEvaluation:
    """判定单个对象与指标绑定；不访问文件或数据库。"""

    behavior = _behavior(primary_behavior)
    code = _unit_code(unit_code)
    rows = parsed.rows_for(measurement_unit_id, object_key)
    effective: list[tuple[ParsedPoint, float]] = []
    invalid_value_count = 0
    for row in rows:
        value = _parse_number(row.value(source_column))
        if value is None:
            invalid_value_count += 1
        elif _is_effective_point(row, parsed):
            effective.append((row, value))

    data_quality = KpiMetricResultDataQualityV7(
        input_point_count=len(rows),
        effective_point_count=len(effective),
        invalid_time_count=sum(1 for row in rows if row.start_at is None),
        not_reliable_count=sum(1 for row in rows if row.reliability != EFFECTIVE_RELIABILITY),
        nonempty_cause_count=sum(1 for row in rows if bool(row.cause.strip())),
        invalid_value_count=invalid_value_count,
    )
    daily = _daily_aggregates(behavior, effective, parsed)
    today_value: float | None = None
    today_count = 0
    if parsed.window is not None:
        today_aggregate = daily.get(parsed.window.end_date)
        if today_aggregate is not None:
            today_value, today_count = today_aggregate
    today = KpiMetricResultTodayV7(
        date=parsed.window.end_date.isoformat() if parsed.window is not None else None,
        value=today_value,
        aggregation=AGGREGATIONS[behavior],
        daily_unit_code=code,
        point_count=today_count,
    )
    trend = tuple(
        KpiMetricResultTrendPointV7(
            date=day.isoformat(),
            value=value,
            aggregation=AGGREGATIONS[behavior],
            point_count=count,
        )
        for day, (value, count) in sorted(daily.items())
    )

    file_errors = parsed.file_errors(measurement_unit_id)
    if not rows and file_errors:
        status = KpiResultStatusV7.DATA_ERROR
        reason: str | None = "file_parse_error"
    elif parsed.window is None:
        status = KpiResultStatusV7.UNJUDGEABLE
        reason = "no_valid_start_time"
    elif not rows:
        status = KpiResultStatusV7.UNJUDGEABLE
        reason = "no_effective_points"
    elif behavior == KpiPrimaryBehaviorV7.CPU_GUARD:
        if today_count == 0:
            if invalid_value_count == len(rows):
                status = KpiResultStatusV7.DATA_ERROR
                reason = "invalid_metric_value"
            else:
                status = KpiResultStatusV7.UNJUDGEABLE
                reason = "no_effective_points"
        elif baseline_value is None:
            status = KpiResultStatusV7.NO_BASELINE
            reason = "no_baseline"
        elif today_value is not None and today_value > baseline_value:
            status = KpiResultStatusV7.ATTENTION
            reason = "cpu_above_baseline"
        else:
            status = KpiResultStatusV7.NORMAL
            reason = None
    elif behavior == KpiPrimaryBehaviorV7.SUCCESS_RATE:
        if today_count == 0:
            if invalid_value_count == len(rows):
                status = KpiResultStatusV7.DATA_ERROR
                reason = "invalid_metric_value"
            else:
                status = KpiResultStatusV7.UNJUDGEABLE
                reason = "no_effective_points"
        elif today_value is not None and today_value < 100:
            status = KpiResultStatusV7.ATTENTION
            reason = "success_rate_below_100"
        else:
            status = KpiResultStatusV7.NORMAL
            reason = None
    elif behavior == KpiPrimaryBehaviorV7.FAILURE_COUNT:
        if today_count == 0:
            if invalid_value_count == len(rows):
                status = KpiResultStatusV7.DATA_ERROR
                reason = "invalid_metric_value"
            else:
                status = KpiResultStatusV7.UNJUDGEABLE
                reason = "no_effective_points"
        elif today_value is not None and today_value > 0:
            status = KpiResultStatusV7.ATTENTION
            reason = "failure_count_positive"
        else:
            status = KpiResultStatusV7.NORMAL
            reason = None
    elif behavior == KpiPrimaryBehaviorV7.MEMORY_GUARD:
        if not effective:
            if invalid_value_count == len(rows):
                status = KpiResultStatusV7.DATA_ERROR
                reason = "invalid_metric_value"
            else:
                status = KpiResultStatusV7.UNJUDGEABLE
                reason = "no_effective_points"
        else:
            status = KpiResultStatusV7.OBSERVE
            reason = "memory_trend_display_only"
    else:
        if not effective:
            if invalid_value_count == len(rows):
                status = KpiResultStatusV7.DATA_ERROR
                reason = "invalid_metric_value"
            else:
                status = KpiResultStatusV7.UNJUDGEABLE
                reason = "no_effective_points"
        else:
            status = KpiResultStatusV7.NORMAL
            reason = "display_only"

    tags = tuple(additional_tags)
    return MetricEvaluation(
        measurement_unit_id=measurement_unit_id,
        object_key=object_key,
        object_display_name=display_name,
        metric_definition_id=metric_definition_id,
        metric_id=metric_id,
        metric_name_zh=name_zh,
        metric_name_en=name_en,
        unit_code=code,
        display_unit=display_unit,
        source_column=source_column,
        primary_behavior=behavior,
        primary_behavior_label=PRIMARY_BEHAVIOR_LABELS[behavior],
        additional_tags=tags,
        is_team_focus=any(tag.code == TEAM_FOCUS_TAG_CODE for tag in tags),
        status=status,
        status_reason=reason,
        status_detail=_status_detail(behavior, status, reason, today_value, baseline_value),
        today=today,
        trend=trend,
        baseline=_baseline(behavior, baseline_value, baseline_frozen_at),
        data_quality=data_quality,
    )


def evaluate_snapshot(snapshot: Mapping[str, Any], parsed: ParsedTask) -> TaskEvaluation:
    """按冻结配置中的已确认绑定逐项判定；不读取可变配置。"""

    results: list[MetricEvaluation] = []
    for unit in snapshot.get("measurement_units", []):
        if not isinstance(unit, Mapping) or not unit.get("inspection_enabled", True):
            continue
        unit_id = str(unit["measurement_unit_id"])
        metrics = {
            str(metric["metric_definition_id"]): metric
            for metric in unit.get("metrics", [])
            if isinstance(metric, Mapping)
        }
        objects = {str(obj["object_key"]): obj for obj in unit.get("objects", []) if isinstance(obj, Mapping)}
        baselines = {
            (str(baseline["object_key"]), str(baseline["metric_definition_id"])): baseline
            for baseline in unit.get("baselines", [])
            if isinstance(baseline, Mapping)
        }
        bindings = sorted(
            (binding for binding in unit.get("bindings", []) if isinstance(binding, Mapping)),
            key=lambda binding: (str(binding["object_key"]), str(binding["metric_definition_id"])),
        )
        for binding in bindings:
            object_key = str(binding["object_key"])
            metric_definition_id = str(binding["metric_definition_id"])
            obj = objects.get(object_key)
            metric = metrics.get(metric_definition_id)
            if obj is None or metric is None:
                continue
            baseline = baselines.get((object_key, metric_definition_id))
            baseline_value: float | None = None
            baseline_frozen_at: str | None = None
            if baseline is not None and baseline.get("state") == "active":
                raw_value = baseline.get("value")
                baseline_value = float(raw_value) if isinstance(raw_value, int | float) else None
                baseline_frozen_at = str(baseline["frozen_at"]) if isinstance(baseline.get("frozen_at"), str) else None
            tags = tuple(
                KpiTagRefV7.model_validate(tag) for tag in metric.get("additional_tags", []) if isinstance(tag, Mapping)
            )
            results.append(
                evaluate_metric(
                    parsed,
                    measurement_unit_id=unit_id,
                    object_key=object_key,
                    display_name=str(obj["display_name"]),
                    metric_definition_id=metric_definition_id,
                    metric_id=str(metric["metric_id"]),
                    name_zh=str(metric["name_zh"]),
                    name_en=str(metric["name_en"]),
                    unit_code=metric.get("unit_code", "unknown"),
                    display_unit=metric.get("display_unit"),
                    source_column=str(binding["source_column"]),
                    primary_behavior=metric.get("primary_behavior", "display_only"),
                    baseline_value=baseline_value,
                    baseline_frozen_at=baseline_frozen_at,
                    additional_tags=tags,
                )
            )
    return TaskEvaluation(results=tuple(results))


__all__ = [
    "AGGREGATIONS",
    "MetricEvaluation",
    "PRIMARY_BEHAVIOR_LABELS",
    "TaskEvaluation",
    "evaluate_metric",
    "evaluate_snapshot",
]
