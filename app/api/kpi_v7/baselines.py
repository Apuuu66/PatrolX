"""KPI v7 基线只读与值编辑端点。"""

from __future__ import annotations

from fastapi import Depends, Query

from app.api.kpi_v7.dependencies import (
    DatabaseSession,
    build_v7_router,
    error_responses,
    get_db_session,
    json_request_fingerprint,
    new_request_id,
    raise_config_error,
    require_admin,
    require_viewer,
)
from app.models.kpi_v7 import (
    KpiBaselinePageV7,
    KpiBaselinePatchV7,
    KpiBaselineStateV7,
    KpiBaselineV7,
    KpiBaselineVersionPageV7,
    KpiBaselineVersionV7,
)
from app.services.auth import AuthSession
from app.services.kpi_v7 import config, repository
from app.services.kpi_v7.errors import KpiConfigError

router = build_v7_router()


@router.get(
    "/baselines",
    response_model=KpiBaselinePageV7,
    operation_id="listKpiBaselinesV7",
)
def list_kpi_baselines(
    version: str = None,
    measurement_unit_id: str = None,
    metric_definition_id: str = None,
    state: KpiBaselineStateV7 = None,
    task_id: str = None,
    compare_version: str = None,
    search: str = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiBaselinePageV7:
    """查询基线列表。"""
    items, total = repository.list_baselines(
        session,
        version=version,
        measurement_unit_id=measurement_unit_id,
        metric_definition_id=metric_definition_id,
        state=state.value if state is not None else None,
        search=search,
        page=page,
        page_size=page_size,
    )
    return KpiBaselinePageV7(items=items, page=page, page_size=page_size, total=total)


@router.get(
    "/baselines/versions",
    response_model=KpiBaselineVersionPageV7,
    operation_id="listKpiBaselineVersionsV7",
)
def list_kpi_baseline_versions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiBaselineVersionPageV7:
    """查询基线版本聚合。"""
    rows, total = repository.list_baseline_versions(session, page=page, page_size=page_size)
    items = [KpiBaselineVersionV7.model_validate(row) for row in rows]
    return KpiBaselineVersionPageV7(items=items, page=page, page_size=page_size, total=total)


@router.get(
    "/baselines/{baseline_id}",
    response_model=KpiBaselineV7,
    operation_id="getKpiBaselineV7",
    responses=error_responses("404"),
)
def get_kpi_baseline(
    baseline_id: str,
    task_id: str = None,
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiBaselineV7:
    """查询基线详情。"""
    dto = repository.get_baseline(session, baseline_id)
    if dto is None:
        raise_config_error(KpiConfigError(404, "kpi_baseline_not_found", "基线不存在"))
    return dto


@router.patch(
    "/baselines/{baseline_id}",
    response_model=KpiBaselineV7,
    operation_id="updateKpiBaselineV7",
    responses=error_responses("400", "404", "409"),
)
def update_kpi_baseline(
    baseline_id: str,
    patch: KpiBaselinePatchV7,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiBaselineV7:
    """更新基线值；传空值原子进入 no_baseline。"""
    try:
        dto = config.update_baseline(
            session,
            baseline_id,
            patch,
            actor=_auth.username,
            request_id=new_request_id(),
            request_fingerprint=json_request_fingerprint(patch.model_dump(mode="json")),
        )
        session.commit()
        return dto
    except KpiConfigError as exc:
        session.rollback()
        raise_config_error(exc)
