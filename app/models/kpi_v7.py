"""KPI v7 契约模型。

字段、枚举和约束与 ``docs/api/openapi.yaml`` 的 v7 部分严格对齐；本模块只声明
DTO 与输入/输出校验，不承载任务执行或结果读取实现。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# 通用类型与枚举
# ---------------------------------------------------------------------------

NonEmptyStr = Annotated[str, Field(min_length=1)]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ColorHexOrNull = Annotated[str | None, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class MeasurementUnitTypeV7(StrEnum):
    POD_METRIC_UNIT = "pod_metric_unit"
    CONTAINER_METRIC_UNIT = "container_metric_unit"
    CALL_SESSION_API = "call_session_api_statistics"


class KpiPrimaryBehaviorV7(StrEnum):
    DISPLAY_ONLY = "display_only"
    SUCCESS_RATE = "success_rate"
    FAILURE_COUNT = "failure_count"
    CPU_GUARD = "cpu_guard"
    MEMORY_GUARD = "memory_guard"


class KpiUnitCodeV7(StrEnum):
    PERCENT = "percent"
    COUNT = "count"
    BYTES = "bytes"
    MILLICORES = "millicores"
    UNKNOWN = "unknown"


class KpiLifecycleStateV7(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    CONFLICT = "conflict"
    IGNORED = "ignored"


class KpiBindingStateV7(StrEnum):
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    CONFLICT = "conflict"
    IGNORED = "ignored"


class KpiTagStateV7(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


class KpiBaselineStateV7(StrEnum):
    NO_BASELINE = "no_baseline"
    ACTIVE = "active"


class KpiBaselineStatusV7(StrEnum):
    CONFIGURED = "configured"
    MISSING = "missing"
    NOT_APPLICABLE = "not_applicable"


class KpiSourceV7(StrEnum):
    SYSTEM = "system"
    PRESET = "preset"
    IMPORT = "import"
    DISCOVERED = "discovered"
    MANUAL = "manual"


class KpiResultStateV7(StrEnum):
    READY = "ready"
    PARTIAL = "partial"
    EMPTY = "empty"
    UNJUDGEABLE = "unjudgeable"


class KpiStateReasonV7(StrEnum):
    NO_MATCHING_FILES = "no_matching_files"
    NO_EFFECTIVE_POINTS = "no_effective_points"
    NO_VALID_START_TIME = "no_valid_start_time"
    NO_CONFIRMED_BINDINGS = "no_confirmed_bindings"
    PARTIAL_SOURCE_ERRORS = "partial_source_errors"
    CONFIGURATION_CONFLICT = "configuration_conflict"


class KpiMeasurementUnitRunStatusV7(StrEnum):
    READY = "ready"
    EMPTY = "empty"
    SKIPPED = "skipped"
    UNJUDGEABLE = "unjudgeable"
    CONFIGURATION_CONFLICT = "configuration_conflict"
    DATA_ERROR = "data_error"


class KpiResultStatusV7(StrEnum):
    ATTENTION = "attention"
    NORMAL = "normal"
    OBSERVE = "observe"
    NO_BASELINE = "no_baseline"
    UNJUDGEABLE = "unjudgeable"
    DATA_ERROR = "data_error"


class KpiResultViewV7Enum(StrEnum):
    NEEDS_ATTENTION = "needs_attention"
    TEAM_FOCUS = "team_focus"
    ALL = "all"


class KpiAttentionGroupV7(StrEnum):
    CPU_BASELINE = "cpu_baseline"
    SUCCESS_RATE = "success_rate"
    FAILURE_COUNT = "failure_count"
    DATA_ERROR = "data_error"
    UNJUDGEABLE = "unjudgeable"
    CONFIG_REQUIRED = "config_required"


class KpiAggregationV7(StrEnum):
    MAX = "max"
    MIN = "min"
    SUM = "sum"
    LATEST = "latest"


class KpiEvidenceEmptyStateV7(StrEnum):
    NO_POINTS = "no_points"


class KpiEvidenceUnavailableReasonV7(StrEnum):
    FILE_MISSING = "file_missing"
    FILE_CORRUPT = "file_corrupt"
    SCHEMA_INVALID = "schema_invalid"
    READ_FAILED = "read_failed"


class KpiAuditEntityTypeV7(StrEnum):
    MEASUREMENT_UNIT = "measurement_unit"
    OBJECT = "object"
    METRIC_DEFINITION = "metric_definition"
    BINDING = "binding"
    TAG = "tag"
    METRIC_TAG = "metric_tag"
    BASELINE = "baseline"
    IMPORT = "import"


class KpiAuditActionV7(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    IMPORT = "import"
    CONFIRM = "confirm"
    IGNORE = "ignore"
    RESOLVE_CONFLICT = "resolve_conflict"
    VALUE_CHANGE = "value_change"


class KpiAuditSourceV7(StrEnum):
    API = "api"
    IMPORT = "import"
    SYSTEM = "system"


class KpiImportErrorCodeV7(StrEnum):
    INVALID_UTF8 = "invalid_utf8"
    INVALID_CSV = "invalid_csv"
    INVALID_HEADER = "invalid_header"
    SCHEMA_INVALID = "schema_invalid"
    ROW_INVALID = "row_invalid"
    UNKNOWN_PRIMARY_BEHAVIOR = "unknown_primary_behavior"
    UNKNOWN_TAG = "unknown_tag"
    RESOURCE_CONFLICT = "resource_conflict"
    RESOURCE_BUDGET_EXCEEDED = "resource_budget_exceeded"


class KpiImportFailureKindV7(StrEnum):
    INVALID = "invalid"
    CONFLICT = "conflict"
    TOO_LARGE = "too_large"


class KpiV7Model(BaseModel):
    """v7 DTO 公共配置：禁止额外字段，字符串先裁剪空白。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _validate_color(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) != 7 or value[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in value[1:]):
        raise ValueError("color 仅允许 null 或 #RRGGBB")
    return value


