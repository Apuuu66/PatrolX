"""046 指标阈值服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from app.models.db import KpiMetricThreshold, KpiThresholdAudit, session_factory
from app.models.kpi import KpiError, KpiErrorCode, KpiMetric, KpiPage, KpiThreshold, KpiThresholdPutRequest
from app.models.kpi import KpiThresholdAudit as KpiThresholdAuditModel
from app.services.kpi.metrics import _metric, _metric_model


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _threshold_model(row: KpiMetricThreshold) -> KpiThreshold:
    return KpiThreshold(
        comparison=row.comparison,
        warn_value=row.warn_value,
        fail_value=row.fail_value,
        revision=row.revision,
    )


def _validate_values(comparison: str, warn_value: float | None, fail_value: float | None) -> None:
    if warn_value is None and fail_value is None:
        raise KpiError(KpiErrorCode.THRESHOLD_INVALID, "warn_value 与 fail_value 至少填写一项")
    if warn_value is not None and fail_value is not None:
        if comparison == "above" and not warn_value < fail_value:
            raise KpiError(KpiErrorCode.THRESHOLD_INVALID, "高于阈值要求 warn_value < fail_value")
        if comparison == "below" and not warn_value > fail_value:
            raise KpiError(KpiErrorCode.THRESHOLD_INVALID, "低于阈值要求 warn_value > fail_value")


def put_threshold(metric_id: str, request: KpiThresholdPutRequest) -> KpiMetric:
    _validate_values(request.comparison.value, request.warn_value, request.fail_value)
    with session_factory() as session:
        metric = _metric(session, metric_id)
        before = _threshold_model(metric.threshold) if metric.threshold is not None else None
        row = metric.threshold
        if row is None:
            row = KpiMetricThreshold(
                metric_id=metric.metric_id,
                comparison=request.comparison.value,
                warn_value=request.warn_value,
                fail_value=request.fail_value,
                revision=1,
                updated_by=request.actor,
                updated_at=_utc_now(),
                metric=metric,
            )
            session.add(row)
        else:
            row.comparison = request.comparison.value
            row.warn_value = request.warn_value
            row.fail_value = request.fail_value
            row.revision += 1
            row.updated_by = request.actor
            row.updated_at = _utc_now()
        session.add(
            KpiThresholdAudit(
                audit_id=f"audit_{uuid4().hex}",
                metric_id=metric.metric_id,
                before=before.model_dump(mode="json") if before else None,
                after=_threshold_model(row).model_dump(mode="json"),
                actor=request.actor,
                created_at=row.updated_at,
            )
        )
        session.commit()
        session.refresh(metric)
        return _metric_model(metric)


def delete_threshold(metric_id: str, actor: str = "local") -> KpiMetric:
    """删除阈值并写 after=null 审计。"""
    with session_factory() as session:
        metric = _metric(session, metric_id)
        before = _threshold_model(metric.threshold) if metric.threshold is not None else None
        if metric.threshold is not None:
            session.delete(metric.threshold)
            metric.threshold = None
            session.add(
                KpiThresholdAudit(
                    audit_id=f"audit_{uuid4().hex}",
                    metric_id=metric.metric_id,
                    before=before.model_dump(mode="json") if before else None,
                    after=None,
                    actor=actor,
                    created_at=_utc_now(),
                )
            )
            session.commit()
            session.refresh(metric)
        return _metric_model(metric)


def list_threshold_audits(metric_id: str, *, page: int = 1, page_size: int = 10) -> KpiPage[KpiThresholdAuditModel]:
    with session_factory() as session:
        metric = _metric(session, metric_id)
        rows = session.scalars(
            select(KpiThresholdAudit)
            .where(KpiThresholdAudit.metric_id == metric.metric_id)
            .order_by(KpiThresholdAudit.created_at.desc(), KpiThresholdAudit.audit_id.desc())
        ).all()
        total = len(rows)
        start = (page - 1) * page_size

        def model(row: KpiThresholdAudit) -> KpiThresholdAuditModel:
            return KpiThresholdAuditModel(
                audit_id=row.audit_id,
                metric_id=row.metric_id,
                before=KpiThreshold.model_validate(row.before) if row.before else None,
                after=KpiThreshold.model_validate(row.after) if row.after else None,
                actor=row.actor,
                created_at=row.created_at,
            )

        return KpiPage[KpiThresholdAuditModel](
            items=[model(row) for row in rows[start : start + page_size]],
            page=page,
            page_size=page_size,
            total=total,
        )


__all__ = ["delete_threshold", "list_threshold_audits", "put_threshold"]
