"""任务长期数据（任务行 / 规则结果 / KPI 汇总）的 SQLite 读写唯一入口。

设计约束：

- 只有父进程（CLI 发布路径与 ``TaskService``）调用写入接口，worker 不写库。
- 界面展示读取全部走本模块；``output/`` 现场文件只作为执行期产物与启动回填输入。
- 规则结果与 KPI 汇总按任务整批替换，保持"最新为准、无版本历史"。
- KPI 原始点不进入 SQLite，只通过任务级 Parquet generation 发布。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.models.db import (
    InventoryParseResult,
    KpiTeamFocusItem,
    KpiV6MeasurementResource,
    KpiV6MeasurementUnit,
    TaskDataPurgeJob,
    TaskKpiMetricDailyAggregateV6,
    TaskKpiMetricResultV6,
    TaskKpiPointFile,
    TaskKpiPointGeneration,
    TaskKpiPointGenerationLock,
    TaskKpiPointReadLease,
    TaskKpiScopeItem,
    TaskKpiScopeSnapshot,
    TaskRecord,
    TaskRuleResult,
    TaskRuleScopeItem,
    TaskRuleScopeSnapshot,
    session_factory,
)
from app.models.schemas import (
    DataPreparation,
    InspectionTask,
    PackageKind,
    RuleResult,
    RuleStatus,
    Summary,
    SystemInspection,
    SystemStatus,
    TaskInventory,
    TaskMode,
    TaskStats,
    TaskStatus,
    TaskSummary,
    TaskTrigger,
)

logger = get_logger("patrolx.task_db")

_EMPTY_STATS = {"total": 0, "pass": 0, "warn": 0, "fail": 0, "error": 0, "skip": 0, "systems": 0}
_UNSET = object()


@dataclass(frozen=True, slots=True)
class RuleScopeItemData:
    """任务规则快照中的单条业务规则。"""

    rule_code: str
    rule_version: str
    category: str
    priority: int
    execution_order: int
    assignment_snapshot: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RuleScopeSnapshotData:
    """任务启动时冻结的普通规则范围。"""

    task_id: str
    network_element_type: str | None
    assignment_revision: int
    registry_fingerprint: str
    trigger: str
    source: str
    frozen_at: datetime
    snapshot_state: str
    items: tuple[RuleScopeItemData, ...]

    @property
    def rule_codes(self) -> frozenset[str]:
        """冻结快照中的普通规则代码集合。"""
        return frozenset(item.rule_code for item in self.items)


@dataclass(frozen=True, slots=True)
class KpiScopeItemData:
    """任务 KPI 范围中的单个指标与配置快照。"""

    measurement_unit_id: str
    metric_resource_id: str
    metric_kind: str
    config_snapshot: dict[str, Any]
    scope_status: str


@dataclass(frozen=True, slots=True)
class KpiScopeSnapshotData:
    """任务启动时冻结的 KPI 配置范围摘要与指标集合。"""

    task_id: str
    network_element_type: str | None
    team_focus_revision: int
    config_fingerprint: str
    data_date: date | None
    frozen_at: datetime
    snapshot_payload: dict[str, Any]
    items: tuple[KpiScopeItemData, ...]


@dataclass(frozen=True, slots=True)
class KpiMetricResultData:
    """待原子发布的 v6 单指标最终判定。"""

    task_id: str
    network_element_type: str
    measurement_unit_id: str
    metric_resource_id: str
    source_rule_code: str | None
    decision: str
    special_state: str | None
    yesterday_trend: str | None
    needs_attention_group: str | None
    today_value: float | None
    yesterday_value: float | None
    change: float | None
    unit: str | None
    importance: str | None
    reason: str
    effective_point_count: int
    result_payload: dict[str, Any]
    result_fingerprint: str
    published_at: datetime


@dataclass(frozen=True, slots=True)
class KpiDailyAggregateData:
    """单个任务作用域内去重后的 KPI 日统计。"""

    task_id: str
    network_element_type: str
    source_rule_code: str
    measurement_unit_id: str
    metric_resource_id: str
    object_key: str
    period_minutes: int | None
    data_date: date
    raw_row_count: int
    point_count: int
    valid_count: int
    zero_value_count: int
    empty_count: int
    not_applicable_count: int
    parse_error_count: int
    non_finite_count: int
    invalid_time_count: int
    unreadable_count: int
    has_unreadable: bool
    value_sum: float | None
    value_min: float | None
    value_max: float | None
    value_latest: float | None
    latest_point_order: str | None
    first_valid_at: datetime | None
    last_valid_at: datetime | None
    numerator_sum: float | None
    denominator_sum: float | None
    numerator_count: int
    denominator_count: int
    paired_count: int
    zero_denominator_count: int
    both_zero_count: int
    raw_value_sum: float | None
    raw_value_weight_sum: float | None
    raw_pair_count: int
    source_files: tuple[str, ...]
    primary_source_file: str | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class KpiPointFileData:
    """待发布的 KPI Parquet 文件清单项。"""

    file_id: str
    generation_id: str
    task_id: str
    network_element_type: str
    source_rule_code: str
    measurement_unit_id: str
    metric_resource_id: str
    partition_key: str
    data_date: date
    relative_path: str
    sha256: str
    byte_count: int
    row_count: int
    row_group_count: int
    min_measured_at: datetime | None
    max_measured_at: datetime | None
    min_object_key: str | None
    max_object_key: str | None
    created_at: datetime
    purged_at: datetime | None


@dataclass(frozen=True, slots=True)
class KpiPointGenerationData:
    """待原子激活的 KPI 点文件 generation。"""

    generation_id: str
    task_id: str
    network_element_type: str
    source_rule_code: str
    owner_key: str
    rule_version: str
    generation_seq: int
    status: str
    manifest_path: str
    manifest_digest: str
    schema_version: int
    file_count: int
    point_count: int
    byte_count: int
    min_measured_at: datetime | None
    max_measured_at: datetime | None
    failure_reason: str | None
    files_purged_at: datetime | None
    created_at: datetime
    validated_at: datetime | None
    activated_at: datetime | None
    superseded_at: datetime | None
    cleaned_at: datetime | None
    files: tuple[KpiPointFileData, ...]


@dataclass(frozen=True, slots=True)
class KpiWorkbenchScopeItemData:
    """结果工作台读取所需的任务指标范围与展示名称。"""

    measurement_unit_id: str
    measurement_unit_name: str
    measurement_unit_enabled: bool
    metric_resource_id: str
    metric_name: str
    metric_kind: str
    config_snapshot: dict[str, Any]
    scope_status: str


@dataclass(frozen=True, slots=True)
class KpiWorkbenchFocusItemData:
    """当前网元类型共享关注项及可用于不可用占位的展示信息。"""

    measurement_unit_id: str
    measurement_unit_name: str
    measurement_unit_enabled: bool
    metric_resource_id: str
    metric_name: str


@dataclass(frozen=True, slots=True)
class KpiWorkbenchSourceData:
    """任务工作台一次性读取的冻结范围、当前关注与最终结果。"""

    task_id: str
    network_element_type: str | None
    snapshot_present: bool
    team_focus_revision: int
    data_date: date | None
    frozen_at: datetime | None
    snapshot_payload: dict[str, Any]
    scope_items: tuple[KpiWorkbenchScopeItemData, ...]
    focus_items: tuple[KpiWorkbenchFocusItemData, ...]
    metric_results: tuple[dict[str, Any], ...]
    latest_measured_at: datetime | None
    business_rule_count: int


@dataclass(frozen=True, slots=True)
class KpiHistoryCandidateData:
    """跨任务指标历史候选的轻量身份，避免逐任务读取工作台快照。"""

    task_id: str
    version: str | None
    source_rule_code: str | None


class KpiV6DataError(Exception):
    """v6 任务数据不满足冻结范围或可发布条件。"""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def elapsed_ms(started_at: datetime | None, finished_at: datetime | None) -> int | None:
    """计算一次运行的毫秒耗时；任一端缺失时返回 None（从未运行 / 运行中）。

    时钟回拨等导致结束早于开始时收敛为 0，保证契约 ``duration_ms >= 0``。
    """
    if started_at is None or finished_at is None:
        return None
    start = _as_utc(started_at)
    end = _as_utc(finished_at)
    assert start is not None and end is not None
    return max(0, int((end - start).total_seconds() * 1000))


def _parse_iso_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _as_utc(parsed)


def _task_stats_payload(raw: object) -> TaskStats:
    """任务行 stats 兜底：缺失或非法时用零值，避免展示读取整体失败。"""
    if isinstance(raw, dict):
        try:
            return TaskStats.model_validate(raw)
        except Exception:  # noqa: BLE001 - 历史行可能缺 systems 或字段类型不符
            logger.warning("task_stats_invalid", payload_keys=sorted(raw))
    return TaskStats.model_validate(_EMPTY_STATS)


def _is_hidden_rule(code: str) -> bool:
    """隐藏规则不进入任务 system 摘要；规则缺失时按可见处理。"""
    from app.inspectors.registry import registry

    try:
        return bool(registry.get(code).hidden)
    except Exception:  # noqa: BLE001 - 规则已下线或注册表未加载时不影响读取
        return False


def _rule_row(task_id: str, result: RuleResult, *, updated_at: datetime | None = None) -> TaskRuleResult:
    payload = result.model_dump(by_alias=True, mode="json")
    return TaskRuleResult(
        task_id=task_id,
        rule_code=result.code,
        priority=result.priority.value if hasattr(result.priority, "value") else str(result.priority),
        execution_order=result.execution_order,
        status=result.status.value if hasattr(result.status, "value") else str(result.status),
        severity=result.severity.value if hasattr(result.severity, "value") else str(result.severity),
        executed_at=result.executed_at,
        finding_count=len(result.findings or []),
        result=payload,
        updated_at=updated_at or datetime.now(UTC),
    )


_DailyAggregateIdentity = tuple[str, str, str, str, str, int | None, date]


def _daily_aggregate_identity(aggregate: KpiDailyAggregateData) -> _DailyAggregateIdentity:
    return (
        aggregate.network_element_type,
        aggregate.source_rule_code,
        aggregate.measurement_unit_id,
        aggregate.metric_resource_id,
        aggregate.object_key or "__all__",
        aggregate.period_minutes,
        aggregate.data_date,
    )


def _daily_aggregate_row_values(aggregate: KpiDailyAggregateData) -> dict[str, Any]:
    created_at = _as_utc(aggregate.created_at) or datetime.now(UTC)
    return {
        "task_id": aggregate.task_id,
        "network_element_type": aggregate.network_element_type,
        "source_rule_code": aggregate.source_rule_code,
        "measurement_unit_id": aggregate.measurement_unit_id,
        "metric_resource_id": aggregate.metric_resource_id,
        "object_key": aggregate.object_key or "__all__",
        "period_minutes": aggregate.period_minutes,
        "data_date": aggregate.data_date,
        "raw_row_count": aggregate.raw_row_count,
        "point_count": aggregate.point_count,
        "valid_count": aggregate.valid_count,
        "zero_value_count": aggregate.zero_value_count,
        "empty_count": aggregate.empty_count,
        "not_applicable_count": aggregate.not_applicable_count,
        "parse_error_count": aggregate.parse_error_count,
        "non_finite_count": aggregate.non_finite_count,
        "invalid_time_count": aggregate.invalid_time_count,
        "unreadable_count": aggregate.unreadable_count,
        "has_unreadable": aggregate.has_unreadable,
        "value_sum": aggregate.value_sum,
        "value_min": aggregate.value_min,
        "value_max": aggregate.value_max,
        "value_latest": aggregate.value_latest,
        "latest_point_order": aggregate.latest_point_order,
        "first_valid_at": _as_utc(aggregate.first_valid_at),
        "last_valid_at": _as_utc(aggregate.last_valid_at),
        "numerator_sum": aggregate.numerator_sum,
        "denominator_sum": aggregate.denominator_sum,
        "numerator_count": aggregate.numerator_count,
        "denominator_count": aggregate.denominator_count,
        "paired_count": aggregate.paired_count,
        "zero_denominator_count": aggregate.zero_denominator_count,
        "both_zero_count": aggregate.both_zero_count,
        "raw_value_sum": aggregate.raw_value_sum,
        "raw_value_weight_sum": aggregate.raw_value_weight_sum,
        "raw_pair_count": aggregate.raw_pair_count,
        "source_files": list(aggregate.source_files),
        "primary_source_file": aggregate.primary_source_file,
        "created_at": created_at,
        "updated_at": _as_utc(aggregate.updated_at) or created_at,
    }


def _daily_aggregate_payload(row: TaskKpiMetricDailyAggregateV6) -> dict[str, Any]:
    return {
        "task_id": row.task_id,
        "network_element_type": row.network_element_type,
        "source_rule_code": row.source_rule_code,
        "measurement_unit_id": row.measurement_unit_id,
        "metric_resource_id": row.metric_resource_id,
        "object_key": row.object_key,
        "period_minutes": row.period_minutes,
        "data_date": row.data_date,
        "raw_row_count": row.raw_row_count,
        "point_count": row.point_count,
        "valid_count": row.valid_count,
        "zero_value_count": row.zero_value_count,
        "empty_count": row.empty_count,
        "not_applicable_count": row.not_applicable_count,
        "parse_error_count": row.parse_error_count,
        "non_finite_count": row.non_finite_count,
        "invalid_time_count": row.invalid_time_count,
        "unreadable_count": row.unreadable_count,
        "has_unreadable": row.has_unreadable,
        "value_sum": row.value_sum,
        "value_min": row.value_min,
        "value_max": row.value_max,
        "value_latest": row.value_latest,
        "latest_point_order": row.latest_point_order,
        "first_valid_at": _as_utc(row.first_valid_at),
        "last_valid_at": _as_utc(row.last_valid_at),
        "numerator_sum": row.numerator_sum,
        "denominator_sum": row.denominator_sum,
        "numerator_count": row.numerator_count,
        "denominator_count": row.denominator_count,
        "paired_count": row.paired_count,
        "zero_denominator_count": row.zero_denominator_count,
        "both_zero_count": row.both_zero_count,
        "raw_value_sum": row.raw_value_sum,
        "raw_value_weight_sum": row.raw_value_weight_sum,
        "raw_pair_count": row.raw_pair_count,
        "source_files": list(row.source_files or []),
        "primary_source_file": row.primary_source_file,
        "created_at": _as_utc(row.created_at),
        "updated_at": _as_utc(row.updated_at),
    }


def _apply_task_row(record: TaskRecord, task: InspectionTask) -> None:
    """把任务摘要写入任务行；运行字段（last_run_at/duration_ms）由发布快照显式带入。"""
    system = task.system
    record.name = task.name
    record.mode = task.mode.value
    record.status = task.status.value
    record.trigger = task.trigger.value
    record.package_kind = (task.package_kind or PackageKind.INSPECTION).value
    if system is not None:
        record.package_file = system.package_file
        record.customer = dict(system.customer)
        record.version = system.version
        if system.package_checksum:
            record.package_checksum = system.package_checksum
    record.stats = task.stats.model_dump(by_alias=True, mode="json")
    if task.completed_at is not None:
        record.completed_at = task.completed_at
    if task.last_run_at is not None:
        record.last_run_at = task.last_run_at
    if task.duration_ms is not None:
        record.duration_ms = task.duration_ms
    if task.preparation is not None:
        record.preparation = task.preparation.model_dump(by_alias=True, mode="json")


def _upsert_task_row(session: Session, task: InspectionTask) -> TaskRecord:
    record = session.get(TaskRecord, task.task_id)
    if record is None:
        record = TaskRecord(
            task_id=task.task_id,
            name=task.name,
            mode=task.mode.value,
            status=task.status.value,
            trigger=task.trigger.value,
            package_file=task.system.package_file if task.system is not None else "",
            customer={},
            stats={},
            package_kind=(task.package_kind or PackageKind.INSPECTION).value,
            created_at=task.created_at,
        )
        session.add(record)
        session.flush()
        record.created_at = task.created_at
    _apply_task_row(record, task)
    return record


def sync_task_row(task: InspectionTask) -> None:
    """父进程写 ``task.json`` 时同步任务行；不触碰规则结果与 KPI 点。"""
    with session_factory() as session:
        _upsert_task_row(session, task)
        session.commit()


def ensure_task_execution_row(
    *,
    task_id: str,
    name: str,
    mode: TaskMode,
    trigger: TaskTrigger,
    package_file: str,
    customer: dict[str, str],
    version: str | None,
    package_kind: PackageKind,
    rule_network_element_type: str | None,
    created_at: datetime,
) -> bool:
    """任务开始前确保任务行存在；已预留的在线任务保持原创建信息不变。

    任务范围快照通过外键依赖 ``tasks.task_id``。在线任务在排队时已有任务行，
    本地 CLI 任务则可能到执行阶段才首次落库；本函数只补齐缺失行，不覆盖已存在行。
    """
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is not None:
            return False
        session.add(
            TaskRecord(
                task_id=task_id,
                name=name,
                mode=mode.value,
                status=TaskStatus.RUNNING.value,
                trigger=trigger.value,
                package_file=package_file,
                customer=dict(customer),
                version=version,
                stats=dict(_EMPTY_STATS),
                package_kind=package_kind.value,
                rule_network_element_type=rule_network_element_type,
                created_at=created_at,
            )
        )
        session.commit()
        return True


def _validate_network_scope(network_element_type: str | None, *, allow_none: bool) -> None:
    if network_element_type is None:
        if allow_none:
            return
        raise KpiV6DataError("kpi_network_scope_required", "KPI 结果必须指定网元类型", 400)
    if not network_element_type or network_element_type in {"*", "COMMON", "PUBLIC"}:
        raise KpiV6DataError("invalid_network_element_type", "网元类型不能使用公共作用域", 400)


def save_task_scope_snapshots(
    *,
    rule_snapshot: RuleScopeSnapshotData,
    kpi_snapshot: KpiScopeSnapshotData,
) -> None:
    """在同一事务中替换任务规则与 KPI 范围快照。"""
    if rule_snapshot.task_id != kpi_snapshot.task_id:
        raise KpiV6DataError("task_scope_identity_mismatch", "规则与 KPI 快照任务不一致", 400)
    _validate_network_scope(rule_snapshot.network_element_type, allow_none=True)
    _validate_network_scope(kpi_snapshot.network_element_type, allow_none=not kpi_snapshot.items)

    with session_factory() as session:
        session.query(TaskRuleScopeItem).filter(TaskRuleScopeItem.task_id == rule_snapshot.task_id).delete()
        session.query(TaskRuleScopeSnapshot).filter(TaskRuleScopeSnapshot.task_id == rule_snapshot.task_id).delete()
        session.query(TaskKpiScopeItem).filter(TaskKpiScopeItem.task_id == kpi_snapshot.task_id).delete()
        session.query(TaskKpiScopeSnapshot).filter(TaskKpiScopeSnapshot.task_id == kpi_snapshot.task_id).delete()

        session.add(
            TaskRuleScopeSnapshot(
                task_id=rule_snapshot.task_id,
                network_element_type=rule_snapshot.network_element_type,
                assignment_revision=rule_snapshot.assignment_revision,
                registry_fingerprint=rule_snapshot.registry_fingerprint,
                trigger=rule_snapshot.trigger,
                source=rule_snapshot.source,
                frozen_at=rule_snapshot.frozen_at,
                snapshot_state=rule_snapshot.snapshot_state,
            )
        )
        for item in rule_snapshot.items:
            session.add(
                TaskRuleScopeItem(
                    task_id=rule_snapshot.task_id,
                    rule_code=item.rule_code,
                    rule_version=item.rule_version,
                    category=item.category,
                    priority=item.priority,
                    execution_order=item.execution_order,
                    assignment_snapshot=item.assignment_snapshot,
                )
            )

        session.add(
            TaskKpiScopeSnapshot(
                task_id=kpi_snapshot.task_id,
                network_element_type=kpi_snapshot.network_element_type,
                team_focus_revision=kpi_snapshot.team_focus_revision,
                config_fingerprint=kpi_snapshot.config_fingerprint,
                data_date=kpi_snapshot.data_date,
                frozen_at=kpi_snapshot.frozen_at,
                snapshot_payload=kpi_snapshot.snapshot_payload,
            )
        )
        for item in kpi_snapshot.items:
            if kpi_snapshot.network_element_type is None:
                raise KpiV6DataError("task_kpi_scope_network_missing", "KPI 快照有指标但缺少网元类型", 400)
            session.add(
                TaskKpiScopeItem(
                    task_id=kpi_snapshot.task_id,
                    network_element_type=kpi_snapshot.network_element_type,
                    measurement_unit_id=item.measurement_unit_id,
                    metric_resource_id=item.metric_resource_id,
                    metric_kind=item.metric_kind,
                    config_snapshot=item.config_snapshot,
                    scope_status=item.scope_status,
                )
            )
        session.flush()
        session.commit()


def get_rule_scope_snapshot(
    task_id: str,
    *,
    network_element_type: str | None,
) -> RuleScopeSnapshotData | None:
    """读取任务规则快照；任务或网元作用域不匹配时返回 None。"""
    _validate_network_scope(network_element_type, allow_none=True)
    with session_factory() as session:
        query = session.query(TaskRuleScopeSnapshot).filter(TaskRuleScopeSnapshot.task_id == task_id)
        if network_element_type is None:
            query = query.filter(TaskRuleScopeSnapshot.network_element_type.is_(None))
        else:
            query = query.filter(TaskRuleScopeSnapshot.network_element_type == network_element_type)
        row = query.one_or_none()
        if row is None:
            return None
        items = (
            session.query(TaskRuleScopeItem)
            .filter(TaskRuleScopeItem.task_id == task_id)
            .order_by(TaskRuleScopeItem.execution_order, TaskRuleScopeItem.rule_code)
            .all()
        )
        frozen_at = _as_utc(row.frozen_at)
        assert frozen_at is not None
        return RuleScopeSnapshotData(
            task_id=row.task_id,
            network_element_type=row.network_element_type,
            assignment_revision=row.assignment_revision,
            registry_fingerprint=row.registry_fingerprint,
            trigger=row.trigger,
            source=row.source,
            frozen_at=frozen_at,
            snapshot_state=row.snapshot_state,
            items=tuple(
                RuleScopeItemData(
                    rule_code=item.rule_code,
                    rule_version=item.rule_version,
                    category=item.category,
                    priority=item.priority,
                    execution_order=item.execution_order,
                    assignment_snapshot=dict(item.assignment_snapshot or {}),
                )
                for item in items
            ),
        )


def get_kpi_scope_snapshot(
    task_id: str,
    *,
    network_element_type: str | None,
) -> KpiScopeSnapshotData | None:
    """读取任务 KPI 快照；任务或网元作用域不匹配时返回 None。"""
    _validate_network_scope(network_element_type, allow_none=True)
    with session_factory() as session:
        query = session.query(TaskKpiScopeSnapshot).filter(TaskKpiScopeSnapshot.task_id == task_id)
        if network_element_type is None:
            query = query.filter(TaskKpiScopeSnapshot.network_element_type.is_(None))
        else:
            query = query.filter(TaskKpiScopeSnapshot.network_element_type == network_element_type)
        row = query.one_or_none()
        if row is None:
            return None
        items = (
            (
                session.query(TaskKpiScopeItem)
                .filter(
                    TaskKpiScopeItem.task_id == task_id,
                    TaskKpiScopeItem.network_element_type == network_element_type,
                )
                .order_by(TaskKpiScopeItem.measurement_unit_id, TaskKpiScopeItem.metric_resource_id)
                .all()
            )
            if network_element_type is not None
            else []
        )
        frozen_at = _as_utc(row.frozen_at)
        assert frozen_at is not None
        return KpiScopeSnapshotData(
            task_id=row.task_id,
            network_element_type=row.network_element_type,
            team_focus_revision=row.team_focus_revision,
            config_fingerprint=row.config_fingerprint,
            data_date=row.data_date,
            frozen_at=frozen_at,
            snapshot_payload=dict(row.snapshot_payload or {}),
            items=tuple(
                KpiScopeItemData(
                    measurement_unit_id=item.measurement_unit_id,
                    metric_resource_id=item.metric_resource_id,
                    metric_kind=item.metric_kind,
                    config_snapshot=dict(item.config_snapshot or {}),
                    scope_status=item.scope_status,
                )
                for item in items
            ),
        )


def _validate_result_scope(
    result: KpiMetricResultData,
    *,
    task_id: str,
    network_element_type: str,
    scope_ids: set[tuple[str, str]],
) -> None:
    identity = (result.measurement_unit_id, result.metric_resource_id)
    if result.task_id != task_id or result.network_element_type != network_element_type or identity not in scope_ids:
        raise KpiV6DataError(
            "kpi_result_scope_mismatch",
            "KPI 结果不属于任务冻结范围",
            409,
        )


def _validate_daily_aggregate_scope(
    aggregate: KpiDailyAggregateData,
    *,
    task_id: str,
    network_element_type: str,
    scope_ids: set[tuple[str, str]],
) -> None:
    identity = (aggregate.measurement_unit_id, aggregate.metric_resource_id)
    if (
        aggregate.task_id != task_id
        or aggregate.network_element_type != network_element_type
        or identity not in scope_ids
    ):
        raise KpiV6DataError(
            "kpi_daily_aggregate_scope_mismatch",
            "KPI 日聚合不属于任务冻结范围",
            409,
        )


def _upsert_daily_aggregates_in_session(
    session: Session,
    task_id: str,
    aggregates: Iterable[KpiDailyAggregateData],
) -> None:
    """按稳定身份更新已有日聚合；同批新增行延后 flush 以保留唯一约束校验。"""
    rows = list(aggregates)
    if any(row.task_id != task_id for row in rows):
        raise KpiV6DataError("kpi_daily_aggregate_task_mismatch", "KPI 日聚合任务不一致", 400)
    existing = {
        _daily_aggregate_identity_from_row(row): row
        for row in session.query(TaskKpiMetricDailyAggregateV6)
        .filter(TaskKpiMetricDailyAggregateV6.task_id == task_id)
        .all()
    }
    for aggregate in rows:
        values = _daily_aggregate_row_values(aggregate)
        identity = _daily_aggregate_identity(aggregate)
        row = existing.get(identity)
        if row is None:
            row = TaskKpiMetricDailyAggregateV6(**values)
            session.add(row)
            existing[identity] = row
            continue
        created_at = _as_utc(row.created_at) or values["created_at"]
        for field, value in values.items():
            setattr(row, field, value)
        row.created_at = created_at


def _daily_aggregate_identity_from_row(row: TaskKpiMetricDailyAggregateV6) -> _DailyAggregateIdentity:
    return (
        row.network_element_type,
        row.source_rule_code,
        row.measurement_unit_id,
        row.metric_resource_id,
        row.object_key,
        row.period_minutes,
        row.data_date,
    )


def upsert_kpi_daily_aggregates_v6(task_id: str, aggregates: Iterable[KpiDailyAggregateData]) -> None:
    """按复合身份批量新增或覆盖任务 KPI 日聚合。"""
    with session_factory() as session:
        _upsert_daily_aggregates_in_session(session, task_id, aggregates)
        session.commit()


def replace_kpi_daily_aggregates_v6(
    task_id: str,
    aggregates: Iterable[KpiDailyAggregateData],
    *,
    source_rule_codes: set[str] | None = None,
) -> None:
    """原子替换任务日聚合；指定来源规则时只清理这些规则的行。"""
    rows = list(aggregates)
    if any(row.task_id != task_id for row in rows):
        raise KpiV6DataError("kpi_daily_aggregate_task_mismatch", "KPI 日聚合任务不一致", 400)
    with session_factory() as session:
        query = session.query(TaskKpiMetricDailyAggregateV6).filter(TaskKpiMetricDailyAggregateV6.task_id == task_id)
        if source_rule_codes is not None:
            if any(row.source_rule_code not in source_rule_codes for row in rows):
                raise KpiV6DataError(
                    "kpi_daily_aggregate_source_rule_mismatch",
                    "KPI 日聚合来源规则不在替换范围内",
                    400,
                )
            if source_rule_codes:
                query = query.filter(TaskKpiMetricDailyAggregateV6.source_rule_code.in_(source_rule_codes))
            else:
                query = query.filter(TaskKpiMetricDailyAggregateV6.id < 0)
        query.delete(synchronize_session=False)
        _upsert_daily_aggregates_in_session(session, task_id, rows)
        session.commit()


def list_kpi_daily_aggregates_v6(
    task_id: str,
    *,
    network_element_type: str,
    source_rule_code: str | None = None,
    measurement_unit_id: str | None = None,
    metric_resource_id: str | None = None,
    object_key: str | None = None,
    period_minutes: int | None | object = _UNSET,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """按任务作用域读取日聚合；日期上下界均为包含语义。"""
    _validate_network_scope(network_element_type, allow_none=False)
    with session_factory() as session:
        query = session.query(TaskKpiMetricDailyAggregateV6).filter(
            TaskKpiMetricDailyAggregateV6.task_id == task_id,
            TaskKpiMetricDailyAggregateV6.network_element_type == network_element_type,
        )
        if source_rule_code is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.source_rule_code == source_rule_code)
        if measurement_unit_id is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.measurement_unit_id == measurement_unit_id)
        if metric_resource_id is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.metric_resource_id == metric_resource_id)
        if object_key is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.object_key == (object_key or "__all__"))
        if period_minutes is not _UNSET:
            if period_minutes is None:
                query = query.filter(TaskKpiMetricDailyAggregateV6.period_minutes.is_(None))
            else:
                query = query.filter(TaskKpiMetricDailyAggregateV6.period_minutes == int(period_minutes))
        if start_date is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.data_date >= start_date)
        if end_date is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.data_date <= end_date)
        rows = query.order_by(
            TaskKpiMetricDailyAggregateV6.data_date,
            TaskKpiMetricDailyAggregateV6.id,
        ).all()
        return [_daily_aggregate_payload(row) for row in rows]


def list_kpi_daily_aggregates_v6_for_tasks(
    task_ids: Iterable[str],
    *,
    network_element_type: str,
    source_rule_code: str | None = None,
    measurement_unit_id: str | None = None,
    metric_resource_id: str | None = None,
    object_key: str | None = None,
    period_minutes: int | None | object = _UNSET,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """一次查询多个任务的同维度日聚合，并按 task_id 分组返回。"""
    _validate_network_scope(network_element_type, allow_none=False)
    ids = sorted({str(task_id) for task_id in task_ids if task_id})
    if not ids:
        return {}
    with session_factory() as session:
        query = session.query(TaskKpiMetricDailyAggregateV6).filter(
            TaskKpiMetricDailyAggregateV6.task_id.in_(ids),
            TaskKpiMetricDailyAggregateV6.network_element_type == network_element_type,
        )
        if source_rule_code is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.source_rule_code == source_rule_code)
        if measurement_unit_id is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.measurement_unit_id == measurement_unit_id)
        if metric_resource_id is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.metric_resource_id == metric_resource_id)
        if object_key is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.object_key == (object_key or "__all__"))
        if period_minutes is not _UNSET:
            if period_minutes is None:
                query = query.filter(TaskKpiMetricDailyAggregateV6.period_minutes.is_(None))
            else:
                query = query.filter(TaskKpiMetricDailyAggregateV6.period_minutes == int(period_minutes))
        if start_date is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.data_date >= start_date)
        if end_date is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.data_date <= end_date)
        rows = query.order_by(
            TaskKpiMetricDailyAggregateV6.task_id,
            TaskKpiMetricDailyAggregateV6.data_date,
            TaskKpiMetricDailyAggregateV6.id,
        ).all()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row.task_id, []).append(_daily_aggregate_payload(row))
    return grouped


def list_kpi_history_candidates(
    task_ids: Iterable[str],
    *,
    network_element_type: str,
    measurement_unit_id: str,
    metric_resource_id: str,
) -> list[KpiHistoryCandidateData]:
    """批量读取同网元、同测量单元和同指标的历史候选身份。"""
    _validate_network_scope(network_element_type, allow_none=False)
    ids = sorted({str(task_id) for task_id in task_ids if task_id})
    if not ids:
        return []
    with session_factory() as session:
        rows = (
            session.query(
                TaskRecord.task_id,
                TaskRecord.version,
                TaskKpiMetricResultV6.source_rule_code,
            )
            .join(TaskKpiScopeSnapshot, TaskKpiScopeSnapshot.task_id == TaskRecord.task_id)
            .join(TaskKpiMetricResultV6, TaskKpiMetricResultV6.task_id == TaskRecord.task_id)
            .filter(
                TaskRecord.task_id.in_(ids),
                TaskKpiScopeSnapshot.network_element_type == network_element_type,
                TaskKpiMetricResultV6.network_element_type == network_element_type,
                TaskKpiMetricResultV6.measurement_unit_id == measurement_unit_id,
                TaskKpiMetricResultV6.metric_resource_id == metric_resource_id,
            )
            .all()
        )
    by_task = {
        row.task_id: KpiHistoryCandidateData(
            task_id=row.task_id,
            version=row.version,
            source_rule_code=row.source_rule_code,
        )
        for row in rows
    }
    return [by_task[task_id] for task_id in ids if task_id in by_task]


def list_kpi_daily_aggregate_task_ids_v6(
    task_ids: Iterable[str],
    *,
    network_element_type: str,
    source_rule_code: str | None = None,
) -> set[str]:
    """返回已有日聚合的任务 ID 集合，用于区分无数据和维度不匹配。"""
    _validate_network_scope(network_element_type, allow_none=False)
    ids = sorted({str(task_id) for task_id in task_ids if task_id})
    if not ids:
        return set()
    with session_factory() as session:
        query = session.query(TaskKpiMetricDailyAggregateV6.task_id).filter(
            TaskKpiMetricDailyAggregateV6.task_id.in_(ids),
            TaskKpiMetricDailyAggregateV6.network_element_type == network_element_type,
        )
        if source_rule_code is not None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.source_rule_code == source_rule_code)
        return {str(task_id) for (task_id,) in query.distinct().all()}


def get_kpi_daily_aggregate_value_v6(
    task_id: str,
    *,
    aggregation: str,
    network_element_type: str,
    source_rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    object_key: str,
    period_minutes: int | None,
    data_date: date,
) -> float | None:
    """从固化日统计确定性重算 latest/mean/sum/max/min。"""
    if aggregation not in {"latest", "mean", "sum", "max", "min"}:
        raise ValueError(f"unsupported KPI daily aggregation: {aggregation}")
    with session_factory() as session:
        query = session.query(TaskKpiMetricDailyAggregateV6).filter(
            TaskKpiMetricDailyAggregateV6.task_id == task_id,
            TaskKpiMetricDailyAggregateV6.network_element_type == network_element_type,
            TaskKpiMetricDailyAggregateV6.source_rule_code == source_rule_code,
            TaskKpiMetricDailyAggregateV6.measurement_unit_id == measurement_unit_id,
            TaskKpiMetricDailyAggregateV6.metric_resource_id == metric_resource_id,
            TaskKpiMetricDailyAggregateV6.object_key == (object_key or "__all__"),
            TaskKpiMetricDailyAggregateV6.data_date == data_date,
        )
        if period_minutes is None:
            query = query.filter(TaskKpiMetricDailyAggregateV6.period_minutes.is_(None))
        else:
            query = query.filter(TaskKpiMetricDailyAggregateV6.period_minutes == period_minutes)
        row = query.one_or_none()
        if row is None or row.valid_count <= 0:
            return None
        if aggregation == "latest":
            return row.value_latest
        if aggregation == "mean":
            return None if row.value_sum is None else row.value_sum / row.valid_count
        if aggregation == "sum":
            return row.value_sum
        if aggregation == "max":
            return row.value_max
        return row.value_min


def _point_file_from_row(row: TaskKpiPointFile) -> KpiPointFileData:
    return KpiPointFileData(
        file_id=row.file_id,
        generation_id=row.generation_id,
        task_id=row.task_id,
        network_element_type=row.network_element_type,
        source_rule_code=row.source_rule_code,
        measurement_unit_id=row.measurement_unit_id,
        metric_resource_id=row.metric_resource_id,
        partition_key=row.partition_key,
        data_date=row.data_date,
        relative_path=row.relative_path,
        sha256=row.sha256,
        byte_count=row.byte_count,
        row_count=row.row_count,
        row_group_count=row.row_group_count,
        min_measured_at=_as_utc(row.min_measured_at),
        max_measured_at=_as_utc(row.max_measured_at),
        min_object_key=row.min_object_key,
        max_object_key=row.max_object_key,
        created_at=_as_utc(row.created_at) or datetime.now(UTC),
        purged_at=_as_utc(row.purged_at),
    )


def _point_generation_from_row(
    row: TaskKpiPointGeneration,
    *,
    files: Iterable[TaskKpiPointFile] = (),
) -> KpiPointGenerationData:
    return KpiPointGenerationData(
        generation_id=row.generation_id,
        task_id=row.task_id,
        network_element_type=row.network_element_type,
        source_rule_code=row.source_rule_code,
        owner_key=row.owner_key,
        rule_version=row.rule_version,
        generation_seq=row.generation_seq,
        status=row.status,
        manifest_path=row.manifest_path,
        manifest_digest=row.manifest_digest,
        schema_version=row.schema_version,
        file_count=row.file_count,
        point_count=row.point_count,
        byte_count=row.byte_count,
        min_measured_at=_as_utc(row.min_measured_at),
        max_measured_at=_as_utc(row.max_measured_at),
        failure_reason=row.failure_reason,
        files_purged_at=_as_utc(row.files_purged_at),
        created_at=_as_utc(row.created_at) or datetime.now(UTC),
        validated_at=_as_utc(row.validated_at),
        activated_at=_as_utc(row.activated_at),
        superseded_at=_as_utc(row.superseded_at),
        cleaned_at=_as_utc(row.cleaned_at),
        files=tuple(_point_file_from_row(item) for item in files),
    )


def get_active_kpi_point_generation_v6(
    task_id: str,
    *,
    network_element_type: str,
    source_rule_code: str,
) -> KpiPointGenerationData | None:
    """只查 SQLite 读取 scope 的 active generation 与文件清单。"""
    _validate_network_scope(network_element_type, allow_none=False)
    with session_factory() as session:
        generation = (
            session.query(TaskKpiPointGeneration)
            .filter(
                TaskKpiPointGeneration.task_id == task_id,
                TaskKpiPointGeneration.network_element_type == network_element_type,
                TaskKpiPointGeneration.source_rule_code == source_rule_code,
                TaskKpiPointGeneration.status == "active",
            )
            .one_or_none()
        )
        if generation is None:
            return None
        files = (
            session.query(TaskKpiPointFile)
            .filter(TaskKpiPointFile.generation_id == generation.generation_id)
            .order_by(TaskKpiPointFile.file_id)
            .all()
        )
        return _point_generation_from_row(generation, files=files)


def list_active_kpi_point_source_rules_v6(
    task_id: str,
    *,
    network_element_type: str,
) -> frozenset[str]:
    """返回任务网元作用域内已有 active generation 的来源规则集合。"""
    _validate_network_scope(network_element_type, allow_none=False)
    with session_factory() as session:
        rows = (
            session.query(TaskKpiPointGeneration.source_rule_code)
            .filter(
                TaskKpiPointGeneration.task_id == task_id,
                TaskKpiPointGeneration.network_element_type == network_element_type,
                TaskKpiPointGeneration.status == "active",
            )
            .distinct()
            .all()
        )
        return frozenset(str(row[0]) for row in rows)


def _validate_point_generation_scope(
    generation: KpiPointGenerationData,
    *,
    task_id: str,
    network_element_type: str,
    scope_ids: set[tuple[str, str]],
) -> None:
    if (
        generation.task_id != task_id
        or generation.network_element_type != network_element_type
        or not generation.source_rule_code
    ):
        raise KpiV6DataError(
            "kpi_point_generation_scope_mismatch",
            "KPI 点 generation 不属于任务冻结范围",
            409,
        )
    files = tuple(generation.files)
    if generation.file_count != len(files) or generation.point_count != sum(item.row_count for item in files):
        raise KpiV6DataError(
            "kpi_point_generation_manifest_mismatch",
            "KPI 点 generation 清单计数不一致",
            409,
        )
    if generation.byte_count != sum(item.byte_count for item in files):
        raise KpiV6DataError(
            "kpi_point_generation_manifest_mismatch",
            "KPI 点 generation 字节数不一致",
            409,
        )
    expected_prefix = f"kpi/points/{generation.generation_id}/"
    if generation.manifest_path != f"{expected_prefix}manifest.json":
        raise KpiV6DataError(
            "kpi_point_generation_path_invalid",
            "KPI 点 generation manifest 路径非法",
            409,
        )
    seen_file_ids: set[str] = set()
    seen_paths: set[str] = set()
    for item in files:
        identity = (item.measurement_unit_id, item.metric_resource_id)
        if (
            item.generation_id != generation.generation_id
            or item.task_id != task_id
            or item.network_element_type != network_element_type
            or item.source_rule_code != generation.source_rule_code
            or identity not in scope_ids
        ):
            raise KpiV6DataError(
                "kpi_point_file_scope_mismatch",
                "KPI 点文件不属于 generation 冻结范围",
                409,
            )
        if item.file_id in seen_file_ids or item.relative_path in seen_paths:
            raise KpiV6DataError(
                "kpi_point_file_duplicate",
                "KPI 点文件标识或路径重复",
                409,
            )
        seen_file_ids.add(item.file_id)
        seen_paths.add(item.relative_path)
        relative = item.relative_path
        if (
            not relative.startswith(expected_prefix)
            or relative.startswith("/")
            or "\\" in relative
            or "\x00" in relative
            or any(part in {"", ".", ".."} for part in relative.split("/"))
        ):
            raise KpiV6DataError(
                "kpi_point_generation_path_invalid",
                "KPI 点 generation 文件路径非法",
                409,
            )


def publish_kpi_v6_snapshot(
    task: InspectionTask,
    *,
    metric_results: Iterable[KpiMetricResultData],
    daily_aggregates: Iterable[KpiDailyAggregateData],
    point_generations: Iterable[KpiPointGenerationData] = (),
    replace_source_rule_codes: set[str] | None = None,
) -> None:
    """单事务发布 v6 KPI generation、最终结果、日聚合与任务摘要。

    ``replace_source_rule_codes`` 为 None 时全量替换；否则只替换给定来源规则的
    结果与日聚合，用于单规则或增量重跑。
    """
    results = list(metric_results)
    aggregates = list(daily_aggregates)
    generations = list(point_generations)
    with session_factory() as session:
        snapshot = session.get(TaskKpiScopeSnapshot, task.task_id)
        if snapshot is None:
            raise KpiV6DataError(
                "task_result_requires_rebuild",
                "旧任务没有 v6 KPI 快照，请按当前配置重建",
                409,
            )
        network_element_type = snapshot.network_element_type
        if network_element_type is None:
            _validate_network_scope(network_element_type, allow_none=False)
        assert network_element_type is not None
        scope_rows = (
            session.query(TaskKpiScopeItem)
            .filter(
                TaskKpiScopeItem.task_id == task.task_id,
                TaskKpiScopeItem.network_element_type == network_element_type,
            )
            .all()
        )
        scope_ids = {(row.measurement_unit_id, row.metric_resource_id) for row in scope_rows}
        for result in results:
            _validate_result_scope(
                result,
                task_id=task.task_id,
                network_element_type=network_element_type,
                scope_ids=scope_ids,
            )
        for aggregate in aggregates:
            _validate_daily_aggregate_scope(
                aggregate,
                task_id=task.task_id,
                network_element_type=network_element_type,
                scope_ids=scope_ids,
            )
        generation_scopes: set[tuple[str, str]] = set()
        generation_ids: set[str] = set()
        for generation in generations:
            _validate_point_generation_scope(
                generation,
                task_id=task.task_id,
                network_element_type=network_element_type,
                scope_ids=scope_ids,
            )
            generation_scope = (generation.network_element_type, generation.source_rule_code)
            if generation_scope in generation_scopes or generation.generation_id in generation_ids:
                raise KpiV6DataError(
                    "kpi_point_generation_duplicate",
                    "同一发布批次不能重复 generation scope 或 ID",
                    409,
                )
            generation_scopes.add(generation_scope)
            generation_ids.add(generation.generation_id)
        if replace_source_rule_codes is not None:
            allowed_codes = set(replace_source_rule_codes)
            if any(result.source_rule_code not in allowed_codes for result in results) or any(
                aggregate.source_rule_code not in allowed_codes for aggregate in aggregates
            ):
                raise KpiV6DataError(
                    "kpi_incremental_publish_scope_mismatch",
                    "增量发布的行必须属于待替换来源规则",
                    409,
                )
            if any(generation.source_rule_code not in allowed_codes for generation in generations):
                raise KpiV6DataError(
                    "kpi_incremental_publish_scope_mismatch",
                    "增量发布的 generation 必须属于待替换来源规则",
                    409,
                )

        _upsert_task_row(session, task)
        now = datetime.now(UTC)
        if replace_source_rule_codes is None:
            active_generations = (
                session.query(TaskKpiPointGeneration)
                .filter(
                    TaskKpiPointGeneration.task_id == task.task_id,
                    TaskKpiPointGeneration.network_element_type == network_element_type,
                    TaskKpiPointGeneration.status == "active",
                )
                .all()
            )
            for active_generation in active_generations:
                generation_scope = (
                    active_generation.network_element_type,
                    active_generation.source_rule_code,
                )
                if generation_scope not in generation_scopes:
                    active_generation.status = "superseded"
                    active_generation.superseded_at = now
            session.flush()

        for generation in generations:
            active = (
                session.query(TaskKpiPointGeneration)
                .filter(
                    TaskKpiPointGeneration.task_id == task.task_id,
                    TaskKpiPointGeneration.network_element_type == network_element_type,
                    TaskKpiPointGeneration.source_rule_code == generation.source_rule_code,
                    TaskKpiPointGeneration.status == "active",
                )
                .one_or_none()
            )
            if active is not None and active.manifest_digest == generation.manifest_digest:
                continue
            existing_generation = session.get(TaskKpiPointGeneration, generation.generation_id)
            if existing_generation is not None:
                raise KpiV6DataError(
                    "kpi_point_generation_conflict",
                    "KPI 点 generation ID 已存在",
                    409,
                )
            if active is not None:
                active.status = "superseded"
                active.superseded_at = now
                session.flush()

            row = TaskKpiPointGeneration(
                generation_id=generation.generation_id,
                task_id=generation.task_id,
                network_element_type=generation.network_element_type,
                source_rule_code=generation.source_rule_code,
                owner_key=generation.owner_key,
                rule_version=generation.rule_version,
                generation_seq=generation.generation_seq,
                status="active",
                manifest_path=generation.manifest_path,
                manifest_digest=generation.manifest_digest,
                schema_version=generation.schema_version,
                file_count=generation.file_count,
                point_count=generation.point_count,
                byte_count=generation.byte_count,
                min_measured_at=_as_utc(generation.min_measured_at),
                max_measured_at=_as_utc(generation.max_measured_at),
                failure_reason=generation.failure_reason,
                files_purged_at=_as_utc(generation.files_purged_at),
                created_at=_as_utc(generation.created_at) or now,
                validated_at=_as_utc(generation.validated_at) or now,
                activated_at=now,
                superseded_at=None,
                cleaned_at=None,
            )
            session.add(row)
            for item in generation.files:
                session.add(
                    TaskKpiPointFile(
                        file_id=item.file_id,
                        generation_id=item.generation_id,
                        task_id=item.task_id,
                        network_element_type=item.network_element_type,
                        source_rule_code=item.source_rule_code,
                        measurement_unit_id=item.measurement_unit_id,
                        metric_resource_id=item.metric_resource_id,
                        partition_key=item.partition_key,
                        data_date=item.data_date,
                        relative_path=item.relative_path,
                        sha256=item.sha256,
                        byte_count=item.byte_count,
                        row_count=item.row_count,
                        row_group_count=item.row_group_count,
                        min_measured_at=_as_utc(item.min_measured_at),
                        max_measured_at=_as_utc(item.max_measured_at),
                        min_object_key=item.min_object_key,
                        max_object_key=item.max_object_key,
                        created_at=_as_utc(item.created_at) or now,
                        purged_at=_as_utc(item.purged_at),
                    )
                )
            session.flush()

        result_delete = session.query(TaskKpiMetricResultV6).filter(TaskKpiMetricResultV6.task_id == task.task_id)
        aggregate_delete = session.query(TaskKpiMetricDailyAggregateV6).filter(
            TaskKpiMetricDailyAggregateV6.task_id == task.task_id
        )
        if replace_source_rule_codes is None:
            result_delete.delete()
            aggregate_delete.delete()
        elif replace_source_rule_codes:
            codes = sorted(replace_source_rule_codes)
            result_delete.filter(TaskKpiMetricResultV6.source_rule_code.in_(codes)).delete(synchronize_session=False)
            aggregate_delete.filter(TaskKpiMetricDailyAggregateV6.source_rule_code.in_(codes)).delete(
                synchronize_session=False
            )

        for result in results:
            session.add(
                TaskKpiMetricResultV6(
                    task_id=result.task_id,
                    network_element_type=result.network_element_type,
                    measurement_unit_id=result.measurement_unit_id,
                    metric_resource_id=result.metric_resource_id,
                    source_rule_code=result.source_rule_code,
                    decision=result.decision,
                    special_state=result.special_state,
                    yesterday_trend=result.yesterday_trend,
                    needs_attention_group=result.needs_attention_group,
                    today_value=result.today_value,
                    yesterday_value=result.yesterday_value,
                    change=result.change,
                    unit=result.unit,
                    importance=result.importance,
                    reason=result.reason,
                    effective_point_count=result.effective_point_count,
                    result_payload=result.result_payload,
                    result_fingerprint=result.result_fingerprint,
                    published_at=result.published_at,
                )
            )
        session.flush()
        _upsert_daily_aggregates_in_session(session, task.task_id, aggregates)
        session.flush()
        latest_measured_at = (
            session.query(func.max(TaskKpiPointGeneration.max_measured_at))
            .filter(
                TaskKpiPointGeneration.task_id == task.task_id,
                TaskKpiPointGeneration.network_element_type == network_element_type,
                TaskKpiPointGeneration.status == "active",
            )
            .scalar()
        )
        snapshot.latest_measured_at = _as_utc(latest_measured_at)
        session.commit()


def _metric_result_payload(row: TaskKpiMetricResultV6) -> dict[str, Any]:
    return {
        "task_id": row.task_id,
        "network_element_type": row.network_element_type,
        "measurement_unit_id": row.measurement_unit_id,
        "metric_resource_id": row.metric_resource_id,
        "source_rule_code": row.source_rule_code,
        "decision": row.decision,
        "special_state": row.special_state,
        "yesterday_trend": row.yesterday_trend,
        "needs_attention_group": row.needs_attention_group,
        "today_value": row.today_value,
        "yesterday_value": row.yesterday_value,
        "change": row.change,
        "unit": row.unit,
        "importance": row.importance,
        "reason": row.reason,
        "effective_point_count": row.effective_point_count,
        "result_payload": dict(row.result_payload or {}),
        "result_fingerprint": row.result_fingerprint,
        "published_at": _as_utc(row.published_at),
    }


def list_kpi_metric_results_v6(
    task_id: str,
    *,
    network_element_type: str,
) -> list[dict[str, Any]]:
    """读取任务内指定网元类型的全部 v6 指标最终判定。"""
    _validate_network_scope(network_element_type, allow_none=False)
    with session_factory() as session:
        rows = (
            session.query(TaskKpiMetricResultV6)
            .filter(
                TaskKpiMetricResultV6.task_id == task_id,
                TaskKpiMetricResultV6.network_element_type == network_element_type,
            )
            .order_by(TaskKpiMetricResultV6.id)
            .all()
        )
        return [_metric_result_payload(row) for row in rows]


def get_kpi_metric_result_v6(
    task_id: str,
    *,
    network_element_type: str,
    measurement_unit_id: str,
    metric_resource_id: str,
) -> dict[str, Any] | None:
    """按完整复合身份读取单条 v6 指标最终判定。"""
    _validate_network_scope(network_element_type, allow_none=False)
    with session_factory() as session:
        row = (
            session.query(TaskKpiMetricResultV6)
            .filter(
                TaskKpiMetricResultV6.task_id == task_id,
                TaskKpiMetricResultV6.network_element_type == network_element_type,
                TaskKpiMetricResultV6.measurement_unit_id == measurement_unit_id,
                TaskKpiMetricResultV6.metric_resource_id == metric_resource_id,
            )
            .one_or_none()
        )
        return _metric_result_payload(row) if row is not None else None


def _kpi_scope_metric_name(
    row: TaskKpiScopeItem,
    resource_map: dict[str, KpiV6MeasurementResource],
) -> str:
    """优先使用任务冻结名称，缺失时回退当前资源目录和稳定 ID。"""
    config_name = (row.config_snapshot or {}).get("name_zh")
    if isinstance(config_name, str) and config_name.strip():
        return config_name
    resource = resource_map.get(row.metric_resource_id)
    if resource is not None and resource.name_zh.strip():
        return resource.name_zh
    return row.metric_resource_id


def get_kpi_workbench_source_data(
    task_id: str,
    *,
    include_latest_measured_at: bool = False,
) -> KpiWorkbenchSourceData | None:
    """读取工作台所需的冻结范围、共享关注、来源名称与最终判定。

    任务不存在返回 ``None``；任务存在但缺少 KPI 快照时以
    ``snapshot_present=False`` 返回，由服务层统一映射为重建提示。最新测量
    时间只供任务汇总使用，按需从 active generation 汇总，不读取快照列。
    """
    with session_factory() as session:
        task = session.get(TaskRecord, task_id)
        if task is None:
            return None

        snapshot = session.get(TaskKpiScopeSnapshot, task_id)
        customer = task.customer if isinstance(task.customer, dict) else {}
        customer_type = customer.get("product")
        # KPI 作用域只由巡检包 product 决定；日志补充包的规则适用类型不得兜底为 KPI 类型。
        network_element_type = (
            snapshot.network_element_type
            if snapshot is not None
            else (str(customer_type).strip().upper() if customer_type else None)
        )

        business_rule_count = (
            session.query(func.count(TaskRuleScopeItem.id)).filter(TaskRuleScopeItem.task_id == task_id).scalar() or 0
        )
        if snapshot is None:
            return KpiWorkbenchSourceData(
                task_id=task_id,
                network_element_type=network_element_type,
                snapshot_present=False,
                team_focus_revision=0,
                data_date=None,
                frozen_at=None,
                snapshot_payload={},
                scope_items=(),
                focus_items=(),
                metric_results=(),
                latest_measured_at=None,
                business_rule_count=int(business_rule_count),
            )

        scope_query = session.query(TaskKpiScopeItem).filter(TaskKpiScopeItem.task_id == task_id)
        result_query = session.query(TaskKpiMetricResultV6).filter(TaskKpiMetricResultV6.task_id == task_id)
        unit_map: dict[str, KpiV6MeasurementUnit] = {}
        resource_map: dict[str, KpiV6MeasurementResource] = {}
        focus_rows: list[KpiTeamFocusItem] = []
        if network_element_type is not None:
            scope_query = scope_query.filter(TaskKpiScopeItem.network_element_type == network_element_type)
            result_query = result_query.filter(TaskKpiMetricResultV6.network_element_type == network_element_type)
            unit_map = {
                row.measurement_unit_id: row
                for row in session.query(KpiV6MeasurementUnit)
                .filter(KpiV6MeasurementUnit.network_element_type == network_element_type)
                .all()
            }
            resource_map = {
                row.resource_id: row
                for row in session.query(KpiV6MeasurementResource)
                .filter(KpiV6MeasurementResource.network_element_type == network_element_type)
                .all()
            }
            focus_rows = (
                session.query(KpiTeamFocusItem)
                .filter(KpiTeamFocusItem.network_element_type == network_element_type)
                .order_by(
                    KpiTeamFocusItem.measurement_unit_id,
                    KpiTeamFocusItem.metric_resource_id,
                )
                .all()
            )

        scope_rows = scope_query.order_by(
            TaskKpiScopeItem.measurement_unit_id,
            TaskKpiScopeItem.metric_resource_id,
        ).all()
        snapshot_payload = dict(snapshot.snapshot_payload or {})
        frozen_enabled_unit_ids_raw = snapshot_payload.get("enabled_measurement_unit_ids")
        frozen_enabled_unit_ids = (
            {str(value) for value in frozen_enabled_unit_ids_raw if str(value).strip()}
            if isinstance(frozen_enabled_unit_ids_raw, list)
            else None
        )
        scope_items = tuple(
            KpiWorkbenchScopeItemData(
                measurement_unit_id=row.measurement_unit_id,
                measurement_unit_name=(
                    unit_map[row.measurement_unit_id].name_zh
                    if row.measurement_unit_id in unit_map
                    else row.measurement_unit_id
                ),
                # 历史工作台只认任务启动时冻结的启用测量单元，不读取当前启停状态。
                measurement_unit_enabled=(
                    row.measurement_unit_id in frozen_enabled_unit_ids if frozen_enabled_unit_ids is not None else True
                ),
                metric_resource_id=row.metric_resource_id,
                metric_name=_kpi_scope_metric_name(row, resource_map),
                metric_kind=row.metric_kind,
                config_snapshot=dict(row.config_snapshot or {}),
                scope_status=row.scope_status,
            )
            for row in scope_rows
        )
        focus_items = tuple(
            KpiWorkbenchFocusItemData(
                measurement_unit_id=row.measurement_unit_id,
                measurement_unit_name=(
                    unit_map[row.measurement_unit_id].name_zh
                    if row.measurement_unit_id in unit_map
                    else row.measurement_unit_id
                ),
                measurement_unit_enabled=(
                    unit_map[row.measurement_unit_id].inspection_enabled
                    if row.measurement_unit_id in unit_map
                    else False
                ),
                metric_resource_id=row.metric_resource_id,
                metric_name=(
                    resource_map[row.metric_resource_id].name_zh
                    if row.metric_resource_id in resource_map
                    else row.metric_resource_id
                ),
            )
            for row in focus_rows
        )
        frozen_at = _as_utc(snapshot.frozen_at)
        assert frozen_at is not None
        latest_measured_at = None
        if include_latest_measured_at:
            latest_query = session.query(func.max(TaskKpiPointGeneration.max_measured_at)).filter(
                TaskKpiPointGeneration.task_id == task_id,
                TaskKpiPointGeneration.status == "active",
            )
            if network_element_type is not None:
                latest_query = latest_query.filter(
                    TaskKpiPointGeneration.network_element_type == network_element_type,
                )
            latest_measured_at = _as_utc(latest_query.scalar())
        return KpiWorkbenchSourceData(
            task_id=task_id,
            network_element_type=network_element_type,
            snapshot_present=True,
            team_focus_revision=snapshot.team_focus_revision,
            data_date=snapshot.data_date,
            frozen_at=frozen_at,
            snapshot_payload=snapshot_payload,
            scope_items=scope_items,
            focus_items=focus_items,
            metric_results=tuple(_metric_result_payload(row) for row in result_query.all()),
            latest_measured_at=latest_measured_at,
            business_rule_count=int(business_rule_count),
        )


def publish_snapshot(
    task: InspectionTask,
    *,
    rule_results: Iterable[RuleResult],
) -> None:
    """单事务整批替换本任务的规则结果，并同步任务行。"""
    results = list(rule_results)
    with session_factory() as session:
        _upsert_task_row(session, task)
        session.query(TaskRuleResult).filter(TaskRuleResult.task_id == task.task_id).delete()
        for result in results:
            session.add(_rule_row(task.task_id, result))
        session.commit()


def save_run_start(task_id: str, started_at: datetime) -> None:
    """任务运行开始：写 ``last_run_at`` 并清空 ``duration_ms``；任务行不存在时忽略。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None:
            return
        record.last_run_at = started_at
        record.duration_ms = None
        session.commit()


