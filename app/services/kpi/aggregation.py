"""KPI 趋势聚合规则；平均永远不会作为默认值。"""

from __future__ import annotations

import statistics
from collections import Counter

from app.models.kpi import KpiThreshold, TrendAggregation


def default_aggregation(threshold: KpiThreshold | None, column_name: str) -> TrendAggregation:
    """按阈值方向或指标语义推断默认聚合方式。"""
    if threshold is not None:
        return TrendAggregation.MAX if threshold.comparison.value == "above" else TrendAggregation.MIN
    if "(%)" in column_name.casefold():
        return TrendAggregation.MIN
    return TrendAggregation.SUM


def aggregate(values: list[float], aggregation: TrendAggregation) -> float | None:
    """聚合非空数值；空集合返回 None。"""
    if not values:
        return None
    if aggregation is TrendAggregation.SUM:
        return sum(values)
    if aggregation is TrendAggregation.AVG:
        return statistics.fmean(values)
    if aggregation is TrendAggregation.MAX:
        return max(values)
    return min(values)


def bucket_mode(values: list[float]) -> float | None:
    """时间线只在每桶包含多行时保留最常见值；主要用于单值展示。"""
    if not values:
        return None
    counts = Counter(values)
    max_count = max(counts.values())
    if max_count == 1:
        return max(values)
    candidates = [value for value, count in counts.items() if count == max_count]
    return max(candidates)


__all__ = ["default_aggregation", "aggregate", "bucket_mode"]
