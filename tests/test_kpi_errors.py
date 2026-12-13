"""KPI 046 统一错误契约测试。"""

from __future__ import annotations

from app.api.kpi import to_app_error
from app.models.kpi import KpiError, KpiErrorCode


def test_kpi_error_maps_to_unified_api_error() -> None:
    exc = KpiError(
        KpiErrorCode.CANDIDATE_STATE_INVALID,
        "候选状态不允许恢复",
        status_code=409,
        detail={"name_norm": "pod metric unit"},
    )
    result = to_app_error(exc)
    assert result.code == "KPI_CANDIDATE_STATE_INVALID"
    assert result.status_code == 409
    assert result.detail == {"name_norm": "pod metric unit"}
