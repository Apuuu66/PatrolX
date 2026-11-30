"""KPI v7 单证据端点。

只负责鉴权、路径参数与错误映射；单证据定位、读取预算、对象边界和不可用
语义全部委托 ``app.services.kpi_v7.query`` 的冻结接口，不在 API 层读取文件。
"""

from __future__ import annotations

from fastapi import Depends, Query

from app.api.kpi_v7.dependencies import build_v7_router, error_responses, raise_config_error, require_viewer
from app.core.config import settings
from app.models.kpi_v7 import KpiMetricEvidenceV7
from app.services.auth import AuthSession
from app.services.kpi_v7 import query
from app.services.kpi_v7.errors import KpiConfigError

router = build_v7_router()


@router.get(
    "/tasks/{task_id}/metrics/{metric_result_id}/evidence",
    response_model=KpiMetricEvidenceV7,
    operation_id="getKpiMetricEvidenceV7",
    responses=error_responses("404", "409", "410", "424", "500"),
)
def get_kpi_metric_evidence(
    task_id: str,
    metric_result_id: str,
    generation_id: str = Query(default=None),
    _auth: AuthSession = Depends(require_viewer),
) -> KpiMetricEvidenceV7:
    """读取单个指标证据。"""
    try:
        return query.get_metric_evidence(
            settings.output / task_id,
            task_id,
            metric_result_id,
            generation_id=generation_id,
        )
    except KpiConfigError as exc:
        raise_config_error(exc)
