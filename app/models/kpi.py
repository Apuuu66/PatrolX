"""KPI 046 的领域契约模型。

这些模型是服务层、API 层和前端契约的共同语言；历史 v6/v7/v8 模型
由独立的退役任务删除，不做兼容桥接。
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UnitSource(StrEnum):
    """测量单元的两个唯一来源。"""

    IMPORT = "import"
    CONFIRM = "confirm"


class CandidateStatus(StrEnum):
    """候选去重后的稳定状态。"""

    PENDING = "pending"
    CONFIRMED = "confirmed"
    IGNORED = "ignored"


class FileOutcome(StrEnum):
    """KPI 文件归属结果；每个文件只允许一种。"""

    MATCHED = "matched"
    UNIT_OUT_OF_SCOPE = "unit_out_of_scope"
    PENDING_CANDIDATE = "pending_candidate"
    IGNORED_UNIT = "ignored_unit"
    UNIT_DISABLED = "unit_disabled"
    NE_TYPE_MISMATCH = "ne_type_mismatch"
    FORMAT_ERROR = "format_error"
    UNRECOGNIZED = "unrecognized"


class ThresholdComparison(StrEnum):
    """指标阈值方向。"""

    ABOVE = "above"
    BELOW = "below"


class MetricStatus(StrEnum):
    """指标采样点/聚合状态；未判定不是缺失。"""

    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    NOT_JUDGED = "not_judged"
    NO_DATA = "no_data"
    UNRELIABLE = "unreliable"


class TaskKpiStatus(StrEnum):
    """KPI 任务结果状态。"""

    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"
    ERROR = "error"
    NO_DATA = "no_data"


class TrendGranularity(StrEnum):
    """趋势聚合粒度。"""

    HOUR = "hour"
    PERIOD = "period"


class TrendAggregation(StrEnum):
    """趋势聚合方式。"""

    SUM = "sum"
    AVG = "avg"
    MAX = "max"
    MIN = "min"


class KpiErrorCode(StrEnum):
    """046 统一业务错误码；HTTP 映射由 API 层完成。"""

    UNIT_NOT_FOUND = "KPI_UNIT_NOT_FOUND"
    NAME_CONFLICT = "KPI_NAME_CONFLICT"
    UNIT_CODE_CONFLICT = "KPI_UNIT_CODE_CONFLICT"
    NE_TYPE_UNKNOWN = "KPI_NE_TYPE_UNKNOWN"
    CANDIDATE_NOT_FOUND = "KPI_CANDIDATE_NOT_FOUND"
    CANDIDATE_STATE_INVALID = "KPI_CANDIDATE_STATE_INVALID"
    IMPORT_INVALID = "KPI_IMPORT_INVALID"
    IMPORT_CONFLICT = "KPI_IMPORT_CONFLICT"
    METRIC_NOT_FOUND = "KPI_METRIC_NOT_FOUND"
    THRESHOLD_INVALID = "KPI_THRESHOLD_INVALID"
    TAG_NOT_FOUND = "KPI_TAG_NOT_FOUND"
    TAG_INVALID = "KPI_TAG_INVALID"
    TAG_NAME_CONFLICT = "KPI_TAG_NAME_CONFLICT"
    TAG_PRESET_UNDELETABLE = "KPI_TAG_PRESET_UNDELETABLE"
    RESULT_OUTDATED = "KPI_RESULT_OUTDATED"
    METRIC_FLAG_CONFLICT = "KPI_METRIC_FLAG_CONFLICT"
    TREND_PARAM_INVALID = "KPI_TREND_PARAM_INVALID"
    SOURCE_UNAVAILABLE = "KPI_SOURCE_UNAVAILABLE"
    TASK_DATA_PURGED = "TASK_DATA_PURGED"


class KpiError(ValueError):
    """服务层统一业务异常；API 层直接转换错误体。"""

    def __init__(
        self,
        code: KpiErrorCode | str,
        message: str,
        *,
        detail: dict[str, object] | None = None,
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code.value if isinstance(code, KpiErrorCode) else code
        self.message = message
        self.detail = detail or {}
        self.status_code = status_code


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KpiThreshold(_StrictModel):
    comparison: ThresholdComparison
    warn_value: float | None = Field(default=None, ge=0)
    fail_value: float | None = Field(default=None, ge=0)
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def require_value(self) -> KpiThreshold:
        if self.warn_value is None and self.fail_value is None:
            raise ValueError("warn_value 与 fail_value 至少填写一项")
        return self


class KpiUnitAlias(_StrictModel):
    alias_id: str
    unit_id: str
    name_raw: str
    name_norm: str
    created_at: datetime


class KpiUnit(_StrictModel):
    unit_id: str
    unit_code: str
    name_zh: str | None = None
    name_en: str
    network_element_types: list[str] = Field(min_length=1)
    enabled: bool
    source: UnitSource
    revision: int = Field(ge=1)
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime
    aliases: list[KpiUnitAlias] = Field(default_factory=list)
    metric_count: int = Field(default=0, ge=0)
    judged_metric_count: int = Field(default=0, ge=0)


class KpiUnitPatchRequest(_StrictModel):
    name_zh: str | None = None
    name_en: str | None = None
    aliases: list[str] | None = None
    network_element_types: list[str] | None = Field(default=None, min_length=1)
    actor: str = "local"


class KpiUnitActionRequest(_StrictModel):
    actor: str = "local"


class KpiCandidate(_StrictModel):
    name_norm: str
    display_name: str
    status: CandidateStatus
    unit_id: str | None = None
    network_element_types: list[str] = Field(min_length=1)
    first_seen_at: datetime
    last_seen_at: datetime
    occurrence_count: int = Field(ge=1)
    example_path: str | None = None
    last_task_id: str | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None


class KpiCandidateConfirmCreate(_StrictModel):
    mode: Literal["create"]
    unit_code: str
    name_zh: str | None = None
    name_en: str
    network_element_types: list[str] = Field(min_length=1)
    actor: str = "local"


class KpiCandidateConfirmMerge(_StrictModel):
    mode: Literal["merge"]
    unit_id: str
    actor: str = "local"


KpiCandidateConfirmRequest = KpiCandidateConfirmCreate | KpiCandidateConfirmMerge


class KpiCandidateConfirmResponse(_StrictModel):
    unit: KpiUnit
    candidate: KpiCandidate


class KpiSuggestedUnitCode(_StrictModel):
    unit_code: str


class KpiCandidateActionRequest(_StrictModel):
    actor: str = "local"


class KpiMetric(_StrictModel):
    metric_id: str
    unit_id: str
    column_name: str
    column_norm: str
    display_name: str
    lookup_metric_id: str | None = None
    name_zh: str | None = None
    unit_text: str | None = None
    ignored: bool = False
    key: bool = False
    first_seen_at: datetime
    last_seen_at: datetime
    last_task_id: str | None = None
    threshold: KpiThreshold | None = None
    tags: list[KpiTag] = Field(default_factory=list)


class KpiMetricPatchRequest(_StrictModel):
    ignored: bool | None = None
    key: bool | None = None
    display_name: str | None = None
    actor: str = "local"


class KpiThresholdPutRequest(_StrictModel):
    comparison: ThresholdComparison
    warn_value: float | None = Field(default=None, ge=0)
    fail_value: float | None = Field(default=None, ge=0)
    actor: str = "local"

    @model_validator(mode="after")
    def require_value(self) -> KpiThresholdPutRequest:
        if self.warn_value is None and self.fail_value is None:
            raise ValueError("warn_value 与 fail_value 至少填写一项")
        return self


class KpiTag(_StrictModel):
    tag_id: str
    preset_key: str | None = None
    name: str
    color: str | None = None
    sort_order: int = 0
    enabled: bool = True
    created_at: datetime
    updated_at: datetime


class KpiTagCreateRequest(_StrictModel):
    name: str
    color: str | None = None
    sort_order: int = 0
    actor: str = "local"


class KpiTagPatchRequest(_StrictModel):
    name: str | None = None
    color: str | None = None
    sort_order: int | None = None
    actor: str = "local"

    @model_validator(mode="after")
    def require_change(self) -> KpiTagPatchRequest:
        if self.name is None and self.color is None and self.sort_order is None:
            raise ValueError("至少修改一个标签字段")
        return self


class KpiTagListRequest(_StrictModel):
    tag_ids: list[str] = Field(min_length=1)
    actor: str = "local"


class KpiNameLookup(_StrictModel):
    metric_id: str
    name_zh: str | None = None
    name_en: str
    name_norm: str


class KpiImportEvent(_StrictModel):
    event_id: str
    kind: Literal["unit_catalog", "name_lookup"]
    mode: Literal["preview", "commit"]
    file_sha256: str | None = None
    status: Literal["ok", "conflict", "error"]
    counts: dict[str, int] = Field(default_factory=dict)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    rows: list[KpiImportPreviewRow] = Field(default_factory=list)
    actor: str
    created_at: datetime


class KpiImportPreviewRow(_StrictModel):
    line: int = Field(ge=1)
    unit_code: str | None = None
    action: Literal["create", "update", "skip", "conflict"]
    reasons: list[str] = Field(default_factory=list)


class KpiFileOutcome(_StrictModel):
    path: str
    outcome: FileOutcome
    unit_id: str | None = None
    unit_code: str | None = None
    unit_name: str | None = None
    candidate_name: str | None = None
    period_minutes: int | None = Field(default=None, ge=1)
    fragment: int | None = Field(default=None, ge=0)
    excluded_reason: Literal["other_fragment", "other_period"] | None = None


class KpiUnitFile(_StrictModel):
    path: str
    outcome: FileOutcome
    period_minutes: int | None = Field(default=None, ge=1)
    fragment: int | None = Field(default=None, ge=0)
    excluded_reason: Literal["other_fragment", "other_period"] | None = None


class KpiUnitSnapshot(_StrictModel):
    """快照中一个正式单元的冻结定义与文件。"""

    unit_id: str
    unit_code: str
    revision: int = Field(ge=1)
    name_zh: str | None = None
    name_en: str
    period_minutes: int = Field(ge=1)
    files: list[str] = Field(default_factory=list)
    metrics: list[KpiMetric] = Field(default_factory=list)
    registered_new_metric_count: int = Field(default=0, ge=0)


class KpiSnapshotCounts(_StrictModel):
    """046 快照固定计数结构。"""

    matched_units: int = Field(default=0, ge=0)
    files_matched: int = Field(default=0, ge=0)
    files_pending_candidate: int = Field(default=0, ge=0)
    files_ignored_unit: int = Field(default=0, ge=0)
    files_unit_out_of_scope: int = Field(default=0, ge=0)
    files_unit_disabled: int = Field(default=0, ge=0)
    files_ne_type_mismatch: int = Field(default=0, ge=0)
    files_format_error: int = Field(default=0, ge=0)
    files_unrecognized: int = Field(default=0, ge=0)
    files_other_fragment: int = Field(default=0, ge=0)
    files_other_period: int = Field(default=0, ge=0)
    new_candidates: int = Field(default=0, ge=0)
    new_metrics: int = Field(default=0, ge=0)


class KpiTaskSnapshot(_StrictModel):
    schema_version: Literal["1"]
    rule_version: str
    task_id: str
    network_element_type: str
    frozen_at: datetime
    format_config_sha256: str
    units: list[KpiUnitSnapshot] = Field(default_factory=list)
    files: list[KpiUnitFile] = Field(default_factory=list)
    counts: KpiSnapshotCounts = Field(default_factory=KpiSnapshotCounts)


class KpiWorstSample(_StrictModel):
    path: str
    start_time: str
    value: float
    threshold: KpiThreshold


class KpiMetricResult(_StrictModel):
    metric_id: str
    column_name: str
    display_name: str
    name_zh: str | None = None
    status: MetricStatus
    key: bool = False
    threshold: KpiThreshold | None = None
    tags: list[KpiTag] = Field(default_factory=list)
    latest_value: float | None = None
    latest_time: str | None = None
    worst_value: float | None = None
    worst_time: str | None = None
    worst_sample: KpiWorstSample | None = None
    fail_periods: int = Field(default=0, ge=0)
    warn_periods: int = Field(default=0, ge=0)
    unreliable_rows: int = Field(default=0, ge=0)
    missing_rows: int = Field(default=0, ge=0)


class KpiUnreliableCause(_StrictModel):
    cause: str
    rows: int = Field(default=0, ge=0)


class KpiUnitResult(_StrictModel):
    unit_code: str
    revision: int = Field(ge=1)
    period_minutes: int = Field(ge=1)
    status: MetricStatus
    window_start: str | None = None
    window_end: str | None = None
    sample_rows: int = Field(default=0, ge=0)
    period_count: int = Field(default=0, ge=0)
    unreliable_rows: int = Field(default=0, ge=0)
    unreliable_periods: int = Field(default=0, ge=0)
    unreliable_causes: list[KpiUnreliableCause] = Field(default_factory=list)
    invalid_time_rows: int = Field(default=0, ge=0)
    judged_metrics: int = Field(default=0, ge=0)
    display_only_metrics: int = Field(default=0, ge=0)
    ignored_metrics: int = Field(default=0, ge=0)
    metrics: list[KpiMetricResult] = Field(default_factory=list)


class KpiAlertItem(_StrictModel):
    """任务级失败 / 告警指标摘要。"""

    unit_code: str
    unit_name: str
    metric_id: str
    column_name: str
    display_name: str
    status: MetricStatus
    worst_value: float | None = None
    worst_time: str | None = None
    threshold: KpiThreshold
    key: bool = False


class KpiTaskSummaryUnit(_StrictModel):
    unit_code: str
    name: str
    status: MetricStatus
    period_minutes: int
    window_start: str | None = None
    window_end: str | None = None
    sample_rows: int = Field(default=0, ge=0)
    period_count: int = Field(default=0, ge=0)
    unreliable_rows: int = Field(default=0, ge=0)
    unreliable_periods: int = Field(default=0, ge=0)
    judged_metrics: int = Field(default=0, ge=0)
    display_only_metrics: int = Field(default=0, ge=0)
    ignored_metrics: int = Field(default=0, ge=0)
    fail_metrics: int = Field(default=0, ge=0)
    warn_metrics: int = Field(default=0, ge=0)
    key_metrics: int = Field(default=0, ge=0)
    new_metrics: int = Field(default=0, ge=0)


class KpiTaskSummary(_StrictModel):
    task_id: str
    rule_version: str
    network_element_type: str
    generated_at: datetime
    rule_status: TaskKpiStatus
    skip_reason: str | None = None
    counts: KpiSnapshotCounts = Field(default_factory=KpiSnapshotCounts)
    window_start: str | None = None
    window_end: str | None = None
    sample_rows: int = Field(default=0, ge=0)
    period_count: int = Field(default=0, ge=0)
    unreliable_rows: int = Field(default=0, ge=0)
    unreliable_periods: int = Field(default=0, ge=0)
    judged_metrics: int = Field(default=0, ge=0)
    display_only_metrics: int = Field(default=0, ge=0)
    ignored_metrics: int = Field(default=0, ge=0)
    fail_metrics: int = Field(default=0, ge=0)
    warn_metrics: int = Field(default=0, ge=0)
    alerts: list[KpiAlertItem] = Field(default_factory=list)
    units: list[KpiTaskSummaryUnit] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_skip_reason(self) -> KpiTaskSummary:
        if self.rule_status is TaskKpiStatus.SKIP and not self.skip_reason:
            raise ValueError("rule_status=skip 时 skip_reason 不能为空")
        return self


class KpiUnitMetricPage(_StrictModel):
    """单元结果指标分页；已忽略指标不参与判定或展示。"""

    unit_code: str
    revision: int = Field(ge=1)
    period_minutes: int = Field(ge=1)
    status: MetricStatus
    window_start: str | None = None
    window_end: str | None = None
    ignored_metrics: int = Field(default=0, ge=0)
    items: list[KpiMetricResult] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=200)
    total: int = Field(default=0, ge=0)


class KpiTimelineMetric(_StrictModel):
    metric_id: str
    column_name: str
    display_name: str
    unreliable_rows: int = Field(default=0, ge=0)
    status: MetricStatus
    causes: list[KpiUnreliableCause] = Field(default_factory=list)


class KpiTimelineBucket(_StrictModel):
    start_time: str
    end_time: str
    rows: int = Field(default=0, ge=0)
    periods: int = Field(default=0, ge=0)
    unreliable_rows: int = Field(default=0, ge=0)
    status: Literal["pass", "unreliable"]


class KpiTimelineResponse(_StrictModel):
    """单元采样时间线；数据量超限时按小时聚合。"""

    unit_code: str
    period_minutes: int = Field(ge=1)
    window_start: str | None = None
    window_end: str | None = None
    sample_rows: int = Field(default=0, ge=0)
    period_count: int = Field(default=0, ge=0)
    unreliable_rows: int = Field(default=0, ge=0)
    unreliable_periods: int = Field(default=0, ge=0)
    unreliable_causes: list[KpiUnreliableCause] = Field(default_factory=list)
    unreliable_metrics: list[KpiTimelineMetric] = Field(default_factory=list)
    hourly: bool = False
    buckets: list[KpiTimelineBucket] = Field(default_factory=list)


class KpiTrendPoint(_StrictModel):
    start_time: str
    rows: int = Field(default=0, ge=0)
    value: float | None = None
    fail_periods: int = Field(default=0, ge=0)
    warn_periods: int = Field(default=0, ge=0)
    pass_periods: int = Field(default=0, ge=0)


class KpiTrendHourly(_StrictModel):
    start_time: str
    status: MetricStatus
    fail_periods: int = Field(default=0, ge=0)
    warn_periods: int = Field(default=0, ge=0)
    pass_periods: int = Field(default=0, ge=0)
    unreliable_periods: int = Field(default=0, ge=0)


class KpiTrendDaily(_StrictModel):
    date: str
    sample_rows: int = Field(default=0, ge=0)
    period_count: int = Field(default=0, ge=0)
    judged_metrics: int = Field(default=0, ge=0)
    fail_periods: int = Field(default=0, ge=0)


class KpiTrendResponse(_StrictModel):
    """单元指标趋势与按日健康度。"""

    unit_code: str
    metric_id: str
    column_name: str
    display_name: str
    granularity: TrendGranularity
    aggregation: TrendAggregation
    threshold: KpiThreshold | None = None
    window_start: str | None = None
    window_end: str | None = None
    points: list[KpiTrendPoint] = Field(default_factory=list)
    peak: KpiTrendPoint | None = None
    lowest: KpiTrendPoint | None = None
    mean: float | None = None
    fail_periods: int = Field(default=0, ge=0)
    warn_periods: int = Field(default=0, ge=0)
    hourly: list[KpiTrendHourly] = Field(default_factory=list)
    daily: list[KpiTrendDaily] = Field(default_factory=list)


_PageT = TypeVar("_PageT")


class KpiPage(_StrictModel, Generic[_PageT]):
    items: list[_PageT]
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=200)
    total: int = Field(default=0, ge=0)


class KpiThresholdAudit(_StrictModel):
    """阈值变更审计契约。"""

    audit_id: str
    metric_id: str
    before: KpiThreshold | None = None
    after: KpiThreshold | None = None
    actor: str
    created_at: datetime


class KpiImportPreviewResult(_StrictModel):
    """资源导入预览/提交结果。"""

    event_id: str
    kind: Literal["unit_catalog", "name_lookup"]
    mode: Literal["preview", "commit"]
    file_sha256: str | None = None
    status: Literal["ok", "conflict", "error"]
    counts: dict[str, int] = Field(default_factory=dict)
    rows: list[KpiImportPreviewRow] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    actor: str
    created_at: datetime
