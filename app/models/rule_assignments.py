"""普通规则网元归属契约模型。"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _validate_network_element_types(values: list[str]) -> list[str]:
    if len(values) != len(set(values)):
        raise ValueError("network_element_types 不得重复")
    for value in values:
        if not value or len(value) > 32:
            raise ValueError("network_element_type 长度必须在 1-32 之间")
        if value in {"*", "COMMON", "PUBLIC", "GENERIC"}:
            raise ValueError("network_element_type 不得使用公共作用域")
    return values


NetworkElementType = str


RuleNetworkElementTypes = list[NetworkElementType]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RuleAssignmentState(StrEnum):
    ASSIGNED = "assigned"
    UNASSIGNED = "unassigned"


class RuleAssignmentAuditResult(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"


class RuleAssignmentAuditSource(StrEnum):
    UI = "ui"
    API = "api"
    MIGRATION = "migration"


class RuleNetworkAssignment(BaseModel):
    rule_code: str
    name: str
    category: str
    priority: int = Field(ge=1)
    rule_version: str
    description: str
    recommendation: str
    assignment_state: RuleAssignmentState
    network_element_types: RuleNetworkElementTypes
    revision: int = Field(ge=0)
    updated_at: str | None = None
    updated_by: str | None = None


class RuleNetworkAssignmentPage(BaseModel):
    global_revision: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)
    can_write: bool
    items: list[RuleNetworkAssignment]


class RuleAssignmentPatchRequest(StrictRequest):
    expected_revision: int = Field(ge=0)
    network_element_types: RuleNetworkElementTypes
    confirm_unassign: bool = False

    @model_validator(mode="after")
    def _validate_assignment(self) -> RuleAssignmentPatchRequest:
        _validate_network_element_types(self.network_element_types)
        if not self.network_element_types and not self.confirm_unassign:
            raise ValueError("清空最后归属必须显式确认")
        return self

    @property
    def valid_empty_assignment(self) -> bool:
        return bool(self.network_element_types) or self.confirm_unassign


class RuleAssignmentWriteResult(BaseModel):
    rule_code: str
    assignment_state: RuleAssignmentState
    network_element_types: RuleNetworkElementTypes
    revision: int = Field(ge=1)
    global_revision: int = Field(ge=1)
    audit_id: str
    updated_at: str
    snapshot_notice: str | None = None


class RuleAssignmentBatchItem(StrictRequest):
    rule_code: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
    )
    expected_revision: int = Field(ge=0)
    network_element_types: RuleNetworkElementTypes
    confirm_unassign: bool = False

    @model_validator(mode="after")
    def _validate_assignment(self) -> RuleAssignmentBatchItem:
        _validate_network_element_types(self.network_element_types)
        if not self.network_element_types and not self.confirm_unassign:
            raise ValueError("清空最后归属必须显式确认")
        return self


class RuleAssignmentBatchRequest(StrictRequest):
    items: list[RuleAssignmentBatchItem] = Field(min_length=1, max_length=200)


class RuleAssignmentBatchResponse(BaseModel):
    global_revision: int = Field(ge=1)
    items: list[RuleAssignmentWriteResult]
    audit_ids: list[str]


class RuleAssignmentAudit(BaseModel):
    audit_id: str
    rule_code: str
    before_network_element_types: list[str]
    after_network_element_types: list[str]
    rule_revision: int = Field(ge=0)
    global_revision: int = Field(ge=0)
    actor: str
    source: RuleAssignmentAuditSource
    result: RuleAssignmentAuditResult
    error_code: str | None = None
    idempotency_key: str | None = None
    created_at: str


class RuleAssignmentAuditPage(BaseModel):
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    items: list[RuleAssignmentAudit]
