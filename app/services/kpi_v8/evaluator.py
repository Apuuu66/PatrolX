"""KPI v8 判定评估器。

评估器只读取任务发现结果中选中的 CSV 与冻结的列/对象范围；不重建配置、
不重算派生指标。有效点必须满足 ``Reliability == Reliable`` 且 ``Cause`` 为空。
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from app.models.kpi_v8 import (
    KpiBaselineSourceV8,
    KpiDataStatusV8,
    KpiJudgmentStatusV8,
    KpiQualityV8,
    KpiSeverityV8,
    KpiThresholdSourceV8,
)
from app.services.kpi_v8.discovery import (
    DiscoveryResult,
    DiscoveryUnitResult,
    _object_identity,
    _parse_file,
    _ParsedFile,
    _row_quality,
)
from app.services.kpi_v8.resources import normalize_text_key


class MetricMatcher(StrEnum):
    """内置阈值匹配器。"""

    SUCCESS_RATE = "success_rate"
    FAILURE_COUNT = "failure_count"


class VolumeMergeStrategy(StrEnum):
    """评估文件合并策略。"""

    VOLUME_0 = "volume_0"
    ALL_VOLUMES = "all_volumes"


@dataclass(frozen=True)
class EvaluationConfig:
    """任务评估的冻结策略；发布时可进入配置快照。"""

    volume_merge_strategy: VolumeMergeStrategy = VolumeMergeStrategy.VOLUME_0


@dataclass(frozen=True)
class EvaluationThreshold:
    """阈值规则；``*`` 表示通配。"""

    matcher: MetricMatcher | str
    unit_id: str = "*"
    column_key: str = "*"
    warn_below: float | None = None
    fail_below: float | None = None
    warn_above: float | None = None
    fail_above: float | None = None
    sustained_points: int = 3
    severity: KpiSeverityV8 | str = KpiSeverityV8.WARN
    source: KpiThresholdSourceV8 | str = KpiThresholdSourceV8.PRESET


@dataclass(frozen=True)
class EvaluationBaseline:
    """评估用基线；``*`` 不适用，基线身份按单元 + 指标列 + 选择器匹配。"""

    unit_id: str
    source_column_key: str
    baseline_id: str | None = None
    object_selector: Mapping[str, str] | None = None
    source: KpiBaselineSourceV8 | str = KpiBaselineSourceV8.MANAGED


@dataclass(frozen=True)
class MetricEvaluation:
    """一个对象与一个指标列的判定结果。"""

    unit_id: str
    source_column_key: str
    metric_resource_id: str | None
    object_key: str
    object_name: str
    value: float | None
    unit: str | None
    evaluated_period: str
    data_status: KpiDataStatusV8
    judgment_status: KpiJudgmentStatusV8
    need_action: bool
    threshold_source: KpiThresholdSourceV8
    baseline_source: KpiBaselineSourceV8
    sustained_points: int
    sustained_required: int
    severity: KpiSeverityV8 | None
    quality: KpiQualityV8


@dataclass(frozen=True)
class TaskEvaluation:
    """任务评估结果集合。"""

    task_id: str
    config_version: str
    evaluation_config: EvaluationConfig
    metrics: tuple[MetricEvaluation, ...]

    @property
    def needs_attention(self) -> tuple[MetricEvaluation, ...]:
        return tuple(item for item in self.metrics if item.need_action)


_DEFAULT_THRESHOLDS = (
    EvaluationThreshold(
        matcher=MetricMatcher.SUCCESS_RATE,
        warn_below=99.9,
        fail_below=99.0,
        sustained_points=3,
        severity=KpiSeverityV8.WARN,
        source=KpiThresholdSourceV8.PRESET,
    ),
    EvaluationThreshold(
        matcher=MetricMatcher.FAILURE_COUNT,
        warn_above=5,
        fail_above=10,
        sustained_points=3,
        severity=KpiSeverityV8.WARN,
        source=KpiThresholdSourceV8.PRESET,
    ),
)


def _matcher(value: MetricMatcher | str) -> MetricMatcher:
    return value if isinstance(value, MetricMatcher) else MetricMatcher(value)


def _severity(value: KpiSeverityV8 | str) -> KpiSeverityV8:
    return value if isinstance(value, KpiSeverityV8) else KpiSeverityV8(value)


def _source(value: KpiThresholdSourceV8 | str) -> KpiThresholdSourceV8:
    return value if isinstance(value, KpiThresholdSourceV8) else KpiThresholdSourceV8(value)


def _metric_matcher(source_column_key: str) -> MetricMatcher | None:
    key = normalize_text_key(source_column_key)
    if "success_rate" in key or "成功率" in key:
        return MetricMatcher.SUCCESS_RATE
    if "failure_count" in key or "失败数" in key:
        return MetricMatcher.FAILURE_COUNT
    return None


def _resolve_baseline(
    unit: DiscoveryUnitResult,
    column_key: str,
    object_values: Mapping[str, str | None],
    baselines: Sequence[EvaluationBaseline],
) -> KpiBaselineSourceV8:
    """返回命中的基线来源；同一对象命中多条时取选择器最具体的一条。"""
    candidates: list[tuple[int, KpiBaselineSourceV8]] = []
    for baseline in baselines:
        if baseline.unit_id != unit.unit_id or baseline.source_column_key != column_key:
            continue
        selector = baseline.object_selector or {}
        normalized_selector = {normalize_text_key(key): value for key, value in selector.items() if str(key).strip()}
        if not normalized_selector:
            candidates.append((0, _baseline_source(baseline.source)))
            continue
        if all(
            object_values.get(key) is not None
            and normalize_text_key(str(object_values[key])) == normalize_text_key(value)
            for key, value in normalized_selector.items()
        ):
            candidates.append((len(normalized_selector), _baseline_source(baseline.source)))
    if not candidates:
        return KpiBaselineSourceV8.NONE
    return max(candidates, key=lambda item: item[0])[1]


def _baseline_source(value: KpiBaselineSourceV8 | str) -> KpiBaselineSourceV8:
    return value if isinstance(value, KpiBaselineSourceV8) else KpiBaselineSourceV8(value)


def _resolve_threshold(
    unit: DiscoveryUnitResult,
    column_key: str,
    matcher: MetricMatcher,
    thresholds: Sequence[EvaluationThreshold],
) -> EvaluationThreshold | None:
    candidates: list[tuple[int, EvaluationThreshold]] = []
    for threshold in thresholds:
        if _matcher(threshold.matcher) != matcher:
            continue
        if threshold.unit_id not in {"*", unit.unit_id}:
            continue
        if threshold.column_key not in {"*", column_key}:
            continue
        specificity = (threshold.unit_id == unit.unit_id) * 2 + (threshold.column_key == column_key)
        candidates.append((specificity, threshold))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def _parse_number(value: str) -> float | None:
    text = value.strip()
    if not text:
        return None
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _effective_point(row: list[str], header: list[str], source_column_key: str) -> tuple[float, str, str] | None:
    normalized = [normalize_text_key(item) for item in header]
    if source_column_key not in normalized or len(row) != len(header):
        return None
    reliability_index = next((index for index, key in enumerate(normalized) if key == "reliability"), None)
    cause_index = next((index for index, key in enumerate(normalized) if key == "cause"), None)
    if reliability_index is None or _row_quality(row, reliability_index) != "reliable":
        return None
    cause = row[cause_index].strip() if cause_index is not None and cause_index < len(row) else ""
    if cause:
        return None
    value = _parse_number(row[normalized.index(source_column_key)])
    if value is None:
        return None
    return value, row[reliability_index].strip(), cause


def _load_selected_files(root: Path, unit: DiscoveryUnitResult, config: EvaluationConfig) -> list[_ParsedFile]:
    paths = (
        unit.candidate_files
        if config.volume_merge_strategy == VolumeMergeStrategy.ALL_VOLUMES
        else unit.evaluated_files
    )
    parsed: list[_ParsedFile] = []
    for relative in paths:
        try:
            parsed.append(_parse_file(root, root / relative))
        except ValueError:
            continue
    return parsed


def _group_rows(
    unit: DiscoveryUnitResult, files: list[_ParsedFile]
) -> dict[str, tuple[dict[str, str | None], list[tuple[_ParsedFile, list[str]]]]]:
    grouped: dict[str, tuple[dict[str, str | None], list[tuple[_ParsedFile, list[str]]]]] = {}
    for parsed in files:
        if parsed.header is None:
            continue
        for row in parsed.rows:
            key, values, _ = _object_identity(unit.dimensions, row, parsed.header)
            if key not in grouped:
                grouped[key] = (values, [])
            grouped[key][1].append((parsed, row))
    return grouped


def _quality(rows: list[tuple[_ParsedFile, list[str]]]) -> KpiQualityV8:
    quality = KpiQualityV8(total_rows=0, reliable_rows=0, invalid_rows=0, missing_rows=0)
    for parsed, row in rows:
        normalized = [normalize_text_key(item) for item in parsed.header or []]
        reliability_index = next((index for index, key in enumerate(normalized) if key == "reliability"), None)
        reliability_type = _row_quality(row, reliability_index)
        cause_index = next((index for index, key in enumerate(normalized) if key == "cause"), None)
        cause_present = bool(row[cause_index].strip() if cause_index is not None and cause_index < len(row) else "")
        quality_type = "invalid" if reliability_type == "reliable" and cause_present else reliability_type
        quality = KpiQualityV8(
            total_rows=quality.total_rows + 1,
            reliable_rows=quality.reliable_rows + (quality_type == "reliable"),
            invalid_rows=quality.invalid_rows + (quality_type == "invalid"),
            missing_rows=quality.missing_rows + (quality_type == "missing"),
        )
    return quality


def _data_status(
    discovery_status: str,
    quality: KpiQualityV8,
    effective_count: int,
) -> KpiDataStatusV8:
    if discovery_status in {
        KpiDataStatusV8.UNDECIDABLE.value,
        KpiDataStatusV8.OUT_OF_EVALUATED_PERIOD.value,
        KpiDataStatusV8.CONFIG_CONFLICT.value,
    }:
        return KpiDataStatusV8(discovery_status)
    if effective_count == 0:
        return KpiDataStatusV8.NO_DATA
    if quality.invalid_rows or quality.missing_rows:
        return KpiDataStatusV8.PARTIAL_DATA
    return KpiDataStatusV8.WITH_DATA


def _aggregate(matcher: MetricMatcher, values: Sequence[float]) -> float:
    if matcher == MetricMatcher.SUCCESS_RATE:
        return min(values)
    if matcher == MetricMatcher.FAILURE_COUNT:
        return math.fsum(values)
    return values[-1]


def _sustained_crossings(
    rows: list[tuple[_ParsedFile, list[str]]],
    source_column_key: str,
    threshold: EvaluationThreshold,
) -> tuple[int, bool, bool]:
    longest = 0
    current = 0
    crossed_warn = False
    crossed_fail = False
    for parsed, row in rows:
        if parsed.header is None:
            current = 0
            continue
        point = _effective_point(row, parsed.header, source_column_key)
        if point is None:
            current = 0
            continue
        value = point[0]
        warn = threshold.warn_below is not None and value < threshold.warn_below
        warn = warn or (threshold.warn_above is not None and value > threshold.warn_above)
        fail = threshold.fail_below is not None and value < threshold.fail_below
        fail = fail or (threshold.fail_above is not None and value > threshold.fail_above)
        if warn:
            crossed_warn = True
        if fail:
            crossed_fail = True
        if warn or fail:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest, crossed_warn, crossed_fail


def _evaluate_column(
    unit: DiscoveryUnitResult,
    column: Mapping[str, object],
    objects: Sequence[tuple[str, dict[str, str | None]]],
    rows_by_object: Mapping[str, list[tuple[_ParsedFile, list[str]]]],
    thresholds: Sequence[EvaluationThreshold],
    baselines: Sequence[EvaluationBaseline],
    ignored: set[str],
) -> list[MetricEvaluation]:
    source_column_key = str(column["source_column_key"])
    if normalize_text_key(source_column_key) in ignored:
        return []
    matcher = _metric_matcher(source_column_key)
    threshold = _resolve_threshold(unit, source_column_key, matcher, thresholds) if matcher is not None else None
    results: list[MetricEvaluation] = []
    match_state = str(column["match_state"])
    for object_key, values in objects:
        rows = rows_by_object.get(object_key, [])
        quality = _quality(rows)
        effective = [
            point
            for parsed, row in rows
            if parsed.header is not None
            for point in [_effective_point(row, parsed.header, source_column_key)]
            if point is not None
        ]
        data_status = _data_status(str(column["data_status"]), quality, len(effective))
        value = _aggregate(matcher, [point[0] for point in effective]) if effective and matcher is not None else None
        if match_state == "conflict":
            data_status = KpiDataStatusV8.CONFIG_CONFLICT
            judgment_status = KpiJudgmentStatusV8.NOT_EVALUATED
            need_action = False
            threshold_source = KpiThresholdSourceV8.NONE
            sustained_points = 0
            sustained_required = 1
            severity = None
            baseline_source = _resolve_baseline(unit, source_column_key, values, baselines)
        elif (
            threshold is None
            or not effective
            or data_status
            in {
                KpiDataStatusV8.NO_DATA,
                KpiDataStatusV8.UNDECIDABLE,
                KpiDataStatusV8.OUT_OF_EVALUATED_PERIOD,
                KpiDataStatusV8.CONFIG_CONFLICT,
            }
        ):
            judgment_status = KpiJudgmentStatusV8.NOT_EVALUATED
            need_action = False
            threshold_source = (
                _source(threshold.source)
                if threshold is not None and threshold.source != KpiThresholdSourceV8.NONE
                else KpiThresholdSourceV8.NONE
            )
            sustained_points = 0
            sustained_required = threshold.sustained_points if threshold is not None else 1
            severity = _severity(threshold.severity) if threshold is not None else None
            baseline_source = _resolve_baseline(unit, source_column_key, values, baselines)
        else:
            baseline_source = _resolve_baseline(unit, source_column_key, values, baselines)
            longest, crossed_warn, crossed_fail = _sustained_crossings(rows, source_column_key, threshold)
            sustained_points = longest
            sustained_required = threshold.sustained_points
            threshold_source = _source(threshold.source)
            severity = _severity(threshold.severity)
            satisfied = longest >= sustained_required and (crossed_warn or crossed_fail)
            failed = (
                satisfied and crossed_fail and (threshold.fail_below is not None or threshold.fail_above is not None)
            )
            if failed:
                judgment_status = KpiJudgmentStatusV8.FAIL
            elif satisfied and crossed_warn:
                judgment_status = (
                    KpiJudgmentStatusV8.FAIL if severity == KpiSeverityV8.FAIL else KpiJudgmentStatusV8.WARN
                )
            else:
                judgment_status = KpiJudgmentStatusV8.PASS
            need_action = judgment_status != KpiJudgmentStatusV8.PASS
        results.append(
            MetricEvaluation(
                unit_id=unit.unit_id,
                source_column_key=source_column_key,
                metric_resource_id=column.get("matched_metric_resource_id"),  # type: ignore[arg-type]
                object_key=object_key,
                object_name=",".join(value or "缺失" for _, value in sorted(values.items())) or "全部维度缺失",
                value=value,
                unit=column.get("display_unit"),  # type: ignore[arg-type]
                evaluated_period=unit.evaluated_period or "unknown",
                data_status=data_status,
                judgment_status=judgment_status,
                need_action=need_action,
                threshold_source=threshold_source,
                baseline_source=baseline_source,
                sustained_points=sustained_points,
                sustained_required=sustained_required,
                severity=severity,
                quality=quality,
            )
        )
    return results


def evaluate_task(
    root: Path | str,
    discovery: DiscoveryResult,
    *,
    thresholds: Sequence[EvaluationThreshold] | None = None,
    baselines: Sequence[EvaluationBaseline] | None = None,
    ignored_columns: Mapping[str, Iterable[str]] | None = None,
    evaluation_config: EvaluationConfig | None = None,
) -> TaskEvaluation:
    """评估任务发现结果，输出逐列 × 逐对象结果。"""
    root_path = Path(root).resolve()
    config = evaluation_config or EvaluationConfig()
    ignored = {
        unit_id: {normalize_text_key(column) for column in columns}
        for unit_id, columns in (ignored_columns or {}).items()
    }
    rules = tuple(thresholds) if thresholds is not None else _DEFAULT_THRESHOLDS
    baseline_rules = tuple(baselines) if baselines is not None else ()
    metrics: list[MetricEvaluation] = []
    for unit in discovery.units.values():
        files = _load_selected_files(root_path, unit, config)
        grouped = _group_rows(unit, files)
        objects = sorted(grouped.items(), key=lambda item: item[0])
        objects_with_values = [(key, values) for key, (values, _rows) in objects]
        for column in unit.columns:
            column_payload = {
                "source_column_key": column.source_column_key,
                "match_state": column.match_state,
                "data_status": column.data_status,
                "matched_metric_resource_id": column.matched_metric_resource_id,
                "display_unit": column.display_unit,
            }
            metrics.extend(
                _evaluate_column(
                    unit,
                    column_payload,
                    objects_with_values,
                    {key: rows for key, (_values, rows) in objects},
                    rules,
                    baseline_rules,
                    ignored.get(unit.unit_id, set()),
                )
            )
    return TaskEvaluation(
        task_id=discovery.task_id,
        config_version=discovery.config_version,
        evaluation_config=config,
        metrics=tuple(metrics),
    )
