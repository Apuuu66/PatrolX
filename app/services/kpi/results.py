"""KPI 任务结果只读服务。

结果 API 只消费 ``kpi/`` 与 KPI prepare 冻结产物；不重新解析任务包、不写业务数据。
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from sqlalchemy import select

from app.core.config import settings
from app.models.db import KpiMetricTag, session_factory
from app.models.kpi import (
    FileOutcome,
    KpiError,
    KpiErrorCode,
    KpiObjectResult,
    KpiPage,
    KpiTaskSnapshot,
    KpiTaskSummary,
    KpiUnitFile,
    KpiUnitResult,
    KpiUnitResultPage,
    MetricStatus,
)
from app.services.kpi.result_lock import task_result_lock
from app.services.task_db import task_exists

_ModelT = TypeVar("_ModelT")

_RESULTS_DIR_NAME = "kpi/results"
_SUMMARY_FILE_NAME = "kpi/summary.json"
_SNAPSHOT_FILE_NAME = "kpi.measurement_units/snapshot.json"


def _task_root(task_id: str) -> Path:
    """返回并校验任务目录；路径穿越按任务不存在处理。"""
    output = settings.output.resolve()
    root = (output / task_id).resolve(strict=False)
    if root.parent != output:
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    return root


def _load_model(
    path: Path,
    model: type[_ModelT],
    *,
    task_id: str,
) -> _ModelT:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KpiError(
            KpiErrorCode.TASK_DATA_PURGED,
            "任务数据已清理",
            status_code=410,
        ) from exc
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
            return root, summary, snapshot
    except KpiError as exc:
        if exc.code == KpiErrorCode.TASK_DATA_PURGED:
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


def load_unit_result(
    task_id: str,
    unit_code: str,
    *,
    keyword: str | None = None,
    tag_id: str | None = None,
    status: MetricStatus | None = None,
    page: int = 1,
    page_size: int = 10,
) -> KpiUnitResultPage:
    """按标签、关键字与对象状态分页返回单元结果。"""
    if not task_exists(task_id):
        raise KpiError("TASK_NOT_FOUND", "任务不存在", status_code=404)
    root, _summary, snapshot = _require_task_data(task_id)
    snapshot_unit = next((unit for unit in snapshot.units if unit.unit_code == unit_code), None)
    if snapshot_unit is None:
        raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "测量单元不存在", status_code=404)

    result_path = root / _RESULTS_DIR_NAME / f"{unit_code}.json"
    result = _load_model(result_path, KpiUnitResult, task_id=task_id)

    metric_tags: dict[str, set[str]] = {}
    if tag_id is not None:
        with session_factory() as session:
            rows = session.execute(select(KpiMetricTag.metric_id, KpiMetricTag.tag_id)).all()
        metric_tags = {
            metric_id: {row_tag_id for row_metric_id, row_tag_id in rows if row_metric_id == metric_id}
            for metric_id, _row_tag_id in rows
        }

    needle = keyword.strip().lower() if keyword else ""
    objects: list[KpiObjectResult] = []
    for object_result in result.objects:
        if status is not None and object_result.status is not status:
            continue
        if needle:
            haystack = " ".join([object_result.object_key, *object_result.dimensions]).lower()
            if needle not in haystack:
                continue
        if tag_id is not None:
            visible = any(tag_id in metric_tags.get(metric.metric_id, set()) for metric in object_result.metrics)
            if not visible:
                continue
        objects.append(object_result)

    offset = (page - 1) * page_size
    return KpiUnitResultPage(
        unit_code=result.unit_code,
        revision=result.revision,
        period_minutes=result.period_minutes,
        status=result.status,
        items=objects[offset : offset + page_size],
        page=page,
        page_size=page_size,
        total=len(objects),
    )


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