def save_run_end(
    task_id: str,
    *,
    status: TaskStatus,
    completed_at: datetime | None,
    duration_ms: int | None,
) -> None:
    """任务运行结束：写终态、结束时刻与耗时；任务行不存在时忽略。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None:
            return
        record.status = status.value
        record.completed_at = completed_at
        record.duration_ms = duration_ms
        session.commit()


def get_run_fields(task_id: str) -> tuple[datetime | None, int | None, str | None]:
    """返回任务行的 ``(last_run_at, duration_ms, package_checksum)``。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None:
            return None, None, None
        return _as_utc(record.last_run_at), record.duration_ms, record.package_checksum


def task_exists(task_id: str) -> bool:
    """任务行是否存在；用于区分「现场已清理」与「任务不存在」。"""
    with session_factory() as session:
        return session.get(TaskRecord, task_id) is not None


def get_package_file(task_id: str) -> str | None:
    """任务行记录的原始包文件名；恢复现场时按该名称写回。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None or not record.package_file:
            return None
        return record.package_file


@dataclass(frozen=True, slots=True)
class TaskIdentity:
    """同名任务恢复所需的任务首次创建身份。"""

    package_kind: PackageKind
    product: str | None
    rule_network_element_type: str | None


def get_task_identity(task_id: str) -> TaskIdentity | None:
    """返回兼容读取后的任务包类型与规范化网元类型，避免 API 直接访问持久化模型。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None:
            return None
        raw_kind = getattr(record, "package_kind", None) or PackageKind.INSPECTION.value
        try:
            package_kind = PackageKind(str(raw_kind))
        except ValueError:
            package_kind = PackageKind.INSPECTION
        customer = record.customer if isinstance(record.customer, dict) else {}
        raw_product = customer.get("product")
        if raw_product is None:
            product = None
        else:
            product = str(raw_product).strip().upper() or None
        raw_rule_type = getattr(record, "rule_network_element_type", None)
        rule_network_element_type = str(raw_rule_type).strip().upper() if raw_rule_type else None
        if package_kind == PackageKind.INSPECTION and rule_network_element_type is None:
            rule_network_element_type = product
        return TaskIdentity(
            package_kind=package_kind,
            product=product,
            rule_network_element_type=rule_network_element_type,
        )


