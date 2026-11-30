"""普通规则网元归属 v2 API。

T019A 将四个 operation 从 ``/api/v6/kpi/rule-network-assignments`` 迁移到
``/api/v2/rule-network-assignments``。本模块只承载 HTTP 契约层，复用既有服务与
四张规则归属资产表，不读取任何 v7 KPI DTO 或配置快照。
"""

from __future__ import annotations

from typing import NoReturn

from fastapi import APIRouter, Depends, Query
from fastapi import Path as PathParam

from app.api.errors import AppError
from app.models import kpi_v6 as schemas
from app.services import rule_network_assignments
from app.services.auth import AuthSession, get_current_user

router = APIRouter(prefix="/rule-network-assignments", tags=["RuleNetworkAssignment"])

_NETWORK_ELEMENT_TYPE_PATTERN = r"^[A-Z][A-Z0-9_]*$"
_RULE_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"


def _raise_rule_assignment_error(
    exc: rule_network_assignments.RuleAssignmentError,
) -> NoReturn:
    """将规则网元归属业务错误映射为统一 API 错误。"""
    raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc


@router.get(
    "",
    response_model=schemas.KpiRuleNetworkAssignmentPageV6,
    operation_id="listRuleNetworkAssignmentsV2",
)
def list_rule_network_assignments_v2(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    network_element_type: str | None = Query(
        default=None,
        min_length=1,
        max_length=32,
        pattern=_NETWORK_ELEMENT_TYPE_PATTERN,
    ),
    assignment_state: schemas.KpiRuleAssignmentState | None = Query(default=None),
    search: str | None = Query(default=None, max_length=256),
    _auth: AuthSession = Depends(get_current_user),
) -> schemas.KpiRuleNetworkAssignmentPageV6:
    try:
        return rule_network_assignments.list_rule_assignments(
            page=page,
            page_size=page_size,
            network_element_type=network_element_type,
            assignment_state=assignment_state,
            search=search,
            actor=_auth,
        )
    except rule_network_assignments.RuleAssignmentError as exc:
        _raise_rule_assignment_error(exc)


@router.post(
    "/batch",
    response_model=schemas.KpiRuleAssignmentBatchResponseV6,
    operation_id="batchUpdateRuleNetworkAssignmentsV2",
)
def batch_update_rule_network_assignments_v2(
    body: schemas.KpiRuleAssignmentBatchRequestV6,
    _auth: AuthSession = Depends(get_current_user),
) -> schemas.KpiRuleAssignmentBatchResponseV6:
    try:
        return rule_network_assignments.batch_update_rule_assignments(
            body,
            actor=_auth,
        )
    except rule_network_assignments.RuleAssignmentError as exc:
        _raise_rule_assignment_error(exc)


@router.get(
    "/audits",
    response_model=schemas.KpiRuleAssignmentAuditPageV6,
    operation_id="listRuleNetworkAssignmentAuditsV2",
)
def list_rule_network_assignment_audits_v2(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    rule_code: str | None = Query(default=None, min_length=1, max_length=128),
    network_element_type: str | None = Query(
        default=None,
        min_length=1,
        max_length=32,
        pattern=_NETWORK_ELEMENT_TYPE_PATTERN,
    ),
    result: schemas.KpiRuleAssignmentAuditResult | None = Query(default=None),
    source: schemas.KpiRuleAssignmentAuditSource | None = Query(default=None),
    _auth: AuthSession = Depends(get_current_user),
) -> schemas.KpiRuleAssignmentAuditPageV6:
    try:
        return rule_network_assignments.list_rule_assignment_audits(
            page=page,
            page_size=page_size,
            rule_code=rule_code,
            network_element_type=network_element_type,
            result=result,
            source=source,
        )
    except rule_network_assignments.RuleAssignmentError as exc:
        _raise_rule_assignment_error(exc)


@router.patch(
    "/{rule_code}",
    response_model=schemas.KpiRuleAssignmentWriteResultV6,
    operation_id="updateRuleNetworkAssignmentV2",
)
def update_rule_network_assignment_v2(
    body: schemas.KpiRuleAssignmentPatchRequestV6,
    rule_code: str = PathParam(..., min_length=1, max_length=128, pattern=_RULE_CODE_PATTERN),
    _auth: AuthSession = Depends(get_current_user),
) -> schemas.KpiRuleAssignmentWriteResultV6:
    try:
        return rule_network_assignments.update_rule_assignment(
            rule_code,
            body,
            actor=_auth,
        )
    except rule_network_assignments.RuleAssignmentError as exc:
        _raise_rule_assignment_error(exc)