# ---------------------------------------------------------------------------
# 通用分页与标签引用
# ---------------------------------------------------------------------------


class KpiTagRefV7(KpiV7Model):
    tag_id: NonEmptyStr
    code: NonEmptyStr
    name: NonEmptyStr
    color: ColorHexOrNull = None

    @field_validator("color")
    @classmethod
    def _color(cls, value: str | None) -> str | None:
        return _validate_color(value)


class KpiPageV7(KpiV7Model):
    items: list[dict[str, object]]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


class KpiMeasurementUnitRefV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------


class KpiImportCountsV7(KpiV7Model):
    total_rows: int = Field(ge=0)
    created_definitions: int = Field(ge=0)
    unchanged_definitions: int = Field(ge=0)
    created_tag_assignments: int = Field(ge=0)
    conflicts: int = Field(ge=0)
    ignored: int = Field(ge=0)


class KpiImportErrorV7(KpiV7Model):
    row_number: int | None = Field(default=None, ge=1)
    column: str | None = None
    code: KpiImportErrorCodeV7
    message: NonEmptyStr


class KpiImportResultV7(KpiV7Model):
    import_id: NonEmptyStr
    filename: NonEmptyStr
    sha256: Sha256Hex
    schema_version: NonEmptyStr
    status: Literal["succeeded"] = "succeeded"
    counts: KpiImportCountsV7
    errors: list[KpiImportErrorV7] = Field(default_factory=list)
    created_at: NonEmptyStr
    completed_at: NonEmptyStr


class KpiImportFailureDetailV7(KpiV7Model):
    failure_kind: KpiImportFailureKindV7
    filename: NonEmptyStr
    error_limit: int = Field(ge=1, le=1000)
    truncated: bool
    errors: list[KpiImportErrorV7] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 测量单元与对象
# ---------------------------------------------------------------------------


class KpiMeasurementUnitV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    inspection_enabled: bool
    metric_binding_count: int = Field(ge=0)
    pending_binding_count: int = Field(ge=0)
    conflict_binding_count: int = Field(ge=0)
    revision: int = Field(ge=0)
    created_at: NonEmptyStr
    updated_at: NonEmptyStr


class KpiMeasurementUnitPatchV7(KpiV7Model):
    expected_revision: int = Field(ge=0)
    name_zh: NonEmptyStr | None = None
    name_en: NonEmptyStr | None = None
    inspection_enabled: bool | None = None
    change_reason: str | None = None


class KpiMeasurementObjectV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    object_key: NonEmptyStr
    display_name: NonEmptyStr
    binding_count: int = Field(ge=0)
    metric_count: int = Field(ge=0)
    additional_tags: list[KpiTagRefV7]
    lifecycle_state: KpiLifecycleStateV7
    latest_seen_at: str | None = None
    origin_task_id: str | None = None
    origin_file: str | None = None


