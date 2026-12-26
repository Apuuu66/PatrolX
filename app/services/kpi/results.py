"""KPI 任务结果只读服务。

结果 API 只消费 ``kpi/`` 与 KPI prepare 冻结产物；时间线 / 趋势额外重读任务解压现场。
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from app.core.config import settings
from app.models.kpi import (
    FileOutcome,
    KpiError,
    KpiErrorCode,
    KpiMetricResult,
    KpiPage,
    KpiTaskSnapshot,
    KpiTaskSummary,
    KpiTimelineResponse,
    KpiTrendResponse,
    KpiUnitFile,
    KpiUnitMetricPage,
    KpiUnitResult,
    KpiUnitSnapshot,
    MetricStatus,
    TrendAggregation,
    TrendGranularity,
)
from app.services.kpi.formats import load_formats
from app.services.kpi.reader import read_unit_rows
from app.services.kpi.result_lock import task_result_lock
from app.services.kpi.series import build_timeline, build_trend
from app.services.kpi.series_cache import cache_path, load_cached, result_version, write_cached
from app.services.kpi.window import select_window
from app.services.task_db import task_exists

_ModelT = TypeVar("_ModelT")

_RESULTS_DIR_NAME = "kpi/results"
_SUMMARY_FILE_NAME = "kpi/summary.json"
_SNAPSHOT_FILE_NAME = "kpi.measurement_units/snapshot.json"

_STATUS_RANK = {
    MetricStatus.FAIL: 0,
    MetricStatus.WARN: 1,
    MetricStatus.UNRELIABLE: 2,
    MetricStatus.NO_DATA: 3,
    MetricStatus.NOT_JUDGED: 4,
    MetricStatus.PASS: 5,
}


def _task_root(task_id: str) -> Path:
    """返回并校验任务目录；路径穿越按任务不存在处理。"""
    output = settings.output.resolve()
    root = (output / task_id).resolve(strict=False)
    if root.parent != output:
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    return root


def _load_model(path: Path, model: type[_ModelT], *, task_id: str) -> _ModelT:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KpiError(KpiErrorCode.TASK_DATA_PURGED, "任务数据已清理", status_code=410) from exc
    except Exception as exc:
        raise KpiError(
            KpiErrorCode.TASK_DATA_PURGED,
            "任务数据已清理",
            status_code=410,
            detail={"path": str(path)},
        ) from exc


def _require_task_data(task_id: str) -> tuple[Path, KpiTaskSummary, KpiTaskSnapshot]:
    """读取共享锁下的 summary 与 snapshot；任一缺失视为 KPI 派生数据已清理。"""
    root = _task_root(task_id)
    try:
        with task_result_lock(root, exclusive=False):
            summary_path = root / _SUMMARY_FILE_NAME
            snapshot_path = root / "prepared" / _SNAPSHOT_FILE_NAME
            if not summary_path.is_file() or not snapshot_path.is_file():
                raise KpiError(KpiErrorCode.TASK_DATA_PURGED, "任务数据已清理", status_code=410)
            summary = _load_model(summary_path, KpiTaskSummary, task_id=task_id)
            snapshot = _load_model(snapshot_path, KpiTaskSnapshot, task_id=task_id)
            if summary.rule_version != snapshot.rule_version:
                raise KpiError(
                    KpiErrorCode.RESULT_OUTDATED,
                    "KPI 结果由旧版规则生成，请重跑 KPI 巡检",
                    status_code=409,
                )
            return root, summary, snapshot
    except KpiError as exc:
        if exc.code in {KpiErrorCode.TASK_DATA_PURGED, KpiErrorCode.RESULT_OUTDATED}:
            raise
        if task_exists(task_id):
            raise KpiError(KpiErrorCode.TASK_DATA_PURGED, "任务数据已清理", status_code=410) from exc
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404) from exc


def load_task_result(task_id: str) -> KpiTaskSummary:
    """返回 KPI 结果首屏。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    _root, summary, _snapshot = _require_task_data(task_id)
    return summary


def _snapshot_unit(snapshot: KpiTaskSnapshot, unit_code: str) -> KpiUnitSnapshot:
    unit = next((item for item in snapshot.units if item.unit_code == unit_code), None)
    if unit is None:
        raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "测量单元不存在", status_code=404)
    return unit


