"""KPI v7 附加标签字典端点。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Query, Response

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
    KpiTagCreateV7,
    KpiTagPageV7,
    KpiTagPatchV7,
    KpiTagStateV7,
    KpiTagV7,
)
from app.services.auth import AuthSession
from app.services.kpi_v7 import config, repository
from app.services.kpi_v7.errors import KpiConfigError

router = build_v7_router()

_IDEMPOTENCY_KEY_PATTERN = r"^[!-~]{1,255}$"


@router.get(
    "/tags",
    response_model=KpiTagPageV7,
    operation_id="listKpiTagsV7",
)
def list_kpi_tags(
    state: KpiTagStateV7 = None,
    search: str = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiTagPageV7:
    """查询附加标签字典。"""
    items, total = repository.list_tags(
        session,
        state=state.value if state is not None else None,
        search=search,
        page=page,
        page_size=page_size,
    )
    return KpiTagPageV7(items=items, page=page, page_size=page_size, total=total)


@router.post(
    "/tags",
    response_model=KpiTagV7,
    operation_id="createKpiTagV7",
    responses=error_responses("400", "409"),
    status_code=201,
)
def create_kpi_tag(
    response: Response,
    payload: KpiTagCreateV7,
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", pattern=_IDEMPOTENCY_KEY_PATTERN),
    ] = None,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiTagV7:
    """创建附加标签；同一 Idempotency-Key 与指纹重放返回同一标签。"""
    try:
        dto, replayed = config.create_tag(
            session,
            payload,
            actor=_auth.username,
            request_id=new_request_id(),
            request_fingerprint=json_request_fingerprint(payload.model_dump(mode="json")),
            idempotency_key=idempotency_key,
        )
        session.commit()
    except KpiConfigError as exc:
        session.rollback()
        raise_config_error(exc)
    response.headers["Idempotency-Replayed"] = "true" if replayed else "false"
    return dto


@router.patch(
    "/tags/{tag_id}",
    response_model=KpiTagV7,
    operation_id="updateKpiTagV7",
    responses=error_responses("400", "404", "409"),
)
def update_kpi_tag(
    tag_id: str,
    patch: KpiTagPatchV7,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> KpiTagV7:
    """更新标签名称、说明、颜色或状态。"""
    try:
        dto = config.update_tag(
            session,
            tag_id,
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


@router.delete(
    "/tags/{tag_id}",
    operation_id="deleteKpiTagV7",
    responses=error_responses("404", "409"),
    status_code=204,
)
def delete_kpi_tag(
    tag_id: str,
    _auth: AuthSession = Depends(require_admin),
    session: DatabaseSession = Depends(get_db_session),
) -> None:
    """删除未使用的附加标签。"""
    try:
        config.delete_tag(
            session,
            tag_id,
            actor=_auth.username,
            request_id=new_request_id(),
            request_fingerprint=json_request_fingerprint({"tag_id": tag_id}),
        )
        session.commit()
    except KpiConfigError as exc:
        session.rollback()
        raise_config_error(exc)