class KpiMeasurementUnitPageV7(KpiV7Model):
    items: list[KpiMeasurementUnitV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


class KpiMeasurementObjectPageV7(KpiV7Model):
    items: list[KpiMeasurementObjectV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 指标定义
# ---------------------------------------------------------------------------


class KpiMetricMeasurementUnitUsageV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    binding_count: int = Field(ge=0)


class KpiMetricDefinitionV7(KpiV7Model):
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    unit_code: KpiUnitCodeV7
    display_unit: str | None = None
    primary_behavior: KpiPrimaryBehaviorV7
    primary_behavior_label: NonEmptyStr
    additional_tags: list[KpiTagRefV7]
    lifecycle_state: KpiLifecycleStateV7
    source: KpiSourceV7
    binding_count: int = Field(ge=0)
    measurement_units: list[KpiMetricMeasurementUnitUsageV7]
    origin_task_id: str | None = None
    origin_file: str | None = None
    revision: int = Field(ge=0)
    created_at: NonEmptyStr
    updated_at: NonEmptyStr


class KpiMetricDefinitionPatchV7(KpiV7Model):
    expected_revision: int = Field(ge=0)
    name_zh: NonEmptyStr | None = None
    name_en: NonEmptyStr | None = None
    unit_code: KpiUnitCodeV7 | None = None
    display_unit: str | None = None
    primary_behavior: KpiPrimaryBehaviorV7 | None = None
    tag_ids: list[NonEmptyStr] | None = None
    lifecycle_state: Literal["confirmed", "ignored"] | None = None
    change_reason: str | None = None


class KpiMetricDefinitionPageV7(KpiV7Model):
    items: list[KpiMetricDefinitionV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 测量绑定
# ---------------------------------------------------------------------------


class KpiMeasurementBindingCreateV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    object_key: NonEmptyStr
    metric_definition_id: NonEmptyStr
    source_column: NonEmptyStr
    source_column_key: NonEmptyStr
    source_path_patterns: list[str]
    source: KpiSourceV7
    origin_task_id: str | None = None
    origin_file: str | None = None
    latest_seen_at: str | None = None


class KpiMeasurementBindingV7(KpiV7Model):
    binding_id: NonEmptyStr
    measurement_unit_id: NonEmptyStr
    measurement_unit_name: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    object_key: NonEmptyStr
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    metric_name_zh: NonEmptyStr
    source_column: NonEmptyStr
    source_column_key: NonEmptyStr
    source_path_patterns: list[str]
    unit_code: KpiUnitCodeV7
    display_unit: str | None = None
    state: KpiBindingStateV7
    source: KpiSourceV7
    origin_task_id: str | None = None
    origin_file: str | None = None
    latest_seen_at: str | None = None
    diagnostic: str | None = None
    revision: int = Field(ge=0)
    created_at: NonEmptyStr
    updated_at: NonEmptyStr


class KpiMeasurementBindingPatchV7(KpiV7Model):
    expected_revision: int = Field(ge=0)
    state: Literal["confirmed", "ignored"]
    change_reason: NonEmptyStr


class KpiMeasurementBindingPageV7(KpiV7Model):
    items: list[KpiMeasurementBindingV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 标签
# ---------------------------------------------------------------------------


class KpiTagV7(KpiV7Model):
    tag_id: NonEmptyStr
    code: NonEmptyStr
    name: NonEmptyStr
    description: str | None = None
    color: str | None = None
    state: KpiTagStateV7
    sort_order: int
    usage_count: int = Field(ge=0)
    revision: int = Field(ge=0)
    created_at: NonEmptyStr
    updated_at: NonEmptyStr

    @field_validator("color")
    @classmethod
    def _color(cls, value: str | None) -> str | None:
        return _validate_color(value)


class KpiTagCreateV7(KpiV7Model):
    name: NonEmptyStr
    description: str | None = None
    color: str | None = None
    state: KpiTagStateV7 = KpiTagStateV7.ACTIVE
    sort_order: int = 0

    @field_validator("color")
    @classmethod
    def _color(cls, value: str | None) -> str | None:
        return _validate_color(value)


class KpiTagPatchV7(KpiV7Model):
    expected_revision: int = Field(ge=0)
    name: NonEmptyStr | None = None
    description: str | None = None
    color: str | None = None
    state: KpiTagStateV7 | None = None
    sort_order: int | None = None
    change_reason: str | None = None

    @field_validator("color")
    @classmethod
    def _color(cls, value: str | None) -> str | None:
        return _validate_color(value)

    @model_validator(mode="after")
    def _state_requires_reason(self) -> KpiTagPatchV7:
        if self.state is not None and not (self.change_reason or "").strip():
            raise ValueError("state 变更必须提供 change_reason")
        return self


class KpiTagPageV7(KpiV7Model):
    items: list[KpiTagV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 基线
# ---------------------------------------------------------------------------


class KpiBaselineTaskContextV7(KpiV7Model):
    task_id: NonEmptyStr
    task_max_value: float | None = None
    assessment: KpiResultStatusV7
    frozen_at: str | None = None


class KpiBaselineComparisonV7(KpiV7Model):
    compare_version: NonEmptyStr
    compare_baseline_value: float | None = None
    delta: float | None = None
    compare_state: NonEmptyStr


class KpiBaselineV7(KpiV7Model):
    baseline_id: NonEmptyStr
    version: NonEmptyStr
    measurement_unit_id: NonEmptyStr
    measurement_unit_name: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    object_key: NonEmptyStr
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    metric_name_zh: NonEmptyStr
    primary_behavior: Literal[KpiPrimaryBehaviorV7.CPU_GUARD] = KpiPrimaryBehaviorV7.CPU_GUARD
    baseline_value: float | None = Field(default=None, ge=0, le=100)
    unit_code: Literal[KpiUnitCodeV7.PERCENT] = KpiUnitCodeV7.PERCENT
    display_unit: NonEmptyStr = "%"
    state: KpiBaselineStateV7
    source: KpiSourceV7
    first_seen_task_id: str | None = None
    first_seen_at: str | None = None
    last_edited_by: str | None = None
    last_edited_at: str | None = None
    revision: int = Field(ge=0)
    task_context: KpiBaselineTaskContextV7 | None = None
    comparison: KpiBaselineComparisonV7 | None = None
    created_at: NonEmptyStr
    updated_at: NonEmptyStr

    @model_validator(mode="after")
    def _state_value_consistency(self) -> KpiBaselineV7:
        if self.state == KpiBaselineStateV7.NO_BASELINE and self.baseline_value is not None:
            raise ValueError("no_baseline 基线值必须为空")
        if self.state == KpiBaselineStateV7.ACTIVE and self.baseline_value is None:
            raise ValueError("active 基线必须有值")
        return self


class KpiBaselinePatchV7(KpiV7Model):
    expected_revision: int = Field(ge=0)
    baseline_value: float | None = Field(default=None, ge=0, le=100)
    change_reason: NonEmptyStr


class KpiBaselineVersionV7(KpiV7Model):
    version: NonEmptyStr
    baseline_count: int = Field(ge=0)
    no_baseline_count: int = Field(ge=0)
    latest_updated_at: NonEmptyStr


class KpiBaselinePageV7(KpiV7Model):
    items: list[KpiBaselineV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


class KpiBaselineVersionPageV7(KpiV7Model):
    items: list[KpiBaselineVersionV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------


class KpiMeasurementUnitAuditSnapshotV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    inspection_enabled: bool
    revision: int = Field(ge=0)


class KpiObjectAuditSnapshotV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    object_key: NonEmptyStr
    display_name: NonEmptyStr
    source: KpiSourceV7
    origin_task_id: str | None = None
    origin_file: str | None = None
    last_seen_at: str | None = None
    revision: int = Field(ge=0)


class KpiMetricDefinitionAuditSnapshotV7(KpiV7Model):
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    unit_code: KpiUnitCodeV7
    display_unit: str | None = None
    primary_behavior: KpiPrimaryBehaviorV7
    lifecycle_state: KpiLifecycleStateV7
    source: KpiSourceV7
    revision: int = Field(ge=0)


class KpiMeasurementBindingAuditSnapshotV7(KpiV7Model):
    binding_id: NonEmptyStr
    measurement_unit_id: NonEmptyStr
    object_key: NonEmptyStr
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    metric_name_zh: NonEmptyStr
    state: KpiBindingStateV7
    source: KpiSourceV7
    unit_code: KpiUnitCodeV7
    display_unit: str | None = None
    revision: int = Field(ge=0)


class KpiTagAuditSnapshotV7(KpiV7Model):
    tag_id: NonEmptyStr
    code: NonEmptyStr
    name: NonEmptyStr
    description: str | None = None
    color: str | None = None
    state: KpiTagStateV7
    sort_order: int
    revision: int = Field(ge=0)


class KpiMetricTagAuditSnapshotV7(KpiV7Model):
    metric_definition_id: NonEmptyStr
    tag_id: NonEmptyStr
    source: KpiSourceV7
    assigned_by: str | None = None
    assigned_at: str | None = None


class KpiBaselineAuditSnapshotV7(KpiV7Model):
    baseline_id: NonEmptyStr
    version: NonEmptyStr
    measurement_unit_id: NonEmptyStr
    object_key: NonEmptyStr
    metric_definition_id: NonEmptyStr
    baseline_value: float | None = None
    unit_code: Literal[KpiUnitCodeV7.PERCENT] = KpiUnitCodeV7.PERCENT
    display_unit: NonEmptyStr = "%"
    state: KpiBaselineStateV7
    revision: int = Field(ge=0)


class KpiImportAuditSnapshotV7(KpiV7Model):
    import_id: NonEmptyStr
    filename: NonEmptyStr
    sha256: Sha256Hex
    schema_version: NonEmptyStr
    status: Literal["succeeded"] = "succeeded"
    counts: KpiImportCountsV7
    completed_at: NonEmptyStr


KpiAuditEntitySnapshotV7 = (
    KpiMeasurementUnitAuditSnapshotV7
    | KpiObjectAuditSnapshotV7
    | KpiMetricDefinitionAuditSnapshotV7
    | KpiMeasurementBindingAuditSnapshotV7
    | KpiTagAuditSnapshotV7
    | KpiMetricTagAuditSnapshotV7
    | KpiBaselineAuditSnapshotV7
    | KpiImportAuditSnapshotV7
)

KpiAuditResponseSnapshotV7 = (
    KpiMeasurementUnitV7
    | KpiMetricDefinitionV7
    | KpiMeasurementBindingV7
    | KpiTagV7
    | KpiBaselineV7
    | KpiImportResultV7
    | None
)


class KpiAuditEventV7(KpiV7Model):
    audit_id: NonEmptyStr
    entity_type: KpiAuditEntityTypeV7
    entity_id: NonEmptyStr
    action: KpiAuditActionV7
    actor: NonEmptyStr
    source: KpiAuditSourceV7
    request_id: NonEmptyStr
    before: KpiAuditEntitySnapshotV7 | None = None
    after: KpiAuditEntitySnapshotV7 | None = None
    idempotency_operation: NonEmptyStr
    idempotency_key: str | None = None
    request_fingerprint: Sha256Hex
    response_status: int | None = None
    response_snapshot: KpiAuditResponseSnapshotV7 | None = None
    change_reason: str | None = None
    created_at: NonEmptyStr


class KpiAuditPageV7(KpiV7Model):
    items: list[KpiAuditEventV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 任务结果
# ---------------------------------------------------------------------------


class KpiTaskContextV7(KpiV7Model):
    province: str | None = None
    operator: str | None = None
    product: str | None = None
    version: NonEmptyStr


class KpiWindowV7(KpiV7Model):
    anchor_date: NonEmptyStr
    start_at: NonEmptyStr
    end_at: NonEmptyStr
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"


class KpiTaskMeasurementUnitSourceFileV7(KpiV7Model):
    source_file_id: NonEmptyStr
    relative_path: NonEmptyStr
    size_bytes: int = Field(ge=0)
    sha256: Sha256Hex


class KpiTaskMeasurementUnitSelectionV7(KpiV7Model):
    volume: Literal[0] = 0
    period_minutes: Literal[5, 15, 30, 60] | None = None
    source_files: list[KpiTaskMeasurementUnitSourceFileV7]


class KpiTaskMeasurementUnitSummaryV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    measurement_unit_name: NonEmptyStr
    measurement_unit_name_en: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    status: KpiMeasurementUnitRunStatusV7
    status_reason: KpiStateReasonV7 | None = None
    window: KpiWindowV7
    selection: KpiTaskMeasurementUnitSelectionV7
    metric_results_total: int = Field(ge=0)
    needs_attention_total: int = Field(ge=0)


class KpiSummaryCountsV7(KpiV7Model):
    measurement_units_total: int = Field(ge=0)
    measurement_units_ready: int = Field(ge=0)
    measurement_units_empty: int = Field(ge=0)
    measurement_units_skipped: int = Field(ge=0)
    measurement_units_unjudgeable: int = Field(ge=0)
    measurement_units_configuration_conflict: int = Field(ge=0)
    measurement_units_data_error: int = Field(ge=0)
    metric_results_total: int = Field(ge=0)
    needs_attention_total: int = Field(ge=0)
    team_focus_total: int = Field(ge=0)
    all_metrics_total: int = Field(ge=0)
    data_error_total: int = Field(ge=0)
    unjudgeable_total: int = Field(ge=0)
    no_baseline_total: int = Field(ge=0)
    evidence_available_total: int = Field(ge=0)


class KpiPrimaryBehaviorCountsV7(KpiV7Model):
    display_only: int = Field(ge=0)
    success_rate: int = Field(ge=0)
    failure_count: int = Field(ge=0)
    cpu_guard: int = Field(ge=0)
    memory_guard: int = Field(ge=0)


class KpiResultIndexShardV7(KpiV7Model):
    path: NonEmptyStr
    shard_kind: Literal["view"]
    size_bytes: int = Field(ge=0)
    sha256: Sha256Hex
    entry_count: int = Field(ge=0)
    ordinal_start: int = Field(ge=0)
    ordinal_end: int = Field(ge=0)


class KpiResultViewV7(KpiV7Model):
    total: int = Field(ge=0)
    index_shards: list[KpiResultIndexShardV7]


class KpiTaskSummaryV7(KpiV7Model):
    task_id: NonEmptyStr
    result_contract_version: Literal["v7"] = "v7"
    rule_version: Literal["7.0.1"] = "7.0.1"
    generation_id: NonEmptyStr
    published_at: NonEmptyStr
    result_state: KpiResultStateV7
    state_reason: KpiStateReasonV7 | None = None
    task_context: KpiTaskContextV7
    counts: KpiSummaryCountsV7
    primary_behavior_counts: KpiPrimaryBehaviorCountsV7
    units: list[KpiTaskMeasurementUnitSummaryV7]


class KpiMetricResultObjectV7(KpiV7Model):
    object_key: NonEmptyStr
    display_name: NonEmptyStr


class KpiMetricResultMetricV7(KpiV7Model):
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    unit_code: KpiUnitCodeV7
    display_unit: str | None = None
    source_column: NonEmptyStr


class KpiMetricResultTodayV7(KpiV7Model):
    date: NonEmptyStr | None = None
    value: float | None = None
    aggregation: KpiAggregationV7
    daily_unit_code: KpiUnitCodeV7
    point_count: int = Field(ge=0)


class KpiMetricResultTrendPointV7(KpiV7Model):
    date: NonEmptyStr
    value: float | None = None
    aggregation: KpiAggregationV7
    point_count: int = Field(ge=0)


class KpiMetricResultBaselineV7(KpiV7Model):
    status: KpiBaselineStatusV7
    value: float | None = None
    frozen_at: str | None = None


class KpiMetricResultDataQualityV7(KpiV7Model):
    input_point_count: int = Field(ge=0)
    effective_point_count: int = Field(ge=0)
    invalid_time_count: int = Field(ge=0)
    not_reliable_count: int = Field(ge=0)
    nonempty_cause_count: int = Field(ge=0)
    invalid_value_count: int = Field(ge=0)


class KpiMetricResultEvidenceV7(KpiV7Model):
    available: bool
    evidence_id: NonEmptyStr
    unavailable_reason: KpiEvidenceUnavailableReasonV7 | None = None


class KpiMetricResultV7(KpiV7Model):
    metric_result_id: NonEmptyStr
    measurement_unit_id: NonEmptyStr
    object: KpiMetricResultObjectV7
    metric: KpiMetricResultMetricV7
    primary_behavior: KpiPrimaryBehaviorV7
    primary_behavior_label: NonEmptyStr
    additional_tags: list[KpiTagRefV7]
    is_team_focus: bool
    status: KpiResultStatusV7
    status_reason: str | None = None
    status_detail: str | None = None
    today: KpiMetricResultTodayV7
    trend: list[KpiMetricResultTrendPointV7]
    baseline: KpiMetricResultBaselineV7
    data_quality: KpiMetricResultDataQualityV7
    evidence: KpiMetricResultEvidenceV7


class KpiResultConfigSnapshotRefV7(KpiV7Model):
    path: NonEmptyStr
    size_bytes: int = Field(ge=0)
    sha256: Sha256Hex


class KpiResultMeasurementUnitV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    measurement_unit_name: NonEmptyStr
    measurement_unit_name_en: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7
    status: KpiMeasurementUnitRunStatusV7
    status_reason: KpiStateReasonV7 | None
    window: KpiWindowV7
    selection: KpiTaskMeasurementUnitSelectionV7


class KpiResultCountsV7(KpiV7Model):
    metric_results_total: int = Field(ge=0)
    needs_attention_total: int = Field(ge=0)
    team_focus_total: int = Field(ge=0)
    all_metrics_total: int = Field(ge=0)
    evidence_files_total: int = Field(ge=0)


class KpiResultViewsV7(KpiV7Model):
    needs_attention: KpiResultViewV7
    team_focus: KpiResultViewV7
    all: KpiResultViewV7


class KpiResultLookupShardRefV7(KpiV7Model):
    path: NonEmptyStr
    shard_kind: Literal["lookup"]
    size_bytes: int = Field(ge=0)
    sha256: Sha256Hex
    entry_count: int = Field(ge=0)


class KpiResultLookupPartitionV7(KpiV7Model):
    partition: int = Field(ge=0, le=7)
    index_shard: KpiResultLookupShardRefV7


class KpiResultLookupV7(KpiV7Model):
    algorithm: NonEmptyStr
    partition_count: Literal[8]
    partitions: list[KpiResultLookupPartitionV7]


class KpiResultRowShardRefV7(KpiV7Model):
    path: NonEmptyStr
    size_bytes: int = Field(ge=0)
    sha256: Sha256Hex
    row_start: int = Field(ge=0)
    row_count: int = Field(ge=0)


class KpiResultShardTotalsV7(KpiV7Model):
    row_count: int = Field(ge=0)
    row_shard_count: int = Field(ge=0)
    index_shard_count: int = Field(ge=0)
    shard_file_count: int = Field(ge=0)
    shard_size_bytes: int = Field(ge=0)
    max_shard_size_bytes: int = Field(ge=0)
    max_row_shard_rows: int = Field(ge=0)


class KpiMetricResultPageV7(KpiV7Model):
    schema_version: NonEmptyStr
    task_id: NonEmptyStr
    generation_id: NonEmptyStr
    generated_at: NonEmptyStr
    result_state: KpiResultStateV7
    state_reason: KpiStateReasonV7 | None = None
    config_snapshot: KpiResultConfigSnapshotRefV7
    measurement_units: list[KpiResultMeasurementUnitV7]
    counts: KpiResultCountsV7
    primary_behavior_counts: KpiPrimaryBehaviorCountsV7
    views: KpiResultViewsV7
    lookup: KpiResultLookupV7
    result_shards: list[KpiResultRowShardRefV7]
    shard_totals: KpiResultShardTotalsV7
    items: list[KpiMetricResultV7]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    total: int = Field(ge=0)
    view: KpiResultViewV7Enum
    view_total: int = Field(ge=0)


# ---------------------------------------------------------------------------
# 证据
# ---------------------------------------------------------------------------


class KpiEvidenceMeasurementUnitV7(KpiV7Model):
    measurement_unit_id: NonEmptyStr
    name_zh: NonEmptyStr
    measurement_unit_type: MeasurementUnitTypeV7


class KpiEvidenceObjectV7(KpiV7Model):
    object_key: NonEmptyStr
    display_name: NonEmptyStr


class KpiEvidenceMetricV7(KpiV7Model):
    metric_definition_id: NonEmptyStr
    metric_id: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    unit_code: KpiUnitCodeV7
    display_unit: str | None = None
    primary_behavior: KpiPrimaryBehaviorV7
    source_column: NonEmptyStr
    additional_tags: list[KpiTagRefV7]


class KpiEvidenceWindowV7(KpiV7Model):
    start_at: NonEmptyStr
    end_at: NonEmptyStr
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"


class KpiEvidenceSourceFileV7(KpiV7Model):
    source_file_id: NonEmptyStr
    relative_path: NonEmptyStr
    size_bytes: int = Field(ge=0)
    sha256: Sha256Hex


class KpiEvidenceSelectionV7(KpiV7Model):
    volume: Literal[0] = 0
    period_minutes: Literal[5, 15, 30, 60] | None = None
    source_files: list[KpiEvidenceSourceFileV7]


class KpiEvidenceBaselineV7(KpiV7Model):
    status: KpiBaselineStatusV7
    value_percent: float | None = None
    frozen_at: str | None = None


class KpiEvidenceSummaryV7(KpiV7Model):
    input_point_count: int = Field(ge=0)
    point_count: int = Field(ge=0)
    effective_point_count: int = Field(ge=0)
    invalid_time_count: int = Field(ge=0)
    not_reliable_count: int = Field(ge=0)
    nonempty_cause_count: int = Field(ge=0)
    invalid_value_count: int = Field(ge=0)


class KpiEvidenceDayV7(KpiV7Model):
    date: NonEmptyStr
    value: float | None = None
    aggregation: KpiAggregationV7
    point_count: int = Field(ge=0)


class KpiEvidencePointV7(KpiV7Model):
    object_key: NonEmptyStr
    measured_at: NonEmptyStr
    star_at: NonEmptyStr
    end_at: NonEmptyStr
    value: float
    reliability: NonEmptyStr
    cause: str = ""
    included_in_calculation: bool
    exclusion_reason: Literal["not_reliable", "nonempty_cause"] | None = None
    source_file_id: NonEmptyStr
    source_line: int = Field(ge=1)


class KpiEvidenceSourceV7(KpiV7Model):
    source_file_id: NonEmptyStr
    relative_path: NonEmptyStr
    period_minutes: Literal[5, 15, 30, 60]
    volume: Literal[0] = 0
    row_count: int = Field(ge=0)


class KpiEvidenceDataErrorV7(KpiV7Model):
    source_file_id: NonEmptyStr
    source_line: int = Field(ge=1)
    code: NonEmptyStr
    message: NonEmptyStr


class KpiMetricEvidenceV7(KpiV7Model):
    schema_version: NonEmptyStr
    task_id: NonEmptyStr
    generation_id: NonEmptyStr
    evidence_id: NonEmptyStr
    result_id: NonEmptyStr
    measurement_unit: KpiEvidenceMeasurementUnitV7
    object: KpiEvidenceObjectV7
    metric: KpiEvidenceMetricV7
    window: KpiEvidenceWindowV7
    selection: KpiEvidenceSelectionV7
    baseline: KpiEvidenceBaselineV7
    summary: KpiEvidenceSummaryV7
    daily_summary: list[KpiEvidenceDayV7]
    points: list[KpiEvidencePointV7]
    empty_state: KpiEvidenceEmptyStateV7 | None = None
    sources: list[KpiEvidenceSourceV7]
    data_errors: list[KpiEvidenceDataErrorV7]


# ---------------------------------------------------------------------------
# worker → 父进程 bundle 引用
# ---------------------------------------------------------------------------


class KpiUnitBundleRef(KpiV7Model):
    """worker 向父进程传递的唯一大数据引用。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    prepared_relative_path: NonEmptyStr
    bundle_schema: Literal["patrolx.kpi.unit-bundle/1"] = Field(
        default="patrolx.kpi.unit-bundle/1",
        alias="schema",
    )
    size: int = Field(ge=1, le=1_073_741_824)
    sha256: Sha256Hex
    row_count: int = Field(ge=0, le=10_000_000)

    @field_validator("prepared_relative_path")
    @classmethod
    def _validate_relative_path(cls, value: str) -> str:
        candidate = unquote(value)
        if "\x00" in candidate or "\\" in candidate:
            raise ValueError("prepared_relative_path 不得包含 NUL 或反斜杠")
        if candidate.startswith("/") or (len(candidate) > 1 and candidate[1] == ":"):
            raise ValueError("prepared_relative_path 必须是相对路径")
        parts = candidate.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("prepared_relative_path 不得包含空片段、. 或 ..")
        if len(parts) < 3 or parts[0] != "prepared" or not parts[1]:
            raise ValueError("prepared_relative_path 必须位于 prepared/<owner_code>/ 下")
        if len(candidate) > 1024:
            raise ValueError("prepared_relative_path 过长")
        return candidate


__all__ = [
    "ColorHexOrNull",
    "KpiAuditActionV7",
    "KpiAuditEntitySnapshotV7",
    "KpiAuditEntityTypeV7",
    "KpiAuditEventV7",
    "KpiAuditPageV7",
    "KpiAuditResponseSnapshotV7",
    "KpiAuditSourceV7",
    "KpiAggregationV7",
    "KpiAttentionGroupV7",
    "KpiBaselineAuditSnapshotV7",
    "KpiBaselineComparisonV7",
    "KpiBaselinePageV7",
    "KpiBaselinePatchV7",
    "KpiBaselineStateV7",
    "KpiBaselineStatusV7",
    "KpiBaselineTaskContextV7",
    "KpiBaselineV7",
    "KpiBaselineVersionPageV7",
    "KpiBaselineVersionV7",
    "KpiBindingStateV7",
    "KpiEvidenceBaselineV7",
    "KpiEvidenceDataErrorV7",
    "KpiEvidenceDayV7",
    "KpiEvidenceEmptyStateV7",
    "KpiEvidenceMeasurementUnitV7",
    "KpiEvidenceMetricV7",
    "KpiEvidenceObjectV7",
    "KpiEvidencePointV7",
    "KpiEvidenceSelectionV7",
    "KpiEvidenceSourceFileV7",
    "KpiEvidenceSourceV7",
    "KpiEvidenceSummaryV7",
    "KpiEvidenceUnavailableReasonV7",
    "KpiEvidenceWindowV7",
    "KpiImportAuditSnapshotV7",
    "KpiImportCountsV7",
    "KpiImportErrorV7",
    "KpiImportErrorCodeV7",
    "KpiImportFailureDetailV7",
    "KpiImportFailureKindV7",
    "KpiImportResultV7",
    "KpiLifecycleStateV7",
    "KpiMeasurementBindingAuditSnapshotV7",
    "KpiMeasurementBindingCreateV7",
    "KpiMeasurementBindingPageV7",
    "KpiMeasurementBindingPatchV7",
    "KpiMeasurementBindingV7",
    "KpiMeasurementObjectPageV7",
    "KpiMeasurementObjectV7",
    "KpiMeasurementUnitAuditSnapshotV7",
    "KpiMeasurementUnitPageV7",
    "KpiMeasurementUnitPatchV7",
    "KpiMeasurementUnitRefV7",
    "KpiMeasurementUnitRunStatusV7",
    "KpiMeasurementUnitV7",
    "KpiMetricDefinitionAuditSnapshotV7",
    "KpiMetricDefinitionPageV7",
    "KpiMetricDefinitionPatchV7",
    "KpiMetricDefinitionV7",
    "KpiMetricMeasurementUnitUsageV7",
    "KpiMetricResultBaselineV7",
    "KpiMetricResultDataQualityV7",
    "KpiMetricResultEvidenceV7",
    "KpiMetricResultMetricV7",
    "KpiMetricResultObjectV7",
    "KpiMetricResultPageV7",
    "KpiMetricResultTodayV7",
    "KpiMetricResultTrendPointV7",
    "KpiMetricResultV7",
    "KpiMetricTagAuditSnapshotV7",
    "KpiObjectAuditSnapshotV7",
    "KpiPageV7",
    "KpiPrimaryBehaviorCountsV7",
    "KpiPrimaryBehaviorV7",
    "KpiResultConfigSnapshotRefV7",
    "KpiResultCountsV7",
    "KpiResultIndexShardV7",
    "KpiResultLookupPartitionV7",
    "KpiResultLookupShardRefV7",
    "KpiResultLookupV7",
    "KpiResultMeasurementUnitV7",
    "KpiResultRowShardRefV7",
    "KpiResultShardTotalsV7",
    "KpiResultStateV7",
    "KpiResultStatusV7",
    "KpiResultViewV7",
    "KpiResultViewV7Enum",
    "KpiResultViewsV7",
    "KpiStateReasonV7",
    "KpiSummaryCountsV7",
    "KpiTagAuditSnapshotV7",
    "KpiTagCreateV7",
    "KpiTagPageV7",
    "KpiTagPatchV7",
    "KpiTagRefV7",
    "KpiTagStateV7",
    "KpiTagV7",
    "KpiTaskContextV7",
    "KpiTaskMeasurementUnitSelectionV7",
    "KpiTaskMeasurementUnitSourceFileV7",
    "KpiTaskMeasurementUnitSummaryV7",
    "KpiTaskSummaryV7",
    "KpiUnitBundleRef",
    "KpiUnitCodeV7",
    "KpiV7Model",
    "KpiWindowV7",
    "MeasurementUnitTypeV7",
    "NonEmptyStr",
    "Sha256Hex",
]
