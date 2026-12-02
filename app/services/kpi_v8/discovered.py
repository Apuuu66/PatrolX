"""KPI v8 发现指标长期治理。

发现指标来自任务快照中的表头列；本模块只持久化与治理指标定义本身，
不创建测量单元绑定，也不根据列名相似度推断主行为。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.api.errors import AppError
from app.models.db import KpiV8DiscoveredMetric, session_factory
from app.models.kpi_v8 import (
    KpiDiscoveredMetricPageV8,
    KpiDiscoveredMetricPatchV8,
    KpiDiscoveredMetricV8,
    KpiPrimaryBehaviorV8,
)
from app.services.kpi_v8.presets import get_preset_setting
from app.services.kpi_v8.repository import record_audit
from app.services.kpi_v8.resources import normalize_text_key

STALE_AFTER_DAYS = 30
_AUDIT_SOURCE = "kpi_v8_discovered_metric"


class DiscoveredMetricNotFoundError(AppError):
    """发现指标不存在。"""

    def __init__(self, source_column_key: str) -> None:
        super().__init__(
            "kpi_discovered_metric_not_found",
            "发现指标不存在",
            404,
            {"source_column_key": source_column_key},
        )


class DiscoveredMetricPatchError(AppError):
    """发现指标治理请求无效。"""

    def __init__(self, message: str) -> None:
        super().__init__("kpi_discovered_metric_invalid", message, 400)


def _utc_now() -> datetime:
    return datetime.now(UTC).astimezone(UTC)


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not value:
        return datetime(1970, 1, 1, tzinfo=UTC)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)


def _aware(value: datetime) -> datetime:
    """SQLite DateTime 可能返回 naive；统一视为 UTC。"""
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _has_threshold(session: Any, source_column_key: str) -> bool:
    """判断发现指标是否已有显式阈值声明。"""
    setting = get_preset_setting(session, "thresholds")
    items = setting.get("items")
    if not isinstance(items, list):
        return False
    return any(isinstance(item, Mapping) and item.get("metric_resource_id") == source_column_key for item in items)


def _display_only(primary_behavior: str, *, has_threshold: bool) -> bool:
    return primary_behavior == KpiPrimaryBehaviorV8.DISPLAY_ONLY.value and not has_threshold


def _snapshot_columns(snapshot: Mapping[str, Any]) -> list[tuple[str, str]]:
    """按 source_column_key 去重读取任务快照中的发现指标列。"""
    columns: dict[str, str] = {}
    for unit in snapshot.get("units", ()) if isinstance(snapshot.get("units", ()), (list, tuple)) else ():
        if not isinstance(unit, Mapping):
            continue
        for column in unit.get("columns", ()) if isinstance(unit.get("columns", ()), (list, tuple)) else ():
            if not isinstance(column, Mapping) or column.get("match_state") != "discovered":
                continue
            source_key = column.get("source_column_key")
            if not isinstance(source_key, str) or not source_key.strip():
                continue
            key = normalize_text_key(source_key)
            display_name = column.get("raw_header") or source_key
            columns.setdefault(key, display_name if isinstance(display_name, str) else key)
    return sorted(columns.items())


def sync_discovered_metrics_from_snapshot(snapshot: Mapping[str, Any]) -> None:
    """把任务快照中的发现指标合并进长期表；幂等且不自动改变主行为。"""
    columns = _snapshot_columns(snapshot)
    if not columns:
        return
    task_id = snapshot.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        return
    seen_at = _parse_timestamp(snapshot.get("published_at"))
    now = _utc_now()
    with session_factory() as session:
        for source_column_key, display_name in columns:
            row = session.get(KpiV8DiscoveredMetric, source_column_key)
            if row is None:
                primary_behavior = KpiPrimaryBehaviorV8.DISPLAY_ONLY.value
                row = KpiV8DiscoveredMetric(
                    source_column_key=source_column_key,
                    display_name=display_name,
                    normalized_key=source_column_key,
                    first_task_id=task_id,
                    last_task_id=task_id,
                    last_seen_at=seen_at,
                    ignored=False,
                    display_only=_display_only(
                        primary_behavior,
                        has_threshold=_has_threshold(session, source_column_key),
                    ),
                    primary_behavior=primary_behavior,
                    updated_by="system",
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                continue
            row.display_name = display_name or row.display_name
            row_last_seen = _aware(row.last_seen_at)
            if seen_at > row_last_seen:
                row.last_seen_at = seen_at
                row.last_task_id = task_id
            row.display_only = _display_only(
                row.primary_behavior,
                has_threshold=_has_threshold(session, source_column_key),
            )
            row.updated_at = now
        session.commit()


def list_discovered_metrics(
    *,
    keyword: str | None = None,
    only_stale: bool = False,
    page: int = 1,
    page_size: int = 50,
    now: datetime | None = None,
) -> KpiDiscoveredMetricPageV8:
    """分页读取长期发现指标；长期未出现按 30 天定义。"""
    current = (now or _utc_now()).astimezone(UTC)
    conditions = []
    if keyword:
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        conditions.append(
            KpiV8DiscoveredMetric.source_column_key.ilike(pattern, escape="\\")
            | KpiV8DiscoveredMetric.display_name.ilike(pattern, escape="\\")
            | KpiV8DiscoveredMetric.normalized_key.ilike(pattern, escape="\\")
        )
    if only_stale:
        conditions.append(KpiV8DiscoveredMetric.last_seen_at < current - timedelta(days=STALE_AFTER_DAYS))

    with session_factory() as session:
        statement = select(KpiV8DiscoveredMetric).where(*conditions)
        total = session.scalar(select(func.count()).select_from(KpiV8DiscoveredMetric).where(*conditions)) or 0
        rows = session.scalars(
            statement.order_by(
                KpiV8DiscoveredMetric.last_seen_at.desc(),
                KpiV8DiscoveredMetric.source_column_key.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        items = [
            KpiDiscoveredMetricV8(
                source_column_key=row.source_column_key,
                display_name=row.display_name,
                normalized_key=row.normalized_key,
                first_task_id=row.first_task_id,
                last_task_id=row.last_task_id,
                last_seen_at=_iso_timestamp(_aware(row.last_seen_at)),
                ignored=row.ignored,
                display_only=row.display_only,
            )
            for row in rows
        ]
    return KpiDiscoveredMetricPageV8(items=items, page=page, page_size=page_size, total=total)


def patch_discovered_metric(
    source_column_key: str,
    request: KpiDiscoveredMetricPatchV8,
    *,
    actor: str,
    request_id: str | None = None,
) -> KpiDiscoveredMetricV8:
    """更新发现指标的忽略状态或管理员显式主行为。"""
    if request.ignored is None and request.primary_behavior is None and request.note is None:
        raise DiscoveredMetricPatchError("治理请求为空")
    now = _utc_now()
    with session_factory() as session:
        row = session.get(KpiV8DiscoveredMetric, source_column_key)
        if row is None:
            raise DiscoveredMetricNotFoundError(source_column_key)
        before = {
            "ignored": row.ignored,
            "primary_behavior": row.primary_behavior,
            "display_only": row.display_only,
            "note": None,
        }
        original_ignored = row.ignored
        if request.ignored is not None:
            row.ignored = request.ignored
        if request.primary_behavior is not None:
            row.primary_behavior = request.primary_behavior.value
        row.display_only = _display_only(
            row.primary_behavior,
            has_threshold=_has_threshold(session, source_column_key),
        )
        row.updated_by = actor
        row.updated_at = now
        after = {
            "ignored": row.ignored,
            "primary_behavior": row.primary_behavior,
            "display_only": row.display_only,
            "note": request.note,
        }
        action = "ignore" if request.ignored is True and original_ignored is not True else "update"
        if request.ignored is False and original_ignored is True:
            action = "restore"
        canonical = json.dumps(
            {"key": source_column_key, "action": action, "at": now.isoformat(), "nonce": uuid.uuid4().hex},
            sort_keys=True,
            separators=(",", ":"),
        )
        record_audit(
            session,
            audit_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
            entity_type="kpi_v8_discovered_metric",
            entity_id=source_column_key,
            action=action,
            actor=actor,
            source=_AUDIT_SOURCE,
            created_at=now,
            before_snapshot=before,
            after_snapshot=after,
            request_id=request_id,
        )
        session.commit()
        return KpiDiscoveredMetricV8(
            source_column_key=row.source_column_key,
            display_name=row.display_name,
            normalized_key=row.normalized_key,
            first_task_id=row.first_task_id,
            last_task_id=row.last_task_id,
            last_seen_at=_iso_timestamp(_aware(row.last_seen_at)),
            ignored=row.ignored,
            display_only=row.display_only,
        )
