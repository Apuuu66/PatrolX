"""KPI v7 配置端点：测量单元、对象、指标定义与测量绑定。

只负责鉴权、参数边界、事务提交与错误映射；revision、审计和幂等语义
全部委托 ``app.services.kpi_v7.config`` 与 ``repository``。
"""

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
    KpiBindingStateV7,
    KpiLifecycleStateV7,
    KpiMeasurementBindingPageV7,
    KpiMeasurementBindingPatchV7,
    KpiMeasurementBindingV7,
    KpiMeasurementObjectPageV7,
    KpiMeasurementUnitPageV7,
    KpiMeasurementUnitPatchV7,
    KpiMeasurementUnitV7,
    KpiMetricDefinitionPageV7,
    KpiMetricDefinitionPatchV7,
    KpiMetricDefinitionV7,
    KpiPrimaryBehaviorV7,
    MeasurementUnitTypeV7,
)
from app.services.auth import AuthSession
from app.services.kpi_v7 import config, repository
from app.services.kpi_v7.errors import KpiConfigError

router = build_v7_router()


def _page(page: int, page_size: int) -> dict[str, int]:
    return {"page": page, "page_size": page_size}


@router.get(
    "/measurement-units",
    response_model=KpiMeasurementUnitPageV7,
    operation_id="listKpiMeasurementUnitsV7",
)
def list_kpi_measurement_units(
    search: str = None,
    measurement_unit_type: MeasurementUnitTypeV7 = None,
    inspection_enabled: bool = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementUnitPageV7:
    """查询测量单元。"""
    items, total = repository.list_units(
        session,
        search=search,
        measurement_unit_type=measurement_unit_type.value if measurement_unit_type is not None else None,
        inspection_enabled=inspection_enabled,
        page=page,
        page_size=page_size,
    )
    return KpiMeasurementUnitPageV7(items=items, total=total, **_page(page, page_size))


@router.get(
    "/measurement-units/{measurement_unit_id}",
    response_model=KpiMeasurementUnitV7,
    operation_id="getKpiMeasurementUnitV7",
    responses=error_responses("404"),
)
def get_kpi_measurement_unit(
    measurement_unit_id: str,
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementUnitV7:
    """查询测量单元详情。"""
    dto = repository.get_unit(session, measurement_unit_id)
    if dto is None:
        raise_config_error(KpiConfigError(404, "kpi_measurement_unit_not_found", "测量单元不存在"))
    return dto


@router.patch(
    "/measurement-units/{measurement_unit_id}",
    response_model=KpiMeasurementUnitV7,
    operation_id="updateKpiMeasurementUnitV7",
    responses=error_responses("400", "404", "409"),
)
def update_kpi_measurement_unit(
    measurement_unit_id: str,
    patch: KpiMeasurementUnitPatchV7,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementUnitV7:
    """更新测量单元名称或巡检开关。"""
    try:
        dto = config.update_measurement_unit(
            session,
            measurement_unit_id,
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


@router.get(
    "/measurement-units/{measurement_unit_id}/objects",
    response_model=KpiMeasurementObjectPageV7,
    operation_id="listKpiMeasurementObjectsV7",
    responses=error_responses("404"),
)
def list_kpi_measurement_objects(
    measurement_unit_id: str,
    search: str = None,
    lifecycle_state: KpiLifecycleStateV7 = None,
    tag_id: str = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementObjectPageV7:
    """查询测量单元对象。"""
    if repository.get_unit(session, measurement_unit_id) is None:
        raise_config_error(KpiConfigError(404, "kpi_measurement_unit_not_found", "测量单元不存在"))
    items, total = repository.list_objects(
        session,
        measurement_unit_id,
        search=search,
        lifecycle_state=lifecycle_state.value if lifecycle_state is not None else None,
        tag_id=tag_id,
        page=page,
        page_size=page_size,
    )
    return KpiMeasurementObjectPageV7(items=items, total=total, **_page(page, page_size))


@router.get(
    "/metrics",
    response_model=KpiMetricDefinitionPageV7,
    operation_id="listKpiMetricDefinitionsV7",
)
def list_kpi_metric_definitions(
    search: str = None,
    measurement_unit_id: str = None,
    primary_behavior: KpiPrimaryBehaviorV7 = None,
    tag_ids: list[str] = Query(default=None),
    lifecycle_state: KpiLifecycleStateV7 = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMetricDefinitionPageV7:
    """查询指标定义。"""
    items, total = repository.list_metrics(
        session,
        search=search,
        measurement_unit_id=measurement_unit_id,
        primary_behavior=primary_behavior.value if primary_behavior is not None else None,
        tag_ids=tag_ids,
        lifecycle_state=lifecycle_state.value if lifecycle_state is not None else None,
        page=page,
        page_size=page_size,
    )
    return KpiMetricDefinitionPageV7(items=items, total=total, **_page(page, page_size))


@router.get(
    "/metrics/{metric_definition_id}",
    response_model=KpiMetricDefinitionV7,
    operation_id="getKpiMetricDefinitionV7",
    responses=error_responses("404"),
)
def get_kpi_metric_definition(
    metric_definition_id: str,
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMetricDefinitionV7:
    """查询指标定义详情。"""
    dto = repository.get_metric(session, metric_definition_id)
    if dto is None:
        raise_config_error(KpiConfigError(404, "kpi_metric_not_found", "指标定义不存在"))
    return dto


@router.patch(
    "/metrics/{metric_definition_id}",
    response_model=KpiMetricDefinitionV7,
    operation_id="updateKpiMetricDefinitionV7",
    responses=error_responses("400", "404", "409"),
)
def update_kpi_metric_definition(
    metric_definition_id: str,
    patch: KpiMetricDefinitionPatchV7,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMetricDefinitionV7:
    """更新指标定义主行为、附加标签或生命周期。"""
    try:
        dto = config.update_metric_definition(
            session,
            metric_definition_id,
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


@router.get(
    "/measurement-bindings",
    response_model=KpiMeasurementBindingPageV7,
    operation_id="listKpiMeasurementBindingsV7",
)
def list_kpi_measurement_bindings(
    measurement_unit_id: str = None,
    object_key: str = None,
    metric_definition_id: str = None,
    state: KpiBindingStateV7 = None,
    search: str = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementBindingPageV7:
    """查询测量绑定。"""
    items, total = repository.list_bindings(
        session,
        measurement_unit_id=measurement_unit_id,
        object_key=object_key,
        metric_definition_id=metric_definition_id,
        state=state.value if state is not None else None,
        search=search,
        page=page,
        page_size=page_size,
    )
    return KpiMeasurementBindingPageV7(items=items, total=total, **_page(page, page_size))


@router.get(
    "/measurement-bindings/{binding_id}",
    response_model=KpiMeasurementBindingV7,
    operation_id="getKpiMeasurementBindingV7",
    responses=error_responses("404"),
)
def get_kpi_measurement_binding(
    binding_id: str,
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementBindingV7:
    """查询测量绑定详情。"""
    dto = repository.get_binding(session, binding_id)
    if dto is None:
        raise_config_error(KpiConfigError(404, "kpi_binding_not_found", "测量绑定不存在"))
    return dto


@router.patch(
    "/measurement-bindings/{binding_id}",
    response_model=KpiMeasurementBindingV7,
    operation_id="resolveKpiMeasurementBindingV7",
    responses=error_responses("400", "404", "409"),
)
def resolve_kpi_measurement_binding(
    binding_id: str,
    patch: KpiMeasurementBindingPatchV7,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiMeasurementBindingV7:
    """确认或忽略测量绑定。"""
    try:
        dto = config.resolve_binding(
            session,
            binding_id,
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
