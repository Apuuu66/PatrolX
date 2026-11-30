"""KPI v7 配置审计只读端点。"""

from __future__ import annotations

from datetime import datetime

from fastapi import Depends, Query
from sqlalchemy.orm import Session

from app.api.kpi_v7.dependencies import build_v7_router, get_db_session, require_viewer
from app.models.kpi_v7 import (
    KpiAuditActionV7,
    KpiAuditEntityTypeV7,
    KpiAuditPageV7,
)
from app.services.auth import AuthSession
from app.services.kpi_v7 import repository

router = build_v7_router()


@router.get(
    "/audits",
    response_model=KpiAuditPageV7,
    operation_id="listKpiAuditsV7",
)
def list_kpi_audits(
    entity_type: KpiAuditEntityTypeV7 = None,
    entity_id: str = None,
    action: KpiAuditActionV7 = None,
    actor: str = None,
    from_at: datetime = None,
    to_at: datetime = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _auth: AuthSession = Depends(require_viewer),
    session: Session = Depends(get_db_session),
) -> KpiAuditPageV7:
    """分页查询追加写配置审计。"""
    items, total = repository.list_audits(
        session,
        entity_type=entity_type.value if entity_type is not None else None,
        entity_id=entity_id,
        action=action.value if action is not None else None,
        actor=actor,
        from_at=from_at,
        to_at=to_at,
        page=page,
        page_size=page_size,
    )
    return KpiAuditPageV7(items=items, page=page, page_size=page_size, total=total)