def set_package_checksum(task_id: str, checksum: str) -> None:
    """写入首次接收的原始包校验和；已有值不覆盖。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None or record.package_checksum:
            return
        record.package_checksum = checksum
        session.commit()


def _system_status(status: TaskStatus) -> SystemStatus:
    return SystemStatus.FAILED if status == TaskStatus.FAILED else SystemStatus.COMPLETED


def _summary_from_stats(stats: TaskStats) -> Summary:
    return Summary(
        total=stats.total,
        pass_=stats.pass_,
        warn=stats.warn,
        fail=stats.fail,
        error=stats.error,
        skip=stats.skip,
    )


def _inventory_snapshot(session: Session, task_id: str) -> TaskInventory | None:
    result = session.get(InventoryParseResult, task_id)
    snapshot = result.snapshot if result is not None else None
    if not isinstance(snapshot, dict):
        return None
    try:
        return TaskInventory.model_validate(snapshot)
    except Exception:  # noqa: BLE001 - 坏快照只降级不阻断展示
        return None


def _visible_rules(session: Session, task_id: str) -> list[RuleResult]:
    rows = (
        session.query(TaskRuleResult)
        .filter(TaskRuleResult.task_id == task_id)
        .order_by(TaskRuleResult.execution_order.is_(None), TaskRuleResult.execution_order, TaskRuleResult.rule_code)
        .all()
    )
    results: list[RuleResult] = []
    for row in rows:
        if _is_hidden_rule(row.rule_code):
            continue
        try:
            results.append(RuleResult.model_validate(row.result))
        except Exception:  # noqa: BLE001 - 单条坏结果不阻断任务详情
            logger.warning("task_rule_result_invalid", task_id=task_id, rule_code=row.rule_code)
    return results


def _stats_match_rules(stats: TaskStats, rules: list[RuleResult]) -> bool:
    """任务行统计是否与规则行状态分布一致。"""
    if stats.total != len(rules):
        return False
    actual = {
        RuleStatus.PASS: stats.pass_,
        RuleStatus.WARN: stats.warn,
        RuleStatus.FAIL: stats.fail,
        RuleStatus.ERROR: stats.error,
        RuleStatus.SKIP: stats.skip,
    }
    if sum(actual.values()) != stats.total:
        return False
    return all(sum(rule.status == status for rule in rules) == count for status, count in actual.items())


def _stats_from_rules(rules: list[RuleResult], *, systems: int) -> TaskStats:
    """规则行是发布时整批替换的权威副本；统计不一致时按规则行重算。"""
    counts = {status.value: 0 for status in RuleStatus}
    for rule in rules:
        counts[rule.status.value] += 1
    return TaskStats(
        total=len(rules),
        pass_=counts["pass"],
        warn=counts["warn"],
        fail=counts["fail"],
        error=counts["error"],
        skip=counts["skip"],
        systems=systems,
    )


def _task_from_record(session: Session, record: TaskRecord, rules: list[RuleResult]) -> InspectionTask:
    stats = _task_stats_payload(record.stats)
    if rules and not _stats_match_rules(stats, rules):
        stats = _stats_from_rules(rules, systems=stats.systems)
    preparation = None
    if isinstance(record.preparation, dict):
        try:
            preparation = DataPreparation.model_validate(record.preparation)
        except Exception:  # noqa: BLE001 - 坏准备摘要只降级展示
            logger.warning("task_preparation_invalid", task_id=record.task_id)
    status = TaskStatus(record.status)
    # 记录声明有规则结果、库里却没有任何规则行：发布快照之前写入的历史任务行，
    # 只能按元数据降级（system=None），不得因统计不一致整体读取失败。
    system = (
        None
        if not rules and stats.total
        else SystemInspection(
            package_file=record.package_file or "",
            package_checksum=record.package_checksum,
            version=record.version,
            status=_system_status(status),
            summary=_summary_from_stats(stats),
            rules=rules,
            customer=dict(record.customer or {}),
        )
    )
    return InspectionTask(
        task_id=record.task_id,
        name=record.name,
        mode=TaskMode(record.mode),
        status=status,
        trigger=TaskTrigger(record.trigger),
        created_at=_as_utc(record.created_at),
        completed_at=_as_utc(record.completed_at),
        last_run_at=_as_utc(record.last_run_at),
        duration_ms=record.duration_ms,
        stats=stats,
        preparation=preparation,
        system=system,
        package_kind=PackageKind(getattr(record, "package_kind", None) or PackageKind.INSPECTION.value),
        inventory=_inventory_snapshot(session, record.task_id),
    )


def get_task(task_id: str) -> InspectionTask | None:
    """按任务行 + 规则结果 + 准备摘要组装任务详情。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None:
            return None
        return _task_from_record(session, record, _visible_rules(session, task_id))


