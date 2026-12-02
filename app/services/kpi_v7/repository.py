"""KPI v7 配置资产只读仓储与 DTO 投影。

仓储只负责查询与投影，不缓存 mutable 配置；所有调用方必须在各自事务内读取。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

from app.models.db import (
    KpiV7Baseline,
    KpiV7BaselineRevision,
    KpiV7ConfigAudit,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    KpiV7TagDefinition,
)
from app.models.kpi_v7 import (
    KpiAuditEventV7,
    KpiBaselineV7,
    KpiBindingStateV7,
    KpiLifecycleStateV7,
    KpiMeasurementBindingV7,
    KpiMeasurementObjectV7,
    KpiMeasurementUnitV7,
    KpiMetricDefinitionV7,
    KpiMetricMeasurementUnitUsageV7,
    KpiPrimaryBehaviorV7,
    KpiSourceV7,
    KpiTagRefV7,
    KpiTagStateV7,
    KpiTagV7,
    KpiUnitCodeV7,
    MeasurementUnitTypeV7,
)

_UNIT_TYPE_MAP = {
    "POD": MeasurementUnitTypeV7.POD_METRIC_UNIT,
    "CONTAINER": MeasurementUnitTypeV7.CONTAINER_METRIC_UNIT,
    "CALL": MeasurementUnitTypeV7.CALL_SESSION_API,
}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _enum(value: str, enum_type: type[Any]) -> Any:
    return enum_type(value)


def tag_ref(row: KpiV7TagDefinition) -> KpiTagRefV7:
    return KpiTagRefV7(
        tag_id=row.tag_id,
        code=row.tag_code,
        name=row.name,
        color=row.color,
    )


def unit_dto(session: Session, row: KpiV7MeasurementUnit) -> KpiMeasurementUnitV7:
    counts = dict(
        session.execute(
            select(KpiV7MeasurementBinding.state, func.count())
            .where(KpiV7MeasurementBinding.measurement_unit_id == row.measurement_unit_id)
            .group_by(KpiV7MeasurementBinding.state)
        ).all()
    )
    return KpiMeasurementUnitV7(
        measurement_unit_id=row.measurement_unit_id,
        measurement_unit_type=_UNIT_TYPE_MAP[row.unit_type],
        name_zh=row.name_zh,
        name_en=row.name_en,
        inspection_enabled=bool(row.inspection_enabled),
        metric_binding_count=int(sum(counts.values())),
        pending_binding_count=int(counts.get("candidate", 0)),
        conflict_binding_count=int(counts.get("conflict", 0)),
        revision=int(row.revision),
        created_at=_iso(row.created_at) or "",
        updated_at=_iso(row.updated_at) or "",
    )


def metric_dto(session: Session, row: KpiV7MetricDefinition) -> KpiMetricDefinitionV7:
    tags = session.scalars(
        select(KpiV7TagDefinition)
        .join(KpiV7MetricTag, KpiV7MetricTag.tag_id == KpiV7TagDefinition.tag_id)
        .where(KpiV7MetricTag.metric_definition_id == row.metric_definition_id)
        .order_by(KpiV7TagDefinition.sort_order, KpiV7TagDefinition.tag_id)
    ).all()
    usages = session.execute(
        select(KpiV7MeasurementBinding.measurement_unit_id, func.count())
        .where(KpiV7MeasurementBinding.metric_definition_id == row.metric_definition_id)
        .group_by(KpiV7MeasurementBinding.measurement_unit_id)
    ).all()
    units = {unit.measurement_unit_id: unit for unit in session.scalars(select(KpiV7MeasurementUnit)).all()}
    usage_dtos: list[KpiMetricMeasurementUnitUsageV7] = []
    for unit_id, count in sorted(usages):
        unit = units[unit_id]
        usage_dtos.append(
            KpiMetricMeasurementUnitUsageV7(
                measurement_unit_id=unit_id,
                name_zh=unit.name_zh,
                name_en=unit.name_en,
                measurement_unit_type=_UNIT_TYPE_MAP[unit.unit_type],
                binding_count=int(count),
            )
        )
    return KpiMetricDefinitionV7(
        metric_definition_id=row.metric_definition_id,
        metric_id=row.metric_id,
        name_zh=row.name_zh,
        name_en=row.name_en,
        unit_code=_enum(row.unit_code, KpiUnitCodeV7),
        display_unit=row.display_unit,
        primary_behavior=_enum(row.primary_behavior, KpiPrimaryBehaviorV7),
        primary_behavior_label=row.primary_behavior,
        additional_tags=[tag_ref(tag) for tag in tags],
        lifecycle_state=_enum(row.lifecycle_state, KpiLifecycleStateV7),
        source=_enum(row.source, KpiSourceV7),
        binding_count=sum(int(count) for _, count in usages),
        measurement_units=usage_dtos,
        origin_task_id=row.origin_task_id,
        origin_file=row.origin_file,
        revision=int(row.revision),
        created_at=_iso(row.created_at) or "",
        updated_at=_iso(row.updated_at) or "",
    )


def object_dto(session: Session, row: KpiV7MeasurementObject) -> KpiMeasurementObjectV7:
    bindings = session.scalars(
        select(KpiV7MeasurementBinding).where(
            KpiV7MeasurementBinding.measurement_unit_id == row.measurement_unit_id,
            KpiV7MeasurementBinding.object_key == row.object_key,
        )
    ).all()
    metric_ids = {binding.metric_definition_id for binding in bindings}
    states = {binding.state for binding in bindings}
    if "confirmed" in states:
        lifecycle = KpiLifecycleStateV7.CONFIRMED
    elif "conflict" in states:
        lifecycle = KpiLifecycleStateV7.CONFLICT
    elif states:
        lifecycle = KpiLifecycleStateV7.PENDING
    else:
        lifecycle = KpiLifecycleStateV7.PENDING
    tags = session.scalars(
        select(KpiV7TagDefinition)
        .join(KpiV7MetricTag, KpiV7MetricTag.tag_id == KpiV7TagDefinition.tag_id)
        .where(KpiV7MetricTag.metric_definition_id.in_(metric_ids) if metric_ids else False)
        .distinct()
        .order_by(KpiV7TagDefinition.sort_order, KpiV7TagDefinition.tag_id)
    ).all()
    return KpiMeasurementObjectV7(
        measurement_unit_id=row.measurement_unit_id,
        object_key=row.object_key,
        display_name=row.display_name,
        binding_count=len(bindings),
        metric_count=len(metric_ids),
        additional_tags=[tag_ref(tag) for tag in tags],
        lifecycle_state=lifecycle,
        latest_seen_at=_iso(row.last_seen_at),
        origin_task_id=row.origin_task_id,
        origin_file=row.origin_file,
    )


def binding_dto(session: Session, row: KpiV7MeasurementBinding) -> KpiMeasurementBindingV7:
    unit = session.get(KpiV7MeasurementUnit, row.measurement_unit_id)
    metric = session.get(KpiV7MetricDefinition, row.metric_definition_id)
    if unit is None or metric is None:
        raise LookupError("绑定引用的测量单元或指标定义不存在")
    return KpiMeasurementBindingV7(
        binding_id=row.binding_id,
        measurement_unit_id=row.measurement_unit_id,
        measurement_unit_name=unit.name_zh,
        measurement_unit_type=_UNIT_TYPE_MAP[unit.unit_type],
        object_key=row.object_key,
        metric_definition_id=row.metric_definition_id,
        metric_id=metric.metric_id,
        metric_name_zh=metric.name_zh,
        source_column=row.source_column,
        source_column_key=row.source_column_key,
        source_path_patterns=list(row.source_path_patterns or []),
        unit_code=_enum(metric.unit_code, KpiUnitCodeV7),
        display_unit=metric.display_unit,
        state=_enum(row.state, KpiBindingStateV7),
        source=_enum(row.source, KpiSourceV7),
        origin_task_id=row.origin_task_id,
        origin_file=row.origin_file,
        latest_seen_at=_iso(row.last_seen_at),
        diagnostic=None,
        revision=int(row.revision),
        created_at=_iso(row.created_at) or "",
        updated_at=_iso(row.updated_at) or "",
    )


def tag_dto(session: Session, row: KpiV7TagDefinition) -> KpiTagV7:
    usage_count = int(
        session.scalar(select(func.count()).select_from(KpiV7MetricTag).where(KpiV7MetricTag.tag_id == row.tag_id)) or 0
    )
    return KpiTagV7(
        tag_id=row.tag_id,
        code=row.tag_code,
        name=row.name,
        description=row.description,
        color=row.color,
        state=_enum(row.state, KpiTagStateV7),
        sort_order=int(row.sort_order),
        usage_count=usage_count,
        revision=int(row.revision),
        created_at=_iso(row.created_at) or "",
        updated_at=_iso(row.updated_at) or "",
    )


def baseline_dto(session: Session, row: KpiV7Baseline) -> KpiBaselineV7:
    unit = session.get(KpiV7MeasurementUnit, row.measurement_unit_id)
    metric = session.get(KpiV7MetricDefinition, row.metric_definition_id)
    if unit is None or metric is None:
        raise LookupError("基线引用的测量单元或指标定义不存在")
    return KpiBaselineV7(
        baseline_id=row.baseline_id,
        version=row.version_key,
        measurement_unit_id=row.measurement_unit_id,
        measurement_unit_name=unit.name_zh,
        measurement_unit_type=_UNIT_TYPE_MAP[unit.unit_type],
        object_key=row.object_key,
        metric_definition_id=row.metric_definition_id,
        metric_id=metric.metric_id,
        metric_name_zh=metric.name_zh,
        baseline_value=row.baseline_value,
        state=row.state,
        source=row.source,
        first_seen_task_id=row.origin_task_id,
        first_seen_at=_iso(row.created_at),
        last_edited_by=row.value_updated_by,
        last_edited_at=_iso(row.value_updated_at),
        revision=int(row.revision),
        created_at=_iso(row.created_at) or "",
        updated_at=_iso(row.updated_at) or "",
    )


def audit_dto(row: KpiV7ConfigAudit) -> KpiAuditEventV7:
    return KpiAuditEventV7(
        audit_id=row.audit_id,
        entity_type=row.entity_type,  # type: ignore[arg-type]
        entity_id=row.entity_id,
        action=row.action,  # type: ignore[arg-type]
        actor=row.actor,
        source=row.source,  # type: ignore[arg-type]
        request_id=row.request_id,
        before=row.before_snapshot,  # type: ignore[arg-type]
        after=row.after_snapshot,  # type: ignore[arg-type]
        idempotency_operation=row.idempotency_operation,
        idempotency_key=row.idempotency_key,
        request_fingerprint=row.request_fingerprint,
        response_status=row.response_status,
        response_snapshot=row.response_snapshot,  # type: ignore[arg-type]
        change_reason=row.change_reason,
        created_at=_iso(row.created_at) or "",
    )


# ---------------------------------------------------------------------------
# 查询入口
# ---------------------------------------------------------------------------


def get_unit_row(session: Session, measurement_unit_id: str) -> KpiV7MeasurementUnit | None:
    return session.get(KpiV7MeasurementUnit, measurement_unit_id)


def get_metric_row(session: Session, metric_definition_id: str) -> KpiV7MetricDefinition | None:
    return session.get(KpiV7MetricDefinition, metric_definition_id)


def get_binding_row(session: Session, binding_id: str) -> KpiV7MeasurementBinding | None:
    return session.get(KpiV7MeasurementBinding, binding_id)


def get_tag_row(session: Session, tag_id: str) -> KpiV7TagDefinition | None:
    return session.get(KpiV7TagDefinition, tag_id)


def get_baseline_row(session: Session, baseline_id: str) -> KpiV7Baseline | None:
    return session.get(KpiV7Baseline, baseline_id)


def get_revision(session: Session, entity: str, entity_id: str) -> int | None:
    model = {
        "measurement_unit": KpiV7MeasurementUnit,
        "metric_definition": KpiV7MetricDefinition,
        "binding": KpiV7MeasurementBinding,
        "tag": KpiV7TagDefinition,
        "baseline": KpiV7Baseline,
    }[entity]
    row = session.get(model, entity_id)
    return None if row is None else int(row.revision)


def list_units(
    session: Session,
    *,
    search: str | None = None,
    measurement_unit_type: str | None = None,
    inspection_enabled: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiMeasurementUnitV7], int]:
    stmt = select(KpiV7MeasurementUnit)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(KpiV7MeasurementUnit.name_zh.like(pattern) | KpiV7MeasurementUnit.name_en.like(pattern))
    if measurement_unit_type:
        stmt = stmt.where(KpiV7MeasurementUnit.unit_type == measurement_unit_type.upper())
    if inspection_enabled is not None:
        stmt = stmt.where(KpiV7MeasurementUnit.inspection_enabled == inspection_enabled)
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(KpiV7MeasurementUnit.measurement_unit_id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return [unit_dto(session, row) for row in rows], total


def get_unit(session: Session, measurement_unit_id: str) -> KpiMeasurementUnitV7 | None:
    row = get_unit_row(session, measurement_unit_id)
    return None if row is None else unit_dto(session, row)


def list_objects(
    session: Session,
    measurement_unit_id: str,
    *,
    search: str | None = None,
    lifecycle_state: str | None = None,
    tag_id: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiMeasurementObjectV7], int]:
    stmt = select(KpiV7MeasurementObject).where(KpiV7MeasurementObject.measurement_unit_id == measurement_unit_id)
    if search:
        stmt = stmt.where(
            KpiV7MeasurementObject.object_key.like(f"%{search}%")
            | KpiV7MeasurementObject.display_name.like(f"%{search}%")
        )
    if tag_id:
        stmt = stmt.where(
            KpiV7MeasurementObject.object_key.in_(
                select(KpiV7MeasurementBinding.object_key)
                .join(
                    KpiV7MetricTag, KpiV7MetricTag.metric_definition_id == KpiV7MeasurementBinding.metric_definition_id
                )
                .where(
                    KpiV7MeasurementBinding.measurement_unit_id == measurement_unit_id,
                    KpiV7MetricTag.tag_id == tag_id,
                )
            )
        )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(KpiV7MeasurementObject.object_key).offset((page - 1) * page_size).limit(page_size)
    ).all()
    items = [object_dto(session, row) for row in rows]
    if lifecycle_state:
        items = [item for item in items if item.lifecycle_state.value == lifecycle_state]
    return items, total


def list_metrics(
    session: Session,
    *,
    search: str | None = None,
    measurement_unit_id: str | None = None,
    primary_behavior: str | None = None,
    tag_ids: list[str] | None = None,
    lifecycle_state: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiMetricDefinitionV7], int]:
    stmt = select(KpiV7MetricDefinition)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            KpiV7MetricDefinition.metric_id.like(pattern)
            | KpiV7MetricDefinition.name_zh.like(pattern)
            | KpiV7MetricDefinition.name_en.like(pattern)
        )
    if measurement_unit_id:
        stmt = stmt.where(
            KpiV7MetricDefinition.metric_definition_id.in_(
                select(KpiV7MeasurementBinding.metric_definition_id).where(
                    KpiV7MeasurementBinding.measurement_unit_id == measurement_unit_id
                )
            )
        )
    if primary_behavior:
        stmt = stmt.where(KpiV7MetricDefinition.primary_behavior == primary_behavior)
    if lifecycle_state:
        stmt = stmt.where(KpiV7MetricDefinition.lifecycle_state == lifecycle_state)
    if tag_ids:
        stmt = stmt.where(
            KpiV7MetricDefinition.metric_definition_id.in_(
                select(KpiV7MetricTag.metric_definition_id).where(KpiV7MetricTag.tag_id.in_(tag_ids))
            )
        )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(KpiV7MetricDefinition.metric_id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return [metric_dto(session, row) for row in rows], total


def get_metric(session: Session, metric_definition_id: str) -> KpiMetricDefinitionV7 | None:
    row = get_metric_row(session, metric_definition_id)
    return None if row is None else metric_dto(session, row)


def list_bindings(
    session: Session,
    *,
    measurement_unit_id: str | None = None,
    object_key: str | None = None,
    metric_definition_id: str | None = None,
    state: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiMeasurementBindingV7], int]:
    stmt = select(KpiV7MeasurementBinding)
    if measurement_unit_id:
        stmt = stmt.where(KpiV7MeasurementBinding.measurement_unit_id == measurement_unit_id)
    if object_key:
        stmt = stmt.where(KpiV7MeasurementBinding.object_key == object_key)
    if metric_definition_id:
        stmt = stmt.where(KpiV7MeasurementBinding.metric_definition_id == metric_definition_id)
    if state:
        stmt = stmt.where(KpiV7MeasurementBinding.state == state)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            KpiV7MeasurementBinding.object_key.like(pattern)
            | KpiV7MeasurementBinding.source_column.like(pattern)
            | KpiV7MeasurementBinding.source_column_key.like(pattern)
        )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(
            KpiV7MeasurementBinding.measurement_unit_id,
            KpiV7MeasurementBinding.object_key,
            KpiV7MeasurementBinding.metric_definition_id,
            KpiV7MeasurementBinding.binding_id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return [binding_dto(session, row) for row in rows], total


def get_binding(session: Session, binding_id: str) -> KpiMeasurementBindingV7 | None:
    row = get_binding_row(session, binding_id)
    return None if row is None else binding_dto(session, row)


def list_tags(
    session: Session,
    *,
    state: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiTagV7], int]:
    stmt = select(KpiV7TagDefinition)
    if state:
        stmt = stmt.where(KpiV7TagDefinition.state == state)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            KpiV7TagDefinition.tag_code.like(pattern)
            | KpiV7TagDefinition.name.like(pattern)
            | KpiV7TagDefinition.description.like(pattern)
        )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(KpiV7TagDefinition.sort_order, KpiV7TagDefinition.tag_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return [tag_dto(session, row) for row in rows], total


def get_tag(session: Session, tag_id: str) -> KpiTagV7 | None:
    row = get_tag_row(session, tag_id)
    return None if row is None else tag_dto(session, row)


def list_baselines(
    session: Session,
    *,
    version: str | None = None,
    measurement_unit_id: str | None = None,
    object_key: str | None = None,
    metric_definition_id: str | None = None,
    state: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiBaselineV7], int]:
    stmt = select(KpiV7Baseline)
    if version:
        stmt = stmt.where(KpiV7Baseline.version_key == version)
    if measurement_unit_id:
        stmt = stmt.where(KpiV7Baseline.measurement_unit_id == measurement_unit_id)
    if object_key:
        stmt = stmt.where(KpiV7Baseline.object_key == object_key)
    if metric_definition_id:
        stmt = stmt.where(KpiV7Baseline.metric_definition_id == metric_definition_id)
    if state:
        stmt = stmt.where(KpiV7Baseline.state == state)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.join(
            KpiV7MetricDefinition,
            KpiV7Baseline.metric_definition_id == KpiV7MetricDefinition.metric_definition_id,
        ).where(
            KpiV7Baseline.version_key.like(pattern)
            | KpiV7Baseline.object_key.like(pattern)
            | KpiV7MetricDefinition.metric_definition_id.like(pattern)
            | KpiV7MetricDefinition.metric_id.like(pattern)
            | KpiV7MetricDefinition.name_zh.like(pattern)
            | KpiV7MetricDefinition.name_en.like(pattern)
        )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(
            KpiV7Baseline.version_key,
            KpiV7Baseline.measurement_unit_id,
            KpiV7Baseline.object_key,
            KpiV7Baseline.metric_definition_id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return [baseline_dto(session, row) for row in rows], total


def get_baseline(session: Session, baseline_id: str) -> KpiBaselineV7 | None:
    row = get_baseline_row(session, baseline_id)
    return None if row is None else baseline_dto(session, row)


def list_baseline_versions(
    session: Session, *, page: int = 1, page_size: int = 20
) -> tuple[list[dict[str, object]], int]:
    stmt = (
        select(
            KpiV7Baseline.version_key,
            func.count().label("baseline_count"),
            func.sum(func.cast(KpiV7Baseline.state == "no_baseline", Integer)).label("no_baseline_count"),
            func.max(KpiV7Baseline.updated_at).label("latest_updated_at"),
        )
        .group_by(KpiV7Baseline.version_key)
        .order_by(KpiV7Baseline.version_key)
    )
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    items = [
        {
            "version": row.version_key,
            "baseline_count": int(row.baseline_count),
            "no_baseline_count": int(row.no_baseline_count or 0),
            "latest_updated_at": _iso(row.latest_updated_at) or "",
        }
        for row in rows
    ]
    return items, total


def list_audits(
    session: Session,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    action: str | None = None,
    actor: str | None = None,
    from_at: datetime | None = None,
    to_at: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KpiAuditEventV7], int]:
    stmt = select(KpiV7ConfigAudit)
    if entity_type:
        stmt = stmt.where(KpiV7ConfigAudit.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(KpiV7ConfigAudit.entity_id == entity_id)
    if action:
        stmt = stmt.where(KpiV7ConfigAudit.action == action)
    if actor:
        stmt = stmt.where(KpiV7ConfigAudit.actor == actor)
    if from_at:
        stmt = stmt.where(KpiV7ConfigAudit.created_at >= from_at)
    if to_at:
        stmt = stmt.where(KpiV7ConfigAudit.created_at <= to_at)
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(KpiV7ConfigAudit.created_at.desc(), KpiV7ConfigAudit.audit_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return [audit_dto(row) for row in rows], total


def list_baseline_revisions(
    session: Session, baseline_id: str, *, page: int = 1, page_size: int = 20
) -> tuple[list[KpiV7BaselineRevision], int]:
    stmt = select(KpiV7BaselineRevision).where(KpiV7BaselineRevision.baseline_id == baseline_id)
    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(KpiV7BaselineRevision.revision.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return list(rows), total
