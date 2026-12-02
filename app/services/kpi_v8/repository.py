"""KPI v8 数据库仓储。

v8 采用追加式表；本模块只封装持久化与幂等写入口，不承载资源导入语义和
任务 CSV 发现逻辑。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import KpiV8Audit, KpiV8ImportEvent, KpiV8MetricAlias, KpiV8Resource, KpiV8Setting, KpiV8UnitFragment


def upsert_resource(
    session: Session,
    *,
    resource_id: str,
    resource_type: str,
    resource_code: str,
    name_zh: str,
    name_en: str,
    semantic_key: str,
    source: str,
    created_at: datetime,
    updated_at: datetime,
    uom_code: str | None = None,
    enabled: bool = True,
    source_import_event_id: str | None = None,
) -> tuple[KpiV8Resource, str]:
    """按 resource_id 幂等写入；已存在时不覆盖管理员或导入后修改。"""
    existing = session.get(KpiV8Resource, resource_id)
    if existing is not None:
        return existing, "skipped"
    resource = KpiV8Resource(
        resource_id=resource_id,
        resource_type=resource_type,
        resource_code=resource_code,
        name_zh=name_zh,
        name_en=name_en,
        semantic_key=semantic_key,
        uom_code=uom_code,
        enabled=enabled,
        source=source,
        source_import_event_id=source_import_event_id,
        revision=0,
        created_at=created_at,
        updated_at=updated_at,
    )
    session.add(resource)
    session.flush()
    return resource, "created"


def list_resources(session: Session) -> list[KpiV8Resource]:
    """返回资源稳定排序列表。"""
    return list(
        session.scalars(select(KpiV8Resource).order_by(KpiV8Resource.resource_type, KpiV8Resource.resource_id)).all()
    )


def upsert_unit_fragment(
    session: Session,
    *,
    unit_resource_id: str,
    fragment: str,
    origin: str,
    created_at: datetime,
    updated_at: datetime,
    fragment_override: bool = False,
    enabled: bool = True,
) -> tuple[KpiV8UnitFragment, str]:
    """按单元和片段幂等写入，不覆盖人工修改。"""
    existing = session.get(KpiV8UnitFragment, (unit_resource_id, fragment))
    if existing is not None:
        return existing, "skipped"
    row = KpiV8UnitFragment(
        unit_resource_id=unit_resource_id,
        fragment=fragment,
        fragment_override=fragment_override,
        origin=origin,
        enabled=enabled,
        revision=0,
        created_at=created_at,
        updated_at=updated_at,
    )
    session.add(row)
    session.flush()
    return row, "created"


def list_unit_fragments(session: Session, unit_resource_id: str) -> list[KpiV8UnitFragment]:
    """返回单元片段稳定排序列表。"""
    return list(
        session.scalars(
            select(KpiV8UnitFragment)
            .where(KpiV8UnitFragment.unit_resource_id == unit_resource_id)
            .order_by(KpiV8UnitFragment.fragment)
        ).all()
    )


def upsert_metric_alias(
    session: Session,
    *,
    metric_resource_id: str,
    alias_key: str,
    normalized_alias: str,
    origin: str,
    created_at: datetime,
    updated_at: datetime,
    enabled: bool = True,
) -> tuple[KpiV8MetricAlias, str]:
    """按指标与规范化别名幂等写入。"""
    existing = session.scalars(
        select(KpiV8MetricAlias).where(
            KpiV8MetricAlias.metric_resource_id == metric_resource_id,
            KpiV8MetricAlias.normalized_alias == normalized_alias,
        )
    ).first()
    if existing is not None:
        return existing, "skipped"
    row = KpiV8MetricAlias(
        metric_resource_id=metric_resource_id,
        alias_key=alias_key,
        normalized_alias=normalized_alias,
        origin=origin,
        enabled=enabled,
        revision=0,
        created_at=created_at,
        updated_at=updated_at,
    )
    session.add(row)
    session.flush()
    return row, "created"


def list_metric_aliases(session: Session, metric_resource_id: str) -> list[KpiV8MetricAlias]:
    """返回指标别名稳定排序列表。"""
    return list(
        session.scalars(
            select(KpiV8MetricAlias)
            .where(KpiV8MetricAlias.metric_resource_id == metric_resource_id)
            .order_by(KpiV8MetricAlias.normalized_alias)
        ).all()
    )


def record_import_event(
    session: Session,
    *,
    event_id: str,
    mode: str,
    status: str,
    file_sha256: str,
    counts: dict[str, int],
    actor: str,
    request_id: str | None = None,
    created_at: datetime | None = None,
    completed_at: datetime | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> KpiV8ImportEvent:
    """写入导入事件；调用方决定事务边界。"""
    now = created_at or completed_at
    if now is None:
        raise ValueError("导入事件必须提供 UTC created_at 或 completed_at")
    row = KpiV8ImportEvent(
        event_id=event_id,
        mode=mode,
        status=status,
        file_sha256=file_sha256,
        counts=counts,
        errors=errors or [],
        actor=actor,
        request_id=request_id,
        created_at=now,
        completed_at=completed_at,
    )
    session.add(row)
    return row


def record_audit(
    session: Session,
    *,
    audit_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    actor: str,
    source: str,
    created_at: datetime,
    before_snapshot: dict[str, Any] | None = None,
    after_snapshot: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> KpiV8Audit:
    """写入配置审计；调用方决定事务边界。"""
    row = KpiV8Audit(
        audit_id=audit_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        before_snapshot=before_snapshot,
        after_snapshot=after_snapshot,
        actor=actor,
        source=source,
        request_id=request_id,
        created_at=created_at,
    )
    session.add(row)
    return row


def set_setting(session: Session, setting_key: str, value: dict[str, Any], *, updated_at: datetime) -> KpiV8Setting:
    """写入或覆盖全局设置。"""
    row = session.get(KpiV8Setting, setting_key)
    if row is None:
        row = KpiV8Setting(setting_key=setting_key, value=value, updated_at=updated_at)
        session.add(row)
    else:
        row.value = value
        row.updated_at = updated_at
    return row


def get_setting(session: Session, setting_key: str) -> dict[str, Any]:
    """读取全局设置，不存在时返回空对象。"""
    row = session.get(KpiV8Setting, setting_key)
    return dict(row.value) if row is not None else {}