def get_task_summary(task_id: str) -> TaskSummary | None:
    """返回列表用任务摘要（含运行字段与客户元数据）。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None:
            return None
        return _summary_from_record(session, record)


def _inventory_snapshots(session: Session, task_ids: list[str]) -> dict[str, TaskInventory]:
    """批量读取任务级台账证据快照，避免列表逐任务查询。"""
    if not task_ids:
        return {}
    rows = session.query(InventoryParseResult).filter(InventoryParseResult.task_id.in_(task_ids)).all()
    snapshots: dict[str, TaskInventory] = {}
    for row in rows:
        if not isinstance(row.snapshot, dict):
            continue
        try:
            snapshots[row.task_id] = TaskInventory.model_validate(row.snapshot)
        except Exception:  # noqa: BLE001 - 坏快照只降级不阻断列表
            continue
    return snapshots


def _summary_from_record(session: Session, record: TaskRecord, snapshot: TaskInventory | None = None) -> TaskSummary:
    stats = _task_stats_payload(record.stats)
    customer = dict(record.customer or {})
    preparation = None
    if isinstance(record.preparation, dict):
        try:
            preparation = DataPreparation.model_validate(record.preparation)
        except Exception:  # noqa: BLE001 - 坏准备摘要只降级展示
            preparation = None
    return TaskSummary(
        task_id=record.task_id,
        name=record.name,
        mode=TaskMode(record.mode),
        status=TaskStatus(record.status),
        trigger=TaskTrigger(record.trigger),
        created_at=_as_utc(record.created_at),
        completed_at=_as_utc(record.completed_at),
        last_run_at=_as_utc(record.last_run_at),
        duration_ms=record.duration_ms,
        stats=stats,
        preparation=preparation,
        system=None,
        package_kind=PackageKind(getattr(record, "package_kind", None) or PackageKind.INSPECTION.value),
        inventory=snapshot if snapshot is not None else _inventory_snapshot(session, record.task_id),
        device_id=customer.get("device_id"),
        customer_province=customer.get("province"),
        customer_operator=customer.get("operator"),
        customer_product=customer.get("product"),
        rule_network_element_type=(
            str(record.rule_network_element_type).strip().upper()
            if getattr(record, "rule_network_element_type", None)
            else None
        ),
        customer_version=record.version,
    )


def list_task_summaries(
    status: str | None = None,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[TaskSummary], int]:
    """返回按创建时间倒序的任务摘要与总数；排序、过滤与分页全部在 SQL 完成。"""
    with session_factory() as session:
        query = session.query(TaskRecord)
        if status:
            query = query.filter(TaskRecord.status == status)
        total = int(query.order_by(None).count())
        query = query.order_by(TaskRecord.created_at.desc(), TaskRecord.task_id.desc())
        if offset:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        records = query.all()
        snapshots = _inventory_snapshots(session, [record.task_id for record in records])
        items = [_summary_from_record(session, record, snapshots.get(record.task_id)) for record in records]
    return items, total


def list_rule_results(task_id: str) -> list[RuleResult]:
    """按展示顺序返回任务全部规则结果（含隐藏规则）。"""
    with session_factory() as session:
        rows = (
            session.query(TaskRuleResult)
            .filter(TaskRuleResult.task_id == task_id)
            .order_by(
                TaskRuleResult.execution_order.is_(None),
                TaskRuleResult.execution_order,
                TaskRuleResult.rule_code,
            )
            .all()
        )
        results: list[RuleResult] = []
        for row in rows:
            try:
                results.append(RuleResult.model_validate(row.result))
            except Exception:  # noqa: BLE001 - 单条坏结果不阻断读取
                logger.warning("task_rule_result_invalid", task_id=task_id, rule_code=row.rule_code)
        return results


def get_rule_result(task_id: str, rule_code: str) -> RuleResult | None:
    """读取单条规则结果；不存在或损坏时返回 None。"""
    with session_factory() as session:
        row = (
            session.query(TaskRuleResult)
            .filter(TaskRuleResult.task_id == task_id, TaskRuleResult.rule_code == rule_code)
            .one_or_none()
        )
        if row is None:
            return None
        try:
            return RuleResult.model_validate(row.result)
        except Exception:  # noqa: BLE001 - 坏结果按不存在处理，调用方回退文件
            logger.warning("task_rule_result_invalid", task_id=task_id, rule_code=rule_code)
            return None


def list_previous_completed_task_ids(
    device_id: str,
    *,
    completed_before: datetime,
    limit: int = 20,
) -> list[str]:
    """返回同设备、指定时刻前最近完成的候选任务 ID。"""
    before = _as_utc(completed_before)
    normalized = str(device_id).strip()
    if before is None or not normalized or limit <= 0:
        return []
    with session_factory() as session:
        rows = (
            session.query(TaskRecord)
            .filter(
                TaskRecord.status == "completed",
                TaskRecord.completed_at.is_not(None),
                TaskRecord.completed_at < before,
                func.json_extract(TaskRecord.customer, "$.device_id") == normalized,
            )
            .order_by(TaskRecord.completed_at.desc(), TaskRecord.task_id.desc())
            .limit(limit)
            .all()
        )
    return [record.task_id for record in rows]


@dataclass(slots=True)
class TaskRecordView:
    """列表/候选场景需要的轻量任务行视图。"""

    task_id: str
    name: str
    status: str
    created_at: datetime
    last_run_at: datetime | None
    completed_at: datetime | None
    version: str | None
    device_id: str | None
    product: str | None
    rule_network_element_type: str | None


def list_task_records() -> list[TaskRecordView]:
    """返回全部任务行视图，供留存排序与 KPI 候选筛选使用。"""
    with session_factory() as session:
        records = session.query(TaskRecord).all()
        return [_task_record_view(record) for record in records]


def list_task_records_for_device(device_id: str) -> list[TaskRecordView]:
    """在 SQLite 中按任务客户 JSON 的设备 ID 过滤任务候选。"""
    normalized = str(device_id).strip()
    if not normalized:
        return []
    with session_factory() as session:
        records = (
            session.query(TaskRecord)
            .filter(func.json_extract(TaskRecord.customer, "$.device_id") == normalized)
            .order_by(TaskRecord.completed_at.desc(), TaskRecord.task_id.desc())
            .all()
        )
        return [_task_record_view(record) for record in records]


def _task_record_view(record: TaskRecord) -> TaskRecordView:
    customer = record.customer if isinstance(record.customer, dict) else {}
    return TaskRecordView(
        task_id=record.task_id,
        name=record.name,
        status=record.status,
        created_at=record.created_at,
        last_run_at=record.last_run_at,
        completed_at=record.completed_at,
        version=record.version,
        device_id=customer.get("device_id"),
        product=customer.get("product"),
        rule_network_element_type=(
            str(record.rule_network_element_type).strip().upper() if record.rule_network_element_type else None
        ),
    )


@dataclass(slots=True)
class OverviewCounts:
    """概览聚合结果。"""

    task_count: int
    rule_result_count: int
    finding_count: int
    status_counts: dict[str, int]


def _hidden_rule_codes() -> list[str]:
    """当前注册表中的隐藏规则代码；注册表不可用时不排除任何规则。"""
    from app.inspectors.registry import registry

    try:
        registry.load_all()
        return [rule.code for rule in registry.all(include_hidden=True) if rule.hidden]
    except Exception:  # noqa: BLE001 - 注册表加载失败不影响概览统计
        logger.warning("overview_hidden_rules_unavailable")
        return []


def overview_counts() -> OverviewCounts:
    """按任务行与规则结果行聚合概览统计，不扫描 output/。

    口径与既有概览一致：任务数与可见规则结果数（隐藏规则如 ``pkg.extract.*`` 不计入）。
    """
    hidden = _hidden_rule_codes()
    with session_factory() as session:
        task_count = session.query(func.count(TaskRecord.task_id)).scalar() or 0
        rules = session.query(TaskRuleResult)
        if hidden:
            rules = rules.filter(TaskRuleResult.rule_code.notin_(hidden))
        rule_result_count = rules.count()
        finding_count = rules.with_entities(func.coalesce(func.sum(TaskRuleResult.finding_count), 0)).scalar() or 0
        rows = (
            rules.with_entities(TaskRuleResult.status, func.count(TaskRuleResult.id))
            .group_by(TaskRuleResult.status)
            .all()
        )
    counts = {key: 0 for key in ("pass", "warn", "fail", "error", "skip")}
    for status, count in rows:
        if status in counts:
            counts[status] = int(count)
    return OverviewCounts(
        task_count=int(task_count),
        rule_result_count=int(rule_result_count),
        finding_count=int(finding_count),
        status_counts=counts,
    )


def delete_task_data(session: Session, task_id: str) -> None:
    """删除任务全部派生数据，永久保留四类局点台账资产。

    调用方负责先删文件现场；本函数只管理 SQLite 派生行。按外键依赖从叶到根
    显式删除，避免依赖 SQLite 隐式级联设置。
    """
    session.query(TaskKpiPointFile).filter(TaskKpiPointFile.task_id == task_id).delete(synchronize_session=False)
    session.query(TaskKpiPointReadLease).filter(TaskKpiPointReadLease.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskKpiPointGeneration).filter(TaskKpiPointGeneration.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskKpiPointGenerationLock).filter(TaskKpiPointGenerationLock.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskKpiMetricDailyAggregateV6).filter(TaskKpiMetricDailyAggregateV6.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskKpiMetricResultV6).filter(TaskKpiMetricResultV6.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskKpiScopeItem).filter(TaskKpiScopeItem.task_id == task_id).delete(synchronize_session=False)
    session.query(TaskRuleScopeItem).filter(TaskRuleScopeItem.task_id == task_id).delete(synchronize_session=False)
    session.query(TaskKpiScopeSnapshot).filter(TaskKpiScopeSnapshot.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskRuleScopeSnapshot).filter(TaskRuleScopeSnapshot.task_id == task_id).delete(
        synchronize_session=False
    )
    session.query(TaskRuleResult).filter(TaskRuleResult.task_id == task_id).delete(synchronize_session=False)
    record = session.get(TaskRecord, task_id)
    if record is not None:
        session.delete(record)


# ---- 启动回填（幂等，必须先于任何留存清理） ----


def has_task_data_purge_fence(task_id: str) -> bool:
    """任务逻辑删除后，持久化 job 阻止残留现场被启动回填重新导入。"""
    with session_factory() as session:
        row = (
            session.query(TaskDataPurgeJob.job_id)
            .filter(
                TaskDataPurgeJob.task_id == task_id,
                TaskDataPurgeJob.job_kind == "task_data",
            )
            .first()
        )
        return row is not None


def _read_json_file(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _read_rule_results(task_dir: Path, task_id: str) -> list[RuleResult]:
    rules_dir = task_dir / "rules"
    if not rules_dir.is_dir():
        return []
    results: list[RuleResult] = []
    for path in sorted(rules_dir.glob("*.json")):
        payload = _read_json_file(path)
        if not isinstance(payload, dict):
            logger.warning("task_backfill_rule_broken", task_id=task_id, rule_file=path.name)
            continue
        try:
            results.append(RuleResult.model_validate(payload))
        except Exception:  # noqa: BLE001 - 单个坏规则文件跳过
            logger.warning("task_backfill_rule_invalid", task_id=task_id, rule_file=path.name)
    return results


def _read_scene_log_time(task_dir: Path, status: TaskStatus) -> datetime | None:
    """从执行日志 ``ts`` 字段读取终态时间；异常日志不阻断恢复。"""
    path = task_dir / "execution.log"
    last_time: datetime | None = None
    terminal_time: datetime | None = None
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                timestamp = _parse_iso_time(entry.get("ts"))
                if timestamp is None:
                    continue
                last_time = timestamp
                message = str(entry.get("message") or "")
                if status == TaskStatus.COMPLETED and "完成" in message:
                    terminal_time = timestamp
                elif status == TaskStatus.FAILED and "失败" in message:
                    terminal_time = timestamp
    except (OSError, UnicodeDecodeError):
        pass
    return terminal_time or last_time


def _recover_terminal_task_from_scene(task_id: str, task_dir: Path) -> InspectionTask | None:
    """用数据库任务行 + 终态 system.json + 规则结果恢复缺失 task.json 的任务。"""
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        if record is None or record.status not in {TaskStatus.PENDING.value, TaskStatus.RUNNING.value}:
            return None
        record_values = {
            "name": record.name,
            "mode": record.mode,
            "trigger": record.trigger,
            "created_at": _as_utc(record.created_at),
            "last_run_at": _as_utc(record.last_run_at),
            "package_kind": record.package_kind,
            "stats": dict(record.stats or {}),
        }

    system_payload = _read_json_file(task_dir / "system.json")
    if not isinstance(system_payload, dict):
        return None
    try:
        system = SystemInspection.model_validate(system_payload)
    except Exception:  # noqa: BLE001 - 坏 system.json 不阻断其他任务恢复
        logger.warning("task_backfill_system_invalid", task_id=task_id)
        return None

    status = TaskStatus.COMPLETED if system.status == SystemStatus.COMPLETED else TaskStatus.FAILED
    completed_at = _read_scene_log_time(task_dir, status)
    if completed_at is None:
        try:
            completed_at = datetime.fromtimestamp((task_dir / "system.json").stat().st_mtime, tz=UTC)
        except OSError:
            completed_at = record_values["last_run_at"] or record_values["created_at"]
    last_run_at = record_values["last_run_at"] or record_values["created_at"]
    if last_run_at is None or completed_at is None:
        return None

    preparation = None
    from app.services import preparation as preparation_service

    try:
        preparation = preparation_service.load_preparation(task_dir)
    except Exception:  # noqa: BLE001 - 准备摘要重建失败不影响终态恢复
        logger.warning("task_backfill_preparation_failed", task_id=task_id)

    summary = system.summary
    systems = record_values["stats"].get("systems", 1)
    try:
        package_kind = PackageKind(str(record_values["package_kind"] or PackageKind.INSPECTION.value))
    except ValueError:
        package_kind = PackageKind.INSPECTION
    try:
        return InspectionTask(
            task_id=task_id,
            name=record_values["name"],
            mode=TaskMode(record_values["mode"]),
            status=status,
            trigger=TaskTrigger(record_values["trigger"]),
            created_at=record_values["created_at"],
            completed_at=completed_at,
            last_run_at=last_run_at,
            duration_ms=elapsed_ms(last_run_at, completed_at),
            stats=TaskStats(
                total=summary.total,
                pass_=summary.pass_,
                warn=summary.warn,
                fail=summary.fail,
                error=summary.error,
                skip=summary.skip,
                systems=int(systems) if isinstance(systems, int) else 1,
            ),
            preparation=preparation,
            system=system,
            package_kind=package_kind,
        )
    except Exception:  # noqa: BLE001 - 历史脏字段只跳过该任务
        logger.warning("task_backfill_terminal_scene_invalid", task_id=task_id)
        return None


def publish_from_scene(
    task: InspectionTask,
    *,
    output: Path | None = None,
) -> None:
    """读取任务现场并整批发布任务行与规则结果；单条坏规则跳过。

    准备摘要只在现场可计算时写入，避免覆盖既有值；``preparation`` 计算函数保持
    执行期语义不变，读取方一律以任务行中的快照为准。
    """
    base = output or settings.output
    task_dir = base / task.task_id
    summary = task.preparation
    if summary is None:
        from app.services.preparation import load_preparation

        summary = load_preparation(task_dir)
    published = task if summary is None else task.model_copy(update={"preparation": summary})
    publish_snapshot(
        published,
        rule_results=_read_rule_results(task_dir, task.task_id),
    )


def _row_needs_snapshot(session: Session, task_id: str, rule_results: list[RuleResult]) -> bool:
    """任务行存在但没有任何规则行且现场有可导入规则时，需要按现场补齐快照。"""
    if not rule_results:
        return False
    return session.query(TaskRuleResult.id).filter(TaskRuleResult.task_id == task_id).first() is None


def import_task_from_output(task_id: str, *, output: Path | None = None, force: bool = False) -> bool:
    """从 ``output/<task_id>/`` 现场回填单个任务；已入库或现场不可读时返回 False。"""
    base = output or settings.output
    task_dir = base / task_id
    with session_factory() as session:
        record_exists = session.get(TaskRecord, task_id) is not None
        if not record_exists:
            fenced = (
                session.query(TaskDataPurgeJob.job_id)
                .filter(
                    TaskDataPurgeJob.task_id == task_id,
                    TaskDataPurgeJob.job_kind == "task_data",
                )
                .first()
            )
            if fenced is not None:
                return False
    payload = _read_json_file(task_dir / "task.json")
    if not isinstance(payload, dict):
        recovered = _recover_terminal_task_from_scene(task_id, task_dir)
        if recovered is None:
            return False
        publish_from_scene(recovered, output=base)
        from app.services.store import save_task_meta

        save_task_meta(base, recovered)
        logger.info("task_backfilled_terminal_scene", task_id=task_id)
        return True
    try:
        task = InspectionTask.model_validate(payload)
    except Exception:  # noqa: BLE001 - 坏 task.json 跳过并记录
        logger.warning("task_backfill_task_invalid", task_id=task_id)
        return False

    rule_results = _read_rule_results(task_dir, task_id)
    if not rule_results and task.system is not None and task.system.rules:
        # 历史现场只有 task.json 内嵌的规则摘要（无 rules/*.json）时按摘要入库，
        # 保证现场被清理后规则详情仍可追溯；摘要之外的字段本就不在现场。
        rule_results = list(task.system.rules)

    if not force:
        with session_factory() as session:
            record = session.get(TaskRecord, task_id)
            if record is not None and not _row_needs_snapshot(session, task_id, rule_results):
                return False

    preparation = task.preparation
    if preparation is None:
        from app.services import preparation as preparation_service

        try:
            preparation = preparation_service.load_preparation(task_dir)
        except Exception:  # noqa: BLE001 - 准备摘要重建失败不影响回填
            preparation = None
    package_checksum = task.system.package_checksum if task.system is not None else None
    run_fields = _read_run_fields_from_scene(task_dir)
    merged = task.model_copy(
        update={
            "preparation": preparation,
            "last_run_at": task.last_run_at or run_fields.get("last_run_at"),
            "duration_ms": task.duration_ms if task.duration_ms is not None else run_fields.get("duration_ms"),
            "system": (
                task.system.model_copy(update={"package_checksum": package_checksum})
                if task.system is not None
                else None
            ),
        }
    )
    publish_snapshot(merged, rule_results=rule_results)
    logger.info("task_backfilled", task_id=task_id, rule_count=len(rule_results))
    return True


def _read_run_fields_from_scene(task_dir: Path) -> dict[str, Any]:
    """现场 ``system.json`` 兜底读取校验和；现场无记录时返回空。"""
    payload = _read_json_file(task_dir / "system.json")
    if not isinstance(payload, dict):
        return {}
    checksum = payload.get("package_checksum")
    return {"package_checksum": checksum if isinstance(checksum, str) else None}


_backfilled_output_dirs: set[Path] = set()


def ensure_backfilled(output: Path | None = None) -> int:
    """进程内至多扫描一次现场目录的启动回填入口（幂等）。"""
    base = output or settings.output
    if base in _backfilled_output_dirs:
        return 0
    imported = backfill_from_output(base)
    _backfilled_output_dirs.add(base)
    return imported


def backfill_from_output(output: Path | None = None) -> int:
    """启动幂等回填：扫描任务现场，导入未入库任务并恢复终态场景。"""
    base = output or settings.output
    if not base.is_dir():
        return 0
    imported = 0
    for task_dir in sorted(path for path in base.iterdir() if path.is_dir()):
        task_id = task_dir.name
        try:
            if import_task_from_output(task_id, output=base):
                imported += 1
        except Exception:  # noqa: BLE001 - 单个任务回填失败不阻断启动
            logger.exception("task_backfill_failed", task_id=task_id)
    if imported:
        logger.info("task_backfill_done", imported=imported)
    return imported


# ---------------------------------------------------------------------------
# KPI v7 发布状态、幂等与清理栅栏
# ---------------------------------------------------------------------------


def _ensure_utc(value: datetime) -> datetime:
    """SQLite 读回的 datetime 无时区，统一补成 UTC 再比较。"""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def begin_kpi_v7_publication(
    task_id: str,
    *,
    expected_publish_epoch: int,
    expected_transaction_id: str,
    expected_current_generation_id: str,
    publish_epoch: int,
    transaction_id: str,
    current_generation_id: str,
    publish_state: str = "publishing",
    snapshot_schema_version: str = "patrolx.kpi.result/1",
    last_publish_commit_marker: str = "",
) -> bool:
    """以完整发布键 CAS 开启发布事务；无历史行时只允许零值键首发布。"""
    from app.models.db import KpiV7TaskPublicationState

    if publish_epoch <= expected_publish_epoch:
        return False
    now = datetime.now(UTC)
    with session_factory() as session:
        row = session.get(KpiV7TaskPublicationState, task_id)
        if row is None:
            if (expected_publish_epoch, expected_transaction_id, expected_current_generation_id) != (0, "", ""):
                return False
            session.add(
                KpiV7TaskPublicationState(
                    task_id=task_id,
                    publish_epoch=publish_epoch,
                    transaction_id=transaction_id,
                    current_generation_id=current_generation_id,
                    publish_state=publish_state,
                    snapshot_schema_version=snapshot_schema_version,
                    last_publish_commit_marker=last_publish_commit_marker,
                    updated_at=now,
                )
            )
            session.commit()
            return True
        if (
            row.publish_epoch != expected_publish_epoch
            or row.transaction_id != expected_transaction_id
            or row.current_generation_id != expected_current_generation_id
        ):
            return False
        row.publish_epoch = publish_epoch
        row.transaction_id = transaction_id
        row.current_generation_id = current_generation_id
        row.publish_state = publish_state
        row.snapshot_schema_version = snapshot_schema_version
        row.last_publish_commit_marker = last_publish_commit_marker
        row.updated_at = now
        session.commit()
        return True


def create_kpi_v7_publication_state(
    task_id: str,
    *,
    transaction_id: str,
    current_generation_id: str,
    publish_epoch: int = 0,
    publish_state: str = "prepared",
    snapshot_schema_version: str = "v7",
    last_publish_commit_marker: str = "",
) -> None:
    """创建任务级 v7 发布投影；重复创建时由调用方先读取。"""
    from app.models.db import KpiV7TaskPublicationState

    now = datetime.now(UTC)
    with session_factory() as session:
        if session.get(KpiV7TaskPublicationState, task_id) is not None:
            return
        session.add(
            KpiV7TaskPublicationState(
                task_id=task_id,
                publish_epoch=publish_epoch,
                transaction_id=transaction_id,
                current_generation_id=current_generation_id,
                publish_state=publish_state,
                snapshot_schema_version=snapshot_schema_version,
                last_publish_commit_marker=last_publish_commit_marker,
                updated_at=now,
            )
        )
        session.commit()


def cas_kpi_v7_publication(
    task_id: str,
    *,
    publish_epoch: int,
    transaction_id: str,
    current_generation_id: str,
    publish_state: str = "completed",
    last_publish_commit_marker: str,
) -> bool:
    """发布 CAS；四段键任一不匹配即 no-op。"""
    from app.models.db import KpiV7TaskPublicationState

    now = datetime.now(UTC)
    with session_factory() as session:
        row = session.get(KpiV7TaskPublicationState, task_id)
        if row is None:
            return False
        if (
            row.publish_epoch != publish_epoch
            or row.transaction_id != transaction_id
            or row.current_generation_id != current_generation_id
        ):
            return False
        row.publish_state = publish_state
        row.last_publish_commit_marker = last_publish_commit_marker
        row.updated_at = now
        session.commit()
        return True


def get_kpi_v7_publication_state(task_id: str) -> dict[str, object] | None:
    from app.models.db import KpiV7TaskPublicationState

    with session_factory() as session:
        row = session.get(KpiV7TaskPublicationState, task_id)
        if row is None:
            return None
        return {
            "task_id": row.task_id,
            "publish_epoch": row.publish_epoch,
            "transaction_id": row.transaction_id,
            "current_generation_id": row.current_generation_id,
            "publish_state": row.publish_state,
            "snapshot_schema_version": row.snapshot_schema_version,
            "last_publish_commit_marker": row.last_publish_commit_marker,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }


def get_kpi_v7_idempotency_response(
    actor: str, idempotency_operation: str, idempotency_key: str
) -> tuple[int, dict[str, object]] | None:
    from app.models.db import KpiV7IdempotencyRecord

    with session_factory() as session:
        row = session.get(KpiV7IdempotencyRecord, (actor, idempotency_operation, idempotency_key))
        if row is None:
            return None
        if _ensure_utc(row.expires_at) <= datetime.now(UTC):
            session.delete(row)
            session.commit()
            return None
        return int(row.response_status), dict(row.response_snapshot or {})


def put_kpi_v7_idempotency_response(
    actor: str,
    idempotency_operation: str,
    idempotency_key: str,
    *,
    request_fingerprint: str,
    response_status: int,
    response_snapshot: dict[str, object],
) -> bool:
    """写入幂等响应；主键冲突时返回 False。"""
    from app.models.db import KpiV7IdempotencyRecord

    now = datetime.now(UTC)
    with session_factory() as session:
        existing = session.get(KpiV7IdempotencyRecord, (actor, idempotency_operation, idempotency_key))
        if existing is not None:
            if _ensure_utc(existing.expires_at) <= now:
                session.delete(existing)
                session.flush()
            else:
                return existing.request_fingerprint == request_fingerprint
        session.add(
            KpiV7IdempotencyRecord(
                actor=actor,
                idempotency_operation=idempotency_operation,
                idempotency_key=idempotency_key,
                request_fingerprint=request_fingerprint,
                response_status=response_status,
                response_snapshot=response_snapshot,
                created_at=now,
                expires_at=now + timedelta(days=30),
            )
        )
        session.commit()
        return True


def mark_kpi_v7_purge_completed(
    task_id: str,
    *,
    job_id: str,
    run_id: str,
    run_epoch: int,
    request_fingerprint: str,
    paths: list[str] | None = None,
) -> None:
    """写入 KPI v7 completed 清理栅栏。"""
    now = datetime.now(UTC)
    with session_factory() as session:
        row = TaskDataPurgeJob(
            job_id=job_id,
            task_id=task_id,
            scope_key="kpi_v7",
            job_kind="kpi_v7",
            status="completed",
            attempt_count=1,
            requested_at=now,
            started_at=now,
            completed_at=now,
            request_fingerprint=request_fingerprint,
            paths=paths or ["kpi/"],
            run_id=run_id,
            run_epoch=run_epoch,
        )
        session.merge(row)
        session.commit()


def has_kpi_v7_purge_fence(task_id: str, *, run_id: str, run_epoch: int) -> bool:
    with session_factory() as session:
        stmt = select(TaskDataPurgeJob).where(
            TaskDataPurgeJob.task_id == task_id,
            TaskDataPurgeJob.job_kind == "kpi_v7",
            TaskDataPurgeJob.status == "completed",
            TaskDataPurgeJob.completed_at.is_not(None),
        )
        stmt = stmt.where(TaskDataPurgeJob.run_id == run_id, TaskDataPurgeJob.run_epoch == run_epoch)
        return session.scalars(stmt).first() is not None


def clear_kpi_v7_purge_fence(task_id: str) -> None:
    with session_factory() as session:
        session.query(TaskDataPurgeJob).filter(
            TaskDataPurgeJob.task_id == task_id,
            TaskDataPurgeJob.job_kind == "kpi_v7",
        ).delete(synchronize_session=False)
        session.commit()