def load_unit_result(task_id: str, unit_code: str) -> KpiUnitResult:
    """加载单元完整结果；供结果 API 组装指标分页。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    root, _summary, snapshot = _require_task_data(task_id)
    _snapshot_unit(snapshot, unit_code)
    return _load_model(root / _RESULTS_DIR_NAME / f"{unit_code}.json", KpiUnitResult, task_id=task_id)


def load_unit_metrics(
    task_id: str,
    unit_code: str,
    *,
    keyword: str | None = None,
    tag_id: str | None = None,
    status: MetricStatus | None = None,
    judged: bool | None = None,
    page: int = 1,
    page_size: int = 50,
) -> KpiUnitMetricPage:
    """按标签、关键字、状态与判定类型分页返回单元指标。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    root, _summary, snapshot = _require_task_data(task_id)
    _snapshot_unit(snapshot, unit_code)
    result = _load_model(root / _RESULTS_DIR_NAME / f"{unit_code}.json", KpiUnitResult, task_id=task_id)

    needle = keyword.strip().casefold() if keyword else ""
    items: list[KpiMetricResult] = []
    for metric in result.metrics:
        if status is not None and metric.status is not status:
            continue
        if judged is True and metric.threshold is None:
            continue
        if judged is False and metric.threshold is not None:
            continue
        if (
            needle
            and needle not in " ".join([metric.column_name, metric.display_name, metric.name_zh or ""]).casefold()
        ):
            continue
        if tag_id is not None and tag_id not in {tag.tag_id for tag in metric.tags}:
            continue
        items.append(metric)
    items.sort(key=lambda item: (_STATUS_RANK[item.status], item.display_name.casefold()))
    offset = (page - 1) * page_size
    return KpiUnitMetricPage(
        unit_code=result.unit_code,
        revision=result.revision,
        period_minutes=result.period_minutes,
        status=result.status,
        window_start=result.window_start,
        window_end=result.window_end,
        ignored_metrics=result.ignored_metrics,
        items=items[offset : offset + page_size],
        page=page,
        page_size=page_size,
        total=len(items),
    )


def _ensure_unit_sources(task_dir: Path, unit: KpiUnitSnapshot) -> None:
    """时间线 / 趋势必须能访问任务解压现场。"""
    for path in unit.files:
        source = task_dir / path
        if not source.is_file():
            raise KpiError(
                KpiErrorCode.SOURCE_UNAVAILABLE,
                "KPI 源文件不可用",
                status_code=409,
                detail={"path": path},
            )


def load_timeline(task_id: str, unit_code: str) -> KpiTimelineResponse:
    """返回单元采样时间线；优先读取版本化缓存。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    root, summary, snapshot = _require_task_data(task_id)
    unit = _snapshot_unit(snapshot, unit_code)
    _ensure_unit_sources(root, unit)
    version = result_version(summary.rule_version, summary.generated_at.isoformat())
    path = cache_path(root, unit.unit_code, "timeline", "unit")
    cached = load_cached(path, version, KpiTimelineResponse)
    if cached is not None:
        return cached

    formats = load_formats(None).resolve(snapshot.network_element_type)
    all_rows, _invalid = read_unit_rows(root, unit, formats=formats)
    response = build_timeline(
        all_rows,
        select_window(all_rows, unit.period_minutes),
        [metric for metric in unit.metrics if not metric.ignored],
        unit_code=unit.unit_code,
    )
    write_cached(path, version, response)
    return response


def load_trend(
    task_id: str,
    unit_code: str,
    metric_id: str,
    *,
    aggregation: TrendAggregation | None = None,
    granularity: TrendGranularity = TrendGranularity.HOUR,
) -> KpiTrendResponse:
    """返回指标趋势；非法组合和缺失指标按契约报错。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    root, summary, snapshot = _require_task_data(task_id)
    unit = _snapshot_unit(snapshot, unit_code)
    if unit.period_minutes >= 60 and granularity is TrendGranularity.HOUR:
        raise KpiError(
            KpiErrorCode.TREND_PARAM_INVALID,
            "周期不小于 60 分钟时只能使用原始周期粒度",
            status_code=400,
        )
    metric = next((item for item in unit.metrics if item.metric_id == metric_id), None)
    if metric is None or metric.ignored:
        raise KpiError(KpiErrorCode.METRIC_NOT_FOUND, "测量指标不存在或已忽略", status_code=404)
    _ensure_unit_sources(root, unit)
    cache_key = f"{metric_id}|{aggregation.value if aggregation else ''}|{granularity.value}"
    version = result_version(summary.rule_version, summary.generated_at.isoformat())
    path = cache_path(root, unit.unit_code, "trend", cache_key)
    cached = load_cached(path, version, KpiTrendResponse)
    if cached is not None:
        return cached

    formats = load_formats(None).resolve(snapshot.network_element_type)
    all_rows, _invalid = read_unit_rows(root, unit, formats=formats)
    response = build_trend(
        all_rows,
        select_window(all_rows, unit.period_minutes),
        metric,
        aggregation=aggregation,
        granularity=granularity,
        unit_code=unit.unit_code,
        active_metrics=[item for item in unit.metrics if not item.ignored],
    )
    write_cached(path, version, response)
    return response


def load_file_results(
    task_id: str,
    *,
    outcome: FileOutcome | None = None,
    page: int = 1,
    page_size: int = 10,
) -> KpiPage[KpiUnitFile]:
    """返回快照冻结的文件归属明细。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    _root, _summary, snapshot = _require_task_data(task_id)
    files = [file for file in snapshot.files if outcome is None or file.outcome is outcome]
    offset = (page - 1) * page_size
    return KpiPage[KpiUnitFile](
        items=files[offset : offset + page_size],
        page=page,
        page_size=page_size,
        total=len(files),
    )
