"""KPI v7 配置写服务：revision、审计、幂等与事务边界。"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from app.models.db import (
    KpiV7Baseline,
    KpiV7BaselineRevision,
    KpiV7ConfigAudit,
    KpiV7IdempotencyRecord,
    KpiV7MeasurementBinding,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    KpiV7TagDefinition,
)
from app.models.kpi_v7 import (
    KpiAuditActionV7,
    KpiAuditSourceV7,
    KpiBaselinePatchV7,
    KpiBaselineV7,
    KpiImportFailureDetailV7,
    KpiMeasurementBindingPatchV7,
    KpiMeasurementBindingV7,
    KpiMeasurementUnitPatchV7,
    KpiMeasurementUnitV7,
    KpiMetricDefinitionPatchV7,
    KpiMetricDefinitionV7,
    KpiPrimaryBehaviorV7,
    KpiTagCreateV7,
    KpiTagPatchV7,
    KpiTagV7,
)
from app.services.kpi_v7 import repository
from app.services.kpi_v7.errors import KpiConfigError

IDEMPOTENCY_RETENTION = timedelta(days=30)

_REVISION_CONFLICT_CODES = {
    "measurement_unit": "kpi_measurement_unit_revision_conflict",
    "metric_definition": "kpi_metric_revision_conflict",
    "binding": "kpi_binding_revision_conflict",
    "tag": "kpi_tag_revision_conflict",
    "baseline": "kpi_baseline_revision_conflict",
}

_NOT_FOUND_CODES = {
    "measurement_unit": "kpi_measurement_unit_not_found",
    "metric_definition": "kpi_metric_not_found",
    "binding": "kpi_binding_not_found",
    "tag": "kpi_tag_not_found",
    "baseline": "kpi_baseline_not_found",
}


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _check_revision(entity: str, row: Any, expected_revision: int) -> None:
    if row is None:
        raise KpiConfigError(404, _NOT_FOUND_CODES[entity], "资源不存在")
    if int(row.revision) != int(expected_revision):
        raise KpiConfigError(
            409,
            _REVISION_CONFLICT_CODES[entity],
            "资源已被其他请求更新",
            {"expected_revision": int(expected_revision), "current_revision": int(row.revision)},
        )


def _append_audit(
    session: Session,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    before: dict[str, object] | None,
    after: dict[str, object] | None,
    actor: str,
    source: str,
    request_id: str,
    idempotency_operation: str,
    idempotency_key: str | None,
    request_fingerprint: str,
    response_status: int | None = None,
    response_snapshot: dict[str, object] | None = None,
    change_reason: str | None = None,
) -> KpiV7ConfigAudit:
    row = KpiV7ConfigAudit(
        audit_id=_new_id("audit"),
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        before_snapshot=before,
        after_snapshot=after,
        actor=actor,
        source=source,
        request_id=request_id,
        idempotency_operation=idempotency_operation,
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        response_status=response_status,
        response_snapshot=response_snapshot,
        change_reason=change_reason,
        created_at=_now(),
    )
    session.add(row)
    return row


def _unit_snapshot(row: KpiV7MeasurementUnit) -> dict[str, object]:
    return {
        "measurement_unit_id": row.measurement_unit_id,
        "measurement_unit_type": repository._UNIT_TYPE_MAP[row.unit_type].value,
        "name_zh": row.name_zh,
        "name_en": row.name_en,
        "inspection_enabled": bool(row.inspection_enabled),
        "revision": int(row.revision),
    }


def _metric_snapshot(row: KpiV7MetricDefinition) -> dict[str, object]:
    return {
        "metric_definition_id": row.metric_definition_id,
        "metric_id": row.metric_id,
        "name_zh": row.name_zh,
        "name_en": row.name_en,
        "unit_code": row.unit_code,
        "display_unit": row.display_unit,
        "primary_behavior": row.primary_behavior,
        "lifecycle_state": row.lifecycle_state,
        "source": row.source,
        "revision": int(row.revision),
    }


def _binding_snapshot(session: Session, row: KpiV7MeasurementBinding) -> dict[str, object]:
    metric = session.get(KpiV7MetricDefinition, row.metric_definition_id)
    return {
        "binding_id": row.binding_id,
        "measurement_unit_id": row.measurement_unit_id,
        "object_key": row.object_key,
        "metric_definition_id": row.metric_definition_id,
        "metric_id": metric.metric_id if metric else "",
        "metric_name_zh": metric.name_zh if metric else "",
        "state": row.state,
        "source": row.source,
        "unit_code": metric.unit_code if metric else "unknown",
        "display_unit": metric.display_unit if metric else None,
        "revision": int(row.revision),
    }


def _tag_snapshot(row: KpiV7TagDefinition) -> dict[str, object]:
    return {
        "tag_id": row.tag_id,
        "code": row.tag_code,
        "name": row.name,
        "description": row.description,
        "color": row.color,
        "state": row.state,
        "sort_order": int(row.sort_order),
        "revision": int(row.revision),
    }


def _baseline_snapshot(row: KpiV7Baseline) -> dict[str, object]:
    return {
        "baseline_id": row.baseline_id,
        "version": row.version_key,
        "measurement_unit_id": row.measurement_unit_id,
        "object_key": row.object_key,
        "metric_definition_id": row.metric_definition_id,
        "baseline_value": row.baseline_value,
        "unit_code": "percent",
        "display_unit": "%",
        "state": row.state,
        "revision": int(row.revision),
    }


# ---------------------------------------------------------------------------
# 幂等作用域
# ---------------------------------------------------------------------------


def get_idempotent_response(
    session: Session,
    *,
    actor: str,
    idempotency_operation: str,
    idempotency_key: str | None,
    request_fingerprint: str,
    conflict_code: str,
) -> tuple[int, dict[str, object]] | None:
    """读取可复用成功响应；同键异指纹抛稳定冲突。"""
    if idempotency_key is None:
        return None
    row = session.get(KpiV7IdempotencyRecord, (actor, idempotency_operation, idempotency_key))
    if row is None:
        return None
    expires_at = row.expires_at if row.expires_at.tzinfo is not None else row.expires_at.replace(tzinfo=UTC)
    if expires_at <= _now():
        session.delete(row)
        session.flush()
        return None
    if row.request_fingerprint != request_fingerprint:
        raise KpiConfigError(409, conflict_code, "同一幂等键的请求指纹不一致")
    return int(row.response_status), dict(row.response_snapshot or {})


def put_idempotent_response(
    session: Session,
    *,
    actor: str,
    idempotency_operation: str,
    idempotency_key: str | None,
    request_fingerprint: str,
    response_status: int,
    response_snapshot: dict[str, object],
    conflict_code: str,
) -> None:
    if idempotency_key is None:
        return
    existing = session.get(KpiV7IdempotencyRecord, (actor, idempotency_operation, idempotency_key))
    if existing is not None:
        expires_at = (
            existing.expires_at if existing.expires_at.tzinfo is not None else existing.expires_at.replace(tzinfo=UTC)
        )
        if expires_at > _now():
            if existing.request_fingerprint != request_fingerprint:
                raise KpiConfigError(409, conflict_code, "同一幂等键的请求指纹不一致")
            return
        session.delete(existing)
        session.flush()
    now = _now()
    session.add(
        KpiV7IdempotencyRecord(
            actor=actor,
            idempotency_operation=idempotency_operation,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            response_status=response_status,
            response_snapshot=response_snapshot,
            created_at=now,
            expires_at=now + IDEMPOTENCY_RETENTION,
        )
    )


# ---------------------------------------------------------------------------
# 测量单元
# ---------------------------------------------------------------------------


def update_measurement_unit(
    session: Session,
    measurement_unit_id: str,
    patch: KpiMeasurementUnitPatchV7,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
) -> KpiMeasurementUnitV7:
    row = repository.get_unit_row(session, measurement_unit_id)
    _check_revision("measurement_unit", row, patch.expected_revision)
    before = _unit_snapshot(row)
    if patch.name_zh is not None:
        row.name_zh = patch.name_zh
    if patch.name_en is not None:
        row.name_en = patch.name_en
    if patch.inspection_enabled is not None:
        row.inspection_enabled = patch.inspection_enabled
    row.revision = int(row.revision) + 1
    row.updated_at = _now()
    session.flush()
    dto = repository.unit_dto(session, row)
    _append_audit(
        session,
        entity_type="measurement_unit",
        entity_id=row.measurement_unit_id,
        action=KpiAuditActionV7.UPDATE,
        before=before,
        after=_unit_snapshot(row),
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="updateKpiMeasurementUnitV7",
        idempotency_key=None,
        request_fingerprint=request_fingerprint,
        response_status=200,
        response_snapshot=dto.model_dump(mode="json"),
        change_reason=patch.change_reason,
    )
    return dto


# ---------------------------------------------------------------------------
# 指标定义
# ---------------------------------------------------------------------------


def update_metric_definition(
    session: Session,
    metric_definition_id: str,
    patch: KpiMetricDefinitionPatchV7,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
) -> KpiMetricDefinitionV7:
    row = repository.get_metric_row(session, metric_definition_id)
    _check_revision("metric_definition", row, patch.expected_revision)
    before = _metric_snapshot(row)
    if patch.name_zh is not None:
        row.name_zh = patch.name_zh
    if patch.name_en is not None:
        row.name_en = patch.name_en
    if patch.unit_code is not None:
        row.unit_code = patch.unit_code.value
    if patch.display_unit is not None:
        row.display_unit = patch.display_unit
    if patch.primary_behavior is not None:
        row.primary_behavior = patch.primary_behavior.value
    if patch.lifecycle_state is not None:
        row.lifecycle_state = patch.lifecycle_state
    if patch.tag_ids is not None:
        tags = [session.get(KpiV7TagDefinition, tag_id) for tag_id in patch.tag_ids]
        missing = [tag_id for tag_id, tag in zip(patch.tag_ids, tags, strict=True) if tag is None]
        if missing:
            raise KpiConfigError(404, "kpi_tag_not_found", "附加标签不存在", {"tag_ids": missing})
        session.execute(delete(KpiV7MetricTag).where(KpiV7MetricTag.metric_definition_id == metric_definition_id))
        for tag_id in patch.tag_ids:
            session.add(
                KpiV7MetricTag(
                    metric_definition_id=metric_definition_id,
                    tag_id=tag_id,
                    source=KpiAuditSourceV7.API.value,
                    assigned_by=actor,
                    assigned_at=_now(),
                )
            )
    row.revision = int(row.revision) + 1
    row.updated_at = _now()
    session.flush()
    dto = repository.metric_dto(session, row)
    _append_audit(
        session,
        entity_type="metric_definition",
        entity_id=row.metric_definition_id,
        action=KpiAuditActionV7.UPDATE,
        before=before,
        after=_metric_snapshot(row),
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="updateKpiMetricDefinitionV7",
        idempotency_key=None,
        request_fingerprint=request_fingerprint,
        response_status=200,
        response_snapshot=dto.model_dump(mode="json"),
        change_reason=patch.change_reason,
    )
    return dto


# ---------------------------------------------------------------------------
# 测量绑定
# ---------------------------------------------------------------------------


def resolve_binding(
    session: Session,
    binding_id: str,
    patch: KpiMeasurementBindingPatchV7,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
) -> KpiMeasurementBindingV7:
    row = repository.get_binding_row(session, binding_id)
    _check_revision("binding", row, patch.expected_revision)
    if row.state == "confirmed":
        raise KpiConfigError(409, "kpi_binding_not_correctable", "已确认绑定不可按候选绑定处理")
    if patch.state == "confirmed":
        metric = session.get(KpiV7MetricDefinition, row.metric_definition_id)
        if metric is None:
            raise KpiConfigError(409, "kpi_binding_identity_conflict", "指标定义不存在")
        duplicate = session.scalars(
            select(KpiV7MeasurementBinding).where(
                KpiV7MeasurementBinding.measurement_unit_id == row.measurement_unit_id,
                KpiV7MeasurementBinding.object_key == row.object_key,
                KpiV7MeasurementBinding.metric_definition_id == row.metric_definition_id,
                KpiV7MeasurementBinding.state == "confirmed",
                KpiV7MeasurementBinding.binding_id != row.binding_id,
            )
        ).first()
        if duplicate is not None:
            raise KpiConfigError(409, "kpi_binding_identity_conflict", "confirmed 绑定身份重复")
    before = _binding_snapshot(session, row)
    row.state = patch.state
    row.revision = int(row.revision) + 1
    row.updated_at = _now()
    session.flush()
    dto = repository.binding_dto(session, row)
    _append_audit(
        session,
        entity_type="binding",
        entity_id=row.binding_id,
        action=KpiAuditActionV7.UPDATE,
        before=before,
        after=_binding_snapshot(session, row),
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="resolveKpiMeasurementBindingV7",
        idempotency_key=None,
        request_fingerprint=request_fingerprint,
        response_status=200,
        response_snapshot=dto.model_dump(mode="json"),
        change_reason=patch.change_reason,
    )
    return dto


# ---------------------------------------------------------------------------
# 标签
# ---------------------------------------------------------------------------


def _generate_tag_code(session: Session, name: str) -> str:
    base = "tag_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
    code = base
    suffix = 2
    while session.get(KpiV7TagDefinition, f"tag_{code.removeprefix('tag_')}") is not None or (
        session.scalars(select(KpiV7TagDefinition).where(KpiV7TagDefinition.tag_code == code)).first() is not None
    ):
        code = f"{base}_{suffix}"
        suffix += 1
    return code


def create_tag(
    session: Session,
    payload: KpiTagCreateV7,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
    idempotency_key: str | None = None,
) -> tuple[KpiTagV7, bool]:
    """创建附加标签；返回 DTO 与是否为幂等重放。"""
    replay = get_idempotent_response(
        session,
        actor=actor,
        idempotency_operation="createKpiTagV7",
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        conflict_code="kpi_idempotency_conflict",
    )
    if replay is not None:
        return KpiTagV7.model_validate(replay[1]), True
    code = _generate_tag_code(session, payload.name)
    tag_id = _new_id("tag")
    now = _now()
    row = KpiV7TagDefinition(
        tag_id=tag_id,
        tag_code=code,
        name=payload.name,
        description=payload.description,
        color=payload.color,
        state=payload.state.value,
        system_seeded=False,
        sort_order=payload.sort_order,
        revision=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    dto = repository.tag_dto(session, row)
    _append_audit(
        session,
        entity_type="tag",
        entity_id=row.tag_id,
        action=KpiAuditActionV7.CREATE,
        before=None,
        after=_tag_snapshot(row),
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="createKpiTagV7",
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        response_status=201,
        response_snapshot=dto.model_dump(mode="json"),
    )
    put_idempotent_response(
        session,
        actor=actor,
        idempotency_operation="createKpiTagV7",
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        response_status=201,
        response_snapshot=dto.model_dump(mode="json"),
        conflict_code="kpi_idempotency_conflict",
    )
    return dto, False


def update_tag(
    session: Session,
    tag_id: str,
    patch: KpiTagPatchV7,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
) -> KpiTagV7:
    row = repository.get_tag_row(session, tag_id)
    _check_revision("tag", row, patch.expected_revision)
    before = _tag_snapshot(row)
    if patch.name is not None:
        row.name = patch.name
    if patch.description is not None:
        row.description = patch.description
    if patch.color is not None:
        row.color = patch.color
    if patch.state is not None:
        row.state = patch.state.value
    if patch.sort_order is not None:
        row.sort_order = patch.sort_order
    row.revision = int(row.revision) + 1
    row.updated_at = _now()
    session.flush()
    dto = repository.tag_dto(session, row)
    _append_audit(
        session,
        entity_type="tag",
        entity_id=row.tag_id,
        action=KpiAuditActionV7.UPDATE,
        before=before,
        after=_tag_snapshot(row),
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="updateKpiTagV7",
        idempotency_key=None,
        request_fingerprint=request_fingerprint,
        response_status=200,
        response_snapshot=dto.model_dump(mode="json"),
        change_reason=patch.change_reason,
    )
    return dto


def delete_tag(
    session: Session,
    tag_id: str,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
) -> None:
    row = repository.get_tag_row(session, tag_id)
    if row is None:
        raise KpiConfigError(404, "kpi_tag_not_found", "标签不存在")
    usage_count = int(
        session.scalar(select(KpiV7MetricTag.metric_definition_id).where(KpiV7MetricTag.tag_id == tag_id).limit(1))
        is not None
    )
    if usage_count:
        raise KpiConfigError(409, "kpi_tag_in_use", "使用中的标签不可删除")
    before = _tag_snapshot(row)
    session.delete(row)
    session.flush()
    _append_audit(
        session,
        entity_type="tag",
        entity_id=tag_id,
        action=KpiAuditActionV7.DELETE,
        before=before,
        after=None,
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="deleteKpiTagV7",
        idempotency_key=None,
        request_fingerprint=request_fingerprint,
        response_status=204,
        response_snapshot=None,
    )


# ---------------------------------------------------------------------------
# 基线
# ---------------------------------------------------------------------------


def update_baseline(
    session: Session,
    baseline_id: str,
    patch: KpiBaselinePatchV7,
    *,
    actor: str,
    request_id: str,
    request_fingerprint: str,
) -> KpiBaselineV7:
    # 先用条件更新占用 revision，再读取当前行：并发写同一 expected_revision 时
    # 只有一个事务能命中，另一个稳定返回 409，避免读后写造成的丢失更新。
    guarded = session.execute(
        sa_update(KpiV7Baseline)
        .where(
            KpiV7Baseline.baseline_id == baseline_id,
            KpiV7Baseline.revision == patch.expected_revision,
        )
        .values(revision=patch.expected_revision + 1)
        .execution_options(synchronize_session=False)
    )
    if guarded.rowcount != 1:
        row = repository.get_baseline_row(session, baseline_id)
        _check_revision("baseline", row, patch.expected_revision)
        raise KpiConfigError(
            409,
            "kpi_baseline_revision_conflict",
            "资源已被其他请求更新",
            {"expected_revision": int(patch.expected_revision), "current_revision": int(row.revision)},
        )
    row = repository.get_baseline_row(session, baseline_id)
    if row is None:  # pragma: no cover - 条件更新命中后行必然存在
        raise KpiConfigError(404, "kpi_baseline_not_found", "资源不存在")
    metric = session.get(KpiV7MetricDefinition, row.metric_definition_id)
    if metric is None or metric.primary_behavior != KpiPrimaryBehaviorV7.CPU_GUARD.value:
        raise KpiConfigError(409, "kpi_baseline_unsupported_metric", "只有 CPU 指标可以建立基线")
    before = _baseline_snapshot(row)
    before["revision"] = int(patch.expected_revision)
    old_value = row.baseline_value
    row.baseline_value = patch.baseline_value
    row.state = "no_baseline" if patch.baseline_value is None else "active"
    row.revision = int(patch.expected_revision) + 1
    row.value_updated_by = actor
    row.value_updated_at = _now()
    row.updated_at = row.value_updated_at
    session.add(
        KpiV7BaselineRevision(
            baseline_revision_id=_new_id("baseline_revision"),
            baseline_id=row.baseline_id,
            revision=row.revision,
            before_value=old_value,
            after_value=patch.baseline_value,
            actor=actor,
            reason=patch.change_reason,
            changed_at=row.updated_at,
        )
    )
    session.flush()
    dto = repository.baseline_dto(session, row)
    _append_audit(
        session,
        entity_type="baseline",
        entity_id=row.baseline_id,
        action=KpiAuditActionV7.VALUE_CHANGE,
        before=before,
        after=_baseline_snapshot(row),
        actor=actor,
        source=KpiAuditSourceV7.API,
        request_id=request_id,
        idempotency_operation="updateKpiBaselineV7",
        idempotency_key=None,
        request_fingerprint=request_fingerprint,
        response_status=200,
        response_snapshot=dto.model_dump(mode="json"),
        change_reason=patch.change_reason,
    )
    return dto


def import_failure(
    *,
    status_code: int,
    code: str,
    message: str,
    failure_kind: str,
    filename: str,
    error_limit: int,
    truncated: bool,
    errors: list[dict[str, object]],
) -> KpiConfigError:
    detail = KpiImportFailureDetailV7(
        failure_kind=failure_kind,  # type: ignore[arg-type]
        filename=filename,
        error_limit=error_limit,
        truncated=truncated,
        errors=errors,  # type: ignore[arg-type]
    ).model_dump(mode="json")
    return KpiConfigError(status_code, code, message, detail)
