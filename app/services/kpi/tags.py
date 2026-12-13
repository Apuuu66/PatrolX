"""046 指标标签字典与打标服务。"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from app.models.db import KpiMetricTag, ensure_kpi_tags, runtime_sqlite_engine, session_factory
from app.models.db import KpiTag as KpiTagRow
from app.models.kpi import (
    KpiError,
    KpiErrorCode,
    KpiMetric,
    KpiTag,
    KpiTagCreateRequest,
    KpiTagListRequest,
    KpiTagPatchRequest,
)
from app.services.kpi.metrics import _metric, _metric_model

_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _tag_model(row: KpiTagRow) -> KpiTag:
    return KpiTag(
        tag_id=row.tag_id,
        preset_key=row.preset_key,
        name=row.name,
        color=row.color,
        sort_order=row.sort_order,
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _tag(session, tag_id: str) -> KpiTagRow:
    row = session.scalars(select(KpiTagRow).where(KpiTagRow.tag_id == tag_id)).first()
    if row is None:
        raise KpiError(KpiErrorCode.TAG_NOT_FOUND, "标签不存在", status_code=404)
    return row


def list_tags(
    *,
    enabled: bool | None = None,
    page: int = 1,
    page_size: int = 10,
) -> object:
    from app.models.kpi import KpiPage

    with session_factory() as session:
        rows = session.scalars(select(KpiTagRow)).all()
        if enabled is not None:
            rows = [row for row in rows if bool(row.enabled) == enabled]
        rows = sorted(rows, key=lambda item: (item.sort_order, item.name))
        total = len(rows)
        start = (page - 1) * page_size
        return KpiPage[KpiTag](
            items=[_tag_model(row) for row in rows[start : start + page_size]],
            page=page,
            page_size=page_size,
            total=total,
        )


def tag_options() -> list[KpiTag]:
    ensure_kpi_tags(runtime_sqlite_engine())
    with session_factory() as session:
        rows = session.scalars(select(KpiTagRow).where(KpiTagRow.enabled.is_(True))).all()
        return [_tag_model(row) for row in sorted(rows, key=lambda item: (item.sort_order, item.name))]


def create_tag(request: KpiTagCreateRequest) -> KpiTag:
    if request.color is not None and not _COLOR_RE.fullmatch(request.color):
        raise KpiError(KpiErrorCode.TAG_INVALID, "标签颜色格式非法", detail={"field": "color"})
    name = request.name.strip()
    if not name:
        raise KpiError(KpiErrorCode.TAG_INVALID, "标签名称不能为空", detail={"field": "name"})
    with session_factory() as session:
        if session.scalars(select(KpiTagRow).where(KpiTagRow.name == name)).first() is not None:
            raise KpiError(KpiErrorCode.TAG_NAME_CONFLICT, "标签名称已存在", status_code=409, detail={"name": name})
        now = _utc_now()
        row = KpiTagRow(
            tag_id=f"tag_{uuid4().hex}",
            preset_key=None,
            name=name,
            color=request.color,
            sort_order=request.sort_order,
            enabled=True,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return _tag_model(row)


def update_tag(tag_id: str, request: KpiTagPatchRequest) -> KpiTag:
    if request.color is not None and not _COLOR_RE.fullmatch(request.color):
        raise KpiError(KpiErrorCode.TAG_INVALID, "标签颜色格式非法", detail={"field": "color"})
    with session_factory() as session:
        row = _tag(session, tag_id)
        if request.name is not None:
            cleaned = request.name.strip()
            if not cleaned:
                raise KpiError(KpiErrorCode.TAG_INVALID, "标签名称不能为空", detail={"field": "name"})
            conflict = session.scalars(select(KpiTagRow).where(KpiTagRow.name == cleaned)).first()
            if conflict is not None and conflict.tag_id != tag_id:
                raise KpiError(
                    KpiErrorCode.TAG_NAME_CONFLICT, "标签名称已存在", status_code=409, detail={"name": cleaned}
                )
            row.name = cleaned
        if request.color is not None:
            row.color = request.color
        if request.sort_order is not None:
            row.sort_order = request.sort_order
        row.updated_at = _utc_now()
        session.commit()
        session.refresh(row)
        return _tag_model(row)


def set_tag_enabled(tag_id: str, enabled: bool) -> KpiTag:
    with session_factory() as session:
        row = _tag(session, tag_id)
        row.enabled = enabled
        row.updated_at = _utc_now()
        session.commit()
        session.refresh(row)
        return _tag_model(row)


def delete_tag(tag_id: str) -> None:
    with session_factory() as session:
        row = _tag(session, tag_id)
        if row.preset_key is not None:
            raise KpiError(KpiErrorCode.TAG_PRESET_UNDELETABLE, "预置标签不可删除", status_code=409)
        session.query(KpiMetricTag).where(KpiMetricTag.tag_id == tag_id).delete(synchronize_session=False)
        session.delete(row)
        session.commit()


def set_metric_tags(metric_id: str, request: KpiTagListRequest) -> KpiMetric:
    """整体替换指标标签；标签不参与判定。"""
    tag_ids = list(dict.fromkeys(request.tag_ids))
    with session_factory() as session:
        metric = _metric(session, metric_id)
        rows = session.scalars(select(KpiTagRow).where(KpiTagRow.tag_id.in_(tag_ids))).all()
        found = {row.tag_id for row in rows}
        missing = [item for item in tag_ids if item not in found]
        if missing:
            raise KpiError(KpiErrorCode.TAG_NOT_FOUND, "标签不存在", status_code=404, detail={"tag_id": missing[0]})
        session.query(KpiMetricTag).where(KpiMetricTag.metric_id == metric.metric_id).delete(synchronize_session=False)
        for tag_id in tag_ids:
            session.add(KpiMetricTag(metric_id=metric.metric_id, tag_id=tag_id))
        session.commit()
        session.refresh(metric)
        return _metric_model(metric)


__all__ = [
    "create_tag",
    "delete_tag",
    "list_tags",
    "set_metric_tags",
    "set_tag_enabled",
    "tag_options",
    "update_tag",
]
