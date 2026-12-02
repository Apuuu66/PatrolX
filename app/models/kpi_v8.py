"""KPI v8 契约模型。

字段、枚举和约束与 ``docs/api/openapi.yaml`` 的 v8 部分严格对齐；本模块只声明
DTO 与输入/输出校验，不承载任务发现、评估或资源导入实现。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# 通用约束
# ---------------------------------------------------------------------------

NonEmptyStr = Annotated[str, Field(min_length=1)]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
UtcTimestamp = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")]
ConfigVersion = Annotated[str, Field(min_length=1, max_length=128)]
PositiveInt = Annotated[int, Field(ge=1)]
NonNegativeInt = Annotated[int, Field(ge=0)]


class _FrozenModel(BaseModel):
    """禁止额外字段，保证契约字段集可冻结。"""

    model_config = ConfigDict(extra="forbid")


class KpiResourceTypeV8(StrEnum):
    MU = "MU"
    ME = "ME"
    UNIT = "UNIT"


class KpiResourceSourceV8(StrEnum):
    PRESET = "preset"
    IMPORT = "import"
    MANUAL = "manual"


class KpiImportModeV8(StrEnum):
    PREVIEW = "preview"
    COMMIT = "commit"


class KpiImportStatusV8(StrEnum):
    PREVIEW = "preview"
    COMMITTED = "committed"
    FAILED = "failed"


class KpiDataStatusV8(StrEnum):
    WITH_DATA = "with_data"
    PARTIAL_DATA = "partial_data"
    NO_DATA = "no_data"
    UNDECIDABLE = "undecidable"
    OUT_OF_EVALUATED_PERIOD = "out_of_evaluated_period"
    CONFIG_CONFLICT = "config_conflict"


class KpiMatchStateV8(StrEnum):
    MATCHED = "matched"
    DISCOVERED = "discovered"
    CONFLICT = "conflict"
    IGNORED = "ignored"


class KpiJudgmentStatusV8(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    NOT_EVALUATED = "not_evaluated"


class KpiThresholdSourceV8(StrEnum):
    PRESET = "preset"
    MANAGED = "managed"
    NONE = "none"


class KpiBaselineSourceV8(StrEnum):
    NONE = "none"
    MANAGED = "managed"
    TASK = "task"


class KpiTaskStatusV8(StrEnum):
    READY = "ready"
    PARTIAL = "partial"
    FAILED = "failed"


class KpiPendingKindV8(StrEnum):
    UNRECOGNIZED_UNIT = "unrecognized_unit"
    METRIC_CONFLICT = "metric_conflict"
    DISCOVERED_METRIC = "discovered_metric"
    FORMAT_ERROR = "format_error"


class KpiPendingStatusV8(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    IGNORED = "ignored"


class KpiPrimaryBehaviorV8(StrEnum):
    DISPLAY_ONLY = "display_only"
    SUCCESS_RATE = "success_rate"
    FAILURE_COUNT = "failure_count"
    CPU_GUARD = "cpu_guard"
    MEMORY_GUARD = "memory_guard"


class KpiPendingActionV8(StrEnum):
    IGNORE = "ignore"
    RESOLVE = "resolve"


class KpiSeverityV8(StrEnum):
    WARN = "warn"
    FAIL = "fail"


# ---------------------------------------------------------------------------
# 资源与导入
# ---------------------------------------------------------------------------


class KpiResourceV8(_FrozenModel):
    resource_id: NonEmptyStr
    type: KpiResourceTypeV8
    code: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    semantic_key: NonEmptyStr
    uom_code: NonEmptyStr | None = None
    source: KpiResourceSourceV8
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class KpiResourceImportErrorV8(_FrozenModel):
    row_number: NonNegativeInt
    column: str | None = None
    resource_id: str | None = None
    code: NonEmptyStr
    message: NonEmptyStr


class KpiResourceImportCountsV8(_FrozenModel):
    total: NonNegativeInt
    created: NonNegativeInt
    updated: NonNegativeInt
    skipped: NonNegativeInt
    errors: NonNegativeInt


class KpiResourceImportResultV8(_FrozenModel):
    event_id: NonEmptyStr
    file_sha256: Sha256Hex
    mode: KpiImportModeV8
    status: KpiImportStatusV8
    counts: KpiResourceImportCountsV8
    errors: list[KpiResourceImportErrorV8]
    resources: list[KpiResourceV8]


class KpiResourcePageV8(_FrozenModel):
    items: list[KpiResourceV8]
    page: PositiveInt
    page_size: PositiveInt
    total: NonNegativeInt


# ---------------------------------------------------------------------------
# 测量单元与发现指标
# ---------------------------------------------------------------------------


class KpiMeasurementUnitCreateV8(_FrozenModel):
    code: NonEmptyStr
    fragment: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    enabled: bool = True


class KpiMeasurementUnitPatchV8(_FrozenModel):
    fragment: NonEmptyStr | None = None
    fragment_override: bool | None = None
    enabled: bool | None = None


class KpiObservedColumnV8(_FrozenModel):
    source_column_key: NonEmptyStr
    raw_header: NonEmptyStr
    semantic_key: NonEmptyStr
    display_unit: str | None = None
    matched_metric_resource_id: str | None = None
    match_state: KpiMatchStateV8
    ignored: bool
    source_files: list[NonEmptyStr]
    data_status: KpiDataStatusV8


class KpiMeasurementUnitV8(_FrozenModel):
    unit_id: NonEmptyStr
    code: NonEmptyStr
    name_zh: NonEmptyStr
    name_en: NonEmptyStr
    fragment: NonEmptyStr
    fragment_override: bool
    enabled: bool
    observed_columns: list[KpiObservedColumnV8]
    last_matched_file_count: NonNegativeInt
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class KpiMeasurementUnitPageV8(_FrozenModel):
    items: list[KpiMeasurementUnitV8]
    page: PositiveInt
    page_size: PositiveInt
    total: NonNegativeInt


class KpiDiscoveredMetricV8(_FrozenModel):
    source_column_key: NonEmptyStr
    display_name: NonEmptyStr
    normalized_key: NonEmptyStr
    first_task_id: NonEmptyStr
    last_task_id: NonEmptyStr
    last_seen_at: UtcTimestamp
    ignored: bool
    display_only: bool


class KpiDiscoveredMetricPageV8(_FrozenModel):
    items: list[KpiDiscoveredMetricV8]
    page: PositiveInt
    page_size: PositiveInt
    total: NonNegativeInt


class KpiDiscoveredMetricPatchV8(_FrozenModel):
    ignored: bool | None = None
    primary_behavior: KpiPrimaryBehaviorV8 | None = None
    note: Annotated[str, Field(max_length=512)] | None = None


# ---------------------------------------------------------------------------
# 兼容
# ---------------------------------------------------------------------------


class KpiUpgradeNoticeV8(_FrozenModel):
    required: bool
    message: NonEmptyStr
    acknowledged_at: UtcTimestamp | None = None


# ---------------------------------------------------------------------------
# 任务结果
# ---------------------------------------------------------------------------


class KpiJudgmentV8(_FrozenModel):
    status: KpiJudgmentStatusV8
    need_action: bool
    threshold_source: KpiThresholdSourceV8
    baseline_source: KpiBaselineSourceV8
    sustained_points: NonNegativeInt
    sustained_required: PositiveInt


class KpiQualityV8(_FrozenModel):
    total_rows: NonNegativeInt
    reliable_rows: NonNegativeInt
    invalid_rows: NonNegativeInt
    missing_rows: NonNegativeInt


class KpiMetricResultV8(_FrozenModel):
    unit_id: NonEmptyStr
    source_column_key: NonEmptyStr
    metric_resource_id: str | None = None
    object_key: NonEmptyStr
    object_name: NonEmptyStr
    value: float | None = None
    unit: str | None = None
    evaluated_period: NonEmptyStr
    data_status: KpiDataStatusV8
    judgment: KpiJudgmentV8
    quality: KpiQualityV8


class KpiUnitResultV8(_FrozenModel):
    unit_id: NonEmptyStr
    code: NonEmptyStr
    name_zh: NonEmptyStr
    object_count: NonNegativeInt
    metrics: list[KpiMetricResultV8]


class KpiTaskResultCountsV8(_FrozenModel):
    units_total: NonNegativeInt
    metrics_total: NonNegativeInt
    metric_results_total: NonNegativeInt
    needs_attention_total: NonNegativeInt
    no_data_total: NonNegativeInt
    conflict_total: NonNegativeInt
    ignored_columns_total: NonNegativeInt


class KpiTaskResultV8(_FrozenModel):
    schema_version: Annotated[str, Field(pattern=r"^patrolx\.kpi\.result\.v8/\d+$")]
    task_id: NonEmptyStr
    generated_at: UtcTimestamp
    config_version: ConfigVersion
    status: KpiTaskStatusV8
    state_reason: str | None = None
    units: list[KpiUnitResultV8]
    counts: KpiTaskResultCountsV8
    pending_total: NonNegativeInt


class KpiEvidencePointV8(_FrozenModel):
    timestamp: UtcTimestamp
    value: float | None = None
    reliability: NonEmptyStr
    cause: str | None = None


class KpiEvidenceV8(_FrozenModel):
    task_id: NonEmptyStr
    unit_id: NonEmptyStr
    source_column_key: NonEmptyStr
    object_key: NonEmptyStr
    file_path: NonEmptyStr
    evaluated_period: NonEmptyStr
    points: list[KpiEvidencePointV8]


# ---------------------------------------------------------------------------
# 阈值与基线
# ---------------------------------------------------------------------------


class KpiThresholdV8(_FrozenModel):
    unit_id: NonEmptyStr
    column_key: NonEmptyStr
    success_rate_warn_below: float | None = Field(default=None, ge=0, le=100)
    success_rate_fail_below: float | None = Field(default=None, ge=0, le=100)
    failure_count_warn_above: float | None = Field(default=None, ge=0)
    failure_count_fail_above: float | None = Field(default=None, ge=0)
    sustained_points: PositiveInt
    severity: KpiSeverityV8
    enabled: bool


class KpiThresholdsV8(_FrozenModel):
    config_version: ConfigVersion
    updated_at: UtcTimestamp
    items: list[KpiThresholdV8]


class KpiThresholdsPutV8(_FrozenModel):
    config_version: ConfigVersion
    items: list[KpiThresholdV8]


class KpiBaselineCreateV8(_FrozenModel):
    version: ConfigVersion
    unit_id: NonEmptyStr
    column_key: NonEmptyStr
    object_selector: dict[str, NonEmptyStr] | None = None
    value: float
    source_task_id: NonEmptyStr


class KpiBaselineV8(_FrozenModel):
    baseline_id: NonEmptyStr
    version: ConfigVersion
    unit_id: NonEmptyStr
    column_key: NonEmptyStr
    object_selector: dict[str, NonEmptyStr] | None = None
    value: float
    source_task_id: NonEmptyStr
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class KpiBaselinePageV8(_FrozenModel):
    items: list[KpiBaselineV8]
    page: PositiveInt
    page_size: PositiveInt
    total: NonNegativeInt


class KpiBaselineSuggestionV8(_FrozenModel):
    version: ConfigVersion
    unit_id: NonEmptyStr
    column_key: NonEmptyStr
    p95: float
    p99: float
    source_task_id: NonEmptyStr


class KpiBaselineSuggestionPageV8(_FrozenModel):
    items: list[KpiBaselineSuggestionV8]
    page: PositiveInt
    page_size: PositiveInt
    total: NonNegativeInt


# ---------------------------------------------------------------------------
# 待处理项
# ---------------------------------------------------------------------------


class KpiPendingItemV8(_FrozenModel):
    item_id: NonEmptyStr
    kind: KpiPendingKindV8
    task_id: str | None = None
    title: NonEmptyStr
    detail: str | None = None
    payload: dict[str, str]
    status: KpiPendingStatusV8
    created_at: UtcTimestamp


class KpiPendingPageV8(_FrozenModel):
    items: list[KpiPendingItemV8]
    page: PositiveInt
    page_size: PositiveInt
    total: NonNegativeInt


class KpiPendingResolveV8(_FrozenModel):
    action: KpiPendingActionV8
    target_resource_id: str | None = None
    note: str | None = None


class KpiExportFormatV8(StrEnum):
    CSV = "csv"
    EXCEL = "excel"


class KpiComparisonStateV8(StrEnum):
    AVAILABLE = "available"
    CLEANED = "cleaned"
    NOT_FOUND = "not_found"


class KpiComparisonItemV8(_FrozenModel):
    task_id: NonEmptyStr
    state: Literal["available", "cleaned", "not_found"]
    generated_at: str | None
    value: float | None
    evaluated_period: str | None
    data_status: str | None
    judgment_status: str | None
    need_action: bool | None


class KpiTaskComparisonV8(_FrozenModel):
    task_id: NonEmptyStr
    unit_id: NonEmptyStr
    source_column_key: NonEmptyStr
    object_key: NonEmptyStr
    items: list[KpiComparisonItemV8]
