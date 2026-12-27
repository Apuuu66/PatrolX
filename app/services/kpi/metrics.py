"""046 测量指标资产服务。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import KpiMetric as KpiMetricRow
from app.models.db import KpiUnit as KpiUnitRow
from app.models.db import session_factory
from app.models.kpi import KpiError, KpiErrorCode, KpiMetric, KpiMetricPatchRequest, KpiPage, KpiTag, KpiThreshold


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _metric_model(row: KpiMetricRow) -> KpiMetric:
    threshold = row.threshold
    return KpiMetric(
        metric_id=row.metric_id,
        unit_id=row.unit_id,
        column_name=row.column_name,
        column_norm=row.column_norm,
        display_name=row.display_name,
        lookup_metric_id=row.lookup_metric_id,
        name_zh=row.name_zh,
        unit_text=row.unit_text,
        ignored=row.ignored,
        key=bool(row.key_metric),
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        last_task_id=row.last_task_id,
        threshold=None
        if threshold is None
        else KpiThreshold(
            comparison=threshold.comparison,
            warn_value=threshold.warn_value,
            fail_value=threshold.fail_value,
            revision=threshold.revision,
        ),
        tags=[
            KpiTag(
                tag_id=tag.tag_id,
                preset_key=tag.preset_key,
                name=tag.name,
                color=tag.color,
                sort_order=tag.sort_order,
                enabled=tag.enabled,
                created_at=tag.created_at,
                updated_at=tag.updated_at,
            )
            for tag in row.tags
        ],
    )


def _metric(session: Session, metric_id: str) -> KpiMetricRow:
    row = session.scalars(select(KpiMetricRow).where(KpiMetricRow.metric_id == metric_id)).first()
    if row is None:
        raise KpiError(KpiErrorCode.METRIC_NOT_FOUND, "测量指标不存在", status_code=404)
    return row


def list_unit_metrics(
    unit_id: str,
    *,
    ignored: bool | None = None,
    tag_id: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 10,
) -> KpiPage[KpiMetric]:

    with session_factory() as session:
        unit = session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_id == unit_id)).first()
        if unit is None:
            raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "测量单元不存在", status_code=404)
        rows = sorted(
            unit.metrics,
            key=lambda item: (item.ignored, item.column_name.casefold()),
        )
        if ignored is not None:
            rows = [row for row in rows if bool(row.ignored) == ignored]
        if tag_id:
            rows = [row for row in rows if any(tag.tag_id == tag_id for tag in row.tags)]
        if keyword:
            lowered = keyword.casefold()
            rows = [
                row
                for row in rows
                if lowered in row.column_name.casefold()
                or lowered in row.display_name.casefold()
                or lowered in (row.name_zh or "").casefold()
            ]
        total = len(rows)
        start = (page - 1) * page_size
        return KpiPage[KpiMetric](
            items=[_metric_model(row) for row in rows[start : start + page_size]],
            page=page,
            page_size=page_size,
            total=total,
        )


def list_metrics(
    *,
    keyword: str | None = None,
    ignored: bool | None = None,
    tag_id: str | None = None,
    has_threshold: bool | None = None,
    page: int = 1,
    page_size: int = 10,
) -> KpiPage[KpiMetric]:
    """跨单元指标检索，供阈值维护入口使用。"""
    with session_factory() as session:
        rows = session.scalars(select(KpiMetricRow)).all()
        if ignored is not None:
            rows = [row for row in rows if bool(row.ignored) == ignored]
        if has_threshold is not None:
            rows = [row for row in rows if (row.threshold is not None) == has_threshold]
        if tag_id:
            rows = [row for row in rows if any(tag.tag_id == tag_id for tag in row.tags)]
        if keyword:
            lowered = keyword.casefold()
            rows = [
                row
                for row in rows
                if lowered in row.column_name.casefold()
                or lowered in row.display_name.casefold()
                or lowered in (row.name_zh or "").casefold()
            ]
        rows = sorted(rows, key=lambda item: (item.column_name.casefold(), item.unit_id))
        total = len(rows)
        start = (page - 1) * page_size
        return KpiPage[KpiMetric](
            items=[_metric_model(row) for row in rows[start : start + page_size]],
            page=page,
            page_size=page_size,
            total=total,
        )


def update_metric(metric_id: str, request: KpiMetricPatchRequest) -> KpiMetric:
    """维护指标展示名、忽略与关键标记；不改变指标身份。"""
    with session_factory() as session:
        row = _metric(session, metric_id)
        if request.key is True and row.ignored:
            raise KpiError(
                KpiErrorCode.METRIC_FLAG_CONFLICT,
                "已忽略指标不能标记为关键指标",
                status_code=400,
            )
        if request.ignored is not None:
            row.ignored = request.ignored
        if request.key is not None:
            row.key_metric = request.key
        if request.display_name is not None:
            cleaned = request.display_name.strip()
            row.display_name = cleaned or row.column_name
        row.last_seen_at = row.last_seen_at
        session.commit()
        session.refresh(row)
        return _metric_model(row)


__all__ = ["list_metrics", "list_unit_metrics", "update_metric"]
