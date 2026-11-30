"""KPI v7 任务结果只读端点。

只负责鉴权、参数边界与错误映射；summary/metrics 的读取、投影和状态判定全部
委托 ``app.services.kpi_v7.query`` 的冻结接口，不在 API 层读取任务结果文件。
"""

from __future__ import annotations

from fastapi import Depends, Query

from app.api.kpi_v7.dependencies import build_v7_router, error_responses, raise_config_error, require_viewer
from app.core.config import settings
from app.models.kpi_v7 import (
    KpiAttentionGroupV7,
    KpiMetricResultPageV7,
    KpiPrimaryBehaviorV7,
    KpiResultStatusV7,
    KpiResultViewV7Enum,
    KpiTaskSummaryV7,
)
from app.services.auth import AuthSession
from app.services.kpi_v7 import query
from app.services.kpi_v7.errors import KpiConfigError

router = build_v7_router()


@router.get(
    "/tasks/{task_id}/summary",
    response_model=KpiTaskSummaryV7,
    operation_id="getKpiTaskSummaryV7",
    responses=error_responses("404", "409", "410", "424", "500"),
)
def get_kpi_task_summary(
    task_id: str,
    generation_id: str = None,
    _auth: AuthSession = Depends(require_viewer),
) -> KpiTaskSummaryV7:
    """读取任务 KPI 摘要。"""
    try:
        return query.get_task_summary(settings.output / task_id, task_id, generation_id=generation_id)
    except KpiConfigError as exc:
        raise_config_error(exc)


@router.get(
    "/tasks/{task_id}/metrics",
    response_model=KpiMetricResultPageV7,
    operation_id="listKpiTaskMetricsV7",
    responses=error_responses("404", "409", "410", "424", "500"),
)
def list_kpi_task_metrics(
    task_id: str,
    generation_id: str = None,
    view: KpiResultViewV7Enum = KpiResultViewV7Enum.ALL,
    search: str = None,
    measurement_unit_id: str = None,
    primary_behavior: KpiPrimaryBehaviorV7 = None,
    tag_ids: list[str] = Query(default=None),
    attention_group: KpiAttentionGroupV7 = None,
    status: KpiResultStatusV7 = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
) -> KpiMetricResultPageV7:
    """按冻结 view 分页读取任务 KPI 指标结果。"""
    filters: dict[str, object] = {}
    if search is not None:
        filters["search"] = search
    if measurement_unit_id is not None:
        filters["measurement_unit_id"] = measurement_unit_id
    if primary_behavior is not None:
        filters["primary_behavior"] = primary_behavior.value
    if tag_ids is not None:
        filters["tag_ids"] = tag_ids
    if attention_group is not None:
        filters["attention_group"] = attention_group.value
    if status is not None:
        filters["status"] = status.value
    try:
        return query.list_metric_results(
            settings.output / task_id,
            task_id,
            generation_id=generation_id,
            view=view.value,
            page=page,
            page_size=page_size,
            **filters,
        )
    except KpiConfigError as exc:
        raise_config_error(exc)
