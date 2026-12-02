"""KPI v8 待处理项读取与冲突确认。

待处理事实来自任务快照；确认状态保存为长期全局设置。指标冲突确认会把
规范化列键沉淀为指标别名，供后续任务复用，本模块不做任何自动选择。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.api.errors import AppError
from app.core.config import settings
from app.models.db import KpiV8MetricAlias, KpiV8Resource, KpiV8Setting, session_factory
from app.models.kpi_v8 import (
    KpiPendingItemV8,
    KpiPendingKindV8,
    KpiPendingPageV8,
    KpiPendingResolveV8,
    KpiPendingStatusV8,
)
from app.services.kpi_v8.repository import record_audit, set_setting, upsert_metric_alias
from app.services.kpi_v8.resources import normalize_text_key

_RESOLUTION_SETTING_KEY = "pending_resolutions"
_AUDIT_SOURCE = "kpi_v8_pending"
_TITLE_BY_KIND = {
    KpiPendingKindV8.METRIC_CONFLICT: "指标列存在多个资源命中",
    KpiPendingKindV8.DISCOVERED_METRIC: "发现新指标列",
    KpiPendingKindV8.UNRECOGNIZED_UNIT: "发现未识别 KPI 文件",
    KpiPendingKindV8.FORMAT_ERROR: "KPI 文件格式错误",
}


class PendingNotFoundError(AppError):
    """待处理项不存在。"""

    def __init__(self, item_id: str) -> None:
        super().__init__("kpi_pending_not_found", "待处理项不存在", 404, {"item_id": item_id})


class PendingConflictError(AppError):
    """待处理项已被处理。"""

    def __init__(self, item_id: str) -> None:
        super().__init__("kpi_pending_conflict", "待处理项已被处理", 409, {"item_id": item_id})


class PendingResolveError(AppError):
    """确认请求与待处理项不匹配。"""

    def __init__(self, message: str, detail: dict[str, object] | None = None) -> None:
        super().__init__("kpi_pending_resolve_invalid", message, 400, detail)


def default_output_root() -> Path:
    """返回 API 使用的任务输出根目录。"""
    return settings.resolved(settings.output)


def _identity(kind: str, path: str, unit_ids: list[str], detail: str) -> str:
    canonical = json.dumps(
        {"kind": kind, "path": path, "unit_ids": unit_ids, "detail": detail},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _iso_timestamp(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "1970-01-01T00:00:00Z"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _candidate_ids(snapshot: Mapping[str, Any], unit_ids: list[str], column_key: str) -> list[str]:
    for unit in snapshot.get("units", []):
        if not isinstance(unit, Mapping) or unit.get("unit_id") not in unit_ids:
            continue
        for column in unit.get("columns", []):
            if not isinstance(column, Mapping) or column.get("source_column_key") != column_key:
                continue
            candidates = column.get("candidate_metric_resource_ids", [])
            if isinstance(candidates, list):
                return [str(item) for item in candidates if item]
    return []


def _item_payload(snapshot: Mapping[str, Any], record: Mapping[str, Any], unit_ids: list[str]) -> dict[str, str]:
    kind = str(record.get("kind", ""))
    path = str(record.get("path", ""))
    detail = str(record.get("detail", ""))
    payload: dict[str, str] = {"path": path, "detail": detail}
    if unit_ids:
        payload["unit_ids"] = ",".join(unit_ids)
    if kind in {KpiPendingKindV8.METRIC_CONFLICT.value, KpiPendingKindV8.DISCOVERED_METRIC.value}:
        payload["column_key"] = detail
        if kind == KpiPendingKindV8.METRIC_CONFLICT.value:
            payload["candidate_metric_resource_ids"] = ",".join(_candidate_ids(snapshot, unit_ids, detail))
    return payload


def _read_snapshot(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _pending_records(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    raw_records = snapshot.get("pending", [])
    if not isinstance(raw_records, list):
        return records
    known_kinds = {item.value for item in KpiPendingKindV8}
    for record in raw_records:
        if not isinstance(record, Mapping):
            continue
        kind = str(record.get("kind", ""))
        if kind not in known_kinds:
            continue
        unit_ids_raw = record.get("unit_ids", [])
        unit_ids = [str(item) for item in unit_ids_raw] if isinstance(unit_ids_raw, list) else []
        item = dict(record)
        item["unit_ids"] = unit_ids
        records.append(item)
    return records


def _build_items(
    snapshots: list[tuple[Path, dict[str, Any]]],
    resolutions: Mapping[str, Mapping[str, Any]],
) -> list[KpiPendingItemV8]:
    by_identity: dict[str, KpiPendingItemV8] = {}
    for _, snapshot in snapshots:
        task_id = str(snapshot.get("task_id", "")) or None
        created_at = _iso_timestamp(snapshot.get("published_at"))
        for record in _pending_records(snapshot):
            unit_ids = list(record.get("unit_ids", []))
            kind = str(record.get("kind", ""))
            path = str(record.get("path", ""))
            detail = str(record.get("detail", ""))
            item_id = _identity(kind, path, unit_ids, detail)
            status_value = str(resolutions.get(item_id, {}).get("status", KpiPendingStatusV8.OPEN.value))
            status = KpiPendingStatusV8(status_value)
            item = KpiPendingItemV8(
                item_id=item_id,
                kind=KpiPendingKindV8(kind),
                task_id=task_id,
                title=_TITLE_BY_KIND.get(KpiPendingKindV8(kind), "KPI 待处理项"),
                detail=detail or path or None,
                payload=_item_payload(snapshot, record, unit_ids),
                status=status,
                created_at=created_at,
            )
            existing = by_identity.get(item_id)
            if existing is None or item.created_at >= existing.created_at:
                by_identity[item_id] = item
    return sorted(by_identity.values(), key=lambda item: (item.created_at, item.item_id), reverse=True)


def _load(output_root: Path) -> tuple[list[tuple[Path, dict[str, Any]]], dict[str, dict[str, Any]]]:
    root = output_root.resolve()
    snapshots: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(root.glob("*/kpi_v8/snapshot.json")):
        payload = _read_snapshot(path)
        if payload is not None:
            snapshots.append((path, payload))
    with session_factory() as session:
        row = session.get(KpiV8Setting, _RESOLUTION_SETTING_KEY)
        values = dict(row.value) if row is not None else {}
    normalized = {str(key): dict(value) for key, value in values.items() if isinstance(value, Mapping)}
    return snapshots, normalized


def list_pending_items(
    *,
    output_root: Path | str | None = None,
    kind: KpiPendingKindV8 | str | None = None,
    status: KpiPendingStatusV8 | str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> KpiPendingPageV8:
    """从所有保留任务快照读取去重后的待处理项。"""
    root = Path(output_root) if output_root is not None else default_output_root()
    snapshots, resolutions = _load(root)
    items = _build_items(snapshots, resolutions)
    kind_value = KpiPendingKindV8(kind).value if kind else None
    status_value = KpiPendingStatusV8(status).value if status else None
    items = [item for item in items if (kind_value is None or item.kind.value == kind_value)]
    items = [item for item in items if (status_value is None or item.status.value == status_value)]
    total = len(items)
    start = (page - 1) * page_size
    return KpiPendingPageV8(items=items[start : start + page_size], page=page, page_size=page_size, total=total)


def resolve_pending_item(
    item_id: str,
    request: KpiPendingResolveV8,
    *,
    actor: str,
    request_id: str | None = None,
    output_root: Path | str | None = None,
) -> KpiPendingItemV8:
    """确认或忽略待处理项；指标冲突确认必须显式指定目标资源。"""
    root = Path(output_root) if output_root is not None else default_output_root()
    snapshots, resolutions = _load(root)
    target_item = next((item for item in _build_items(snapshots, resolutions) if item.item_id == item_id), None)
    if target_item is None:
        raise PendingNotFoundError(item_id)
    if item_id in resolutions:
        raise PendingConflictError(item_id)

    now = datetime.now(UTC)
    status = KpiPendingStatusV8.RESOLVED if request.action.value == "resolve" else KpiPendingStatusV8.IGNORED
    resolution: dict[str, Any] = {
        "status": status.value,
        "target_resource_id": request.target_resource_id,
        "resolved_at": _iso_timestamp(now.isoformat()),
        "actor": actor,
        "note": request.note,
        "task_id": target_item.task_id,
    }

    with session_factory() as session:
        if target_item.kind == KpiPendingKindV8.METRIC_CONFLICT:
            if request.action.value != "resolve":
                raise PendingResolveError("指标冲突必须确认目标资源")
            if not request.target_resource_id:
                raise PendingResolveError("指标冲突必须显式指定目标资源")
            resource = session.get(KpiV8Resource, request.target_resource_id)
            if resource is None or resource.resource_type != "ME":
                raise PendingResolveError(
                    "目标指标资源不存在",
                    {"target_resource_id": request.target_resource_id},
                )
            candidate_ids = target_item.payload.get("candidate_metric_resource_ids", "").split(",")
            if candidate_ids and request.target_resource_id not in candidate_ids:
                raise PendingResolveError(
                    "目标资源不在候选资源列表中",
                    {"target_resource_id": request.target_resource_id},
                )
            normalized_alias = normalize_text_key(target_item.payload.get("column_key", ""))
            if not normalized_alias:
                raise PendingResolveError("待处理项缺少指标列键")
            existing_alias = (
                session.query(KpiV8MetricAlias)
                .filter(
                    KpiV8MetricAlias.normalized_alias == normalized_alias,
                    KpiV8MetricAlias.metric_resource_id != resource.resource_id,
                )
                .first()
            )
            if existing_alias is not None:
                raise PendingConflictError(item_id)
            _, alias_state = upsert_metric_alias(
                session,
                metric_resource_id=resource.resource_id,
                alias_key=target_item.payload["column_key"],
                normalized_alias=normalized_alias,
                origin="manual",
                created_at=now,
                updated_at=now,
            )
            if alias_state == "created":
                resolution["alias_created"] = True

        set_setting(session, _RESOLUTION_SETTING_KEY, {**resolutions, item_id: resolution}, updated_at=now)
        record_audit(
            session,
            audit_id=f"pending:{item_id}",
            entity_type="kpi_v8_pending",
            entity_id=item_id,
            action=request.action.value,
            actor=actor,
            source=_AUDIT_SOURCE,
            before_snapshot={"status": target_item.status.value},
            after_snapshot=resolution,
            request_id=request_id,
            created_at=now,
        )
        session.commit()

    return target_item.model_copy(update={"status": status})
