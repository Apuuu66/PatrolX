"""KPI v8 测量单元列忽略治理。

绑定关系只存在于任务快照；本模块只维护长期人工忽略标记，并在发布和评估
时冻结到对应任务。忽略列不会从发现记录中删除。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.api.errors import AppError
from app.core.config import settings
from app.models.db import KpiV8ColumnIgnore, KpiV8Resource, session_factory
from app.models.kpi_v8 import KpiDataStatusV8, KpiMatchStateV8, KpiMeasurementUnitV8, KpiObservedColumnV8
from app.services.kpi_v8.repository import record_audit
from app.services.kpi_v8.resources import normalize_text_key

_AUDIT_SOURCE = "kpi_v8_column_ignore"


class UnitNotFoundError(AppError):
    """测量单元不存在。"""

    def __init__(self, unit_id: str) -> None:
        super().__init__("kpi_unit_not_found", "测量单元不存在", 404, {"unit_id": unit_id})


class ColumnConflictError(AppError):
    """忽略目标不在当前观测列中。"""

    def __init__(self, unit_id: str, source_column_key: str) -> None:
        super().__init__(
            "kpi_column_conflict",
            "指标列配置冲突",
            409,
            {"unit_id": unit_id, "source_column_key": source_column_key},
        )


def default_output_root() -> Path:
    """返回 API 使用的任务输出根目录。"""
    return settings.resolved(settings.output)


def _utc_now() -> datetime:
    return datetime.now(UTC).astimezone(UTC)


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _aware(value: datetime) -> datetime:
    """SQLite DateTime 可能返回 naive；统一视为 UTC。"""
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _published_at(snapshot: Mapping[str, Any]) -> datetime:
    value = snapshot.get("published_at")
    if not isinstance(value, str):
        return datetime.min.replace(tzinfo=UTC)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


def _read_snapshot(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _latest_snapshot(output_root: Path | str | None = None) -> dict[str, Any] | None:
    """读取保留任务中发布时间最新的 KPI v8 快照。"""
    root = Path(output_root) if output_root is not None else default_output_root()
    candidates: list[tuple[datetime, Path, dict[str, Any]]] = []
    for path in root.glob("*/kpi_v8/snapshot.json"):
        snapshot = _read_snapshot(path)
        if snapshot is None:
            continue
        candidates.append((_published_at(snapshot), path, snapshot))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], item[1].as_posix()))[2]


def _unit_snapshot(snapshot: Mapping[str, Any] | None, unit_id: str) -> Mapping[str, Any] | None:
    if snapshot is None:
        return None
    return next(
        (unit for unit in snapshot.get("units", ()) if isinstance(unit, Mapping) and unit.get("unit_id") == unit_id),
        None,
    )


def _observed_columns(
    unit_snapshot: Mapping[str, Any] | None,
    ignored_keys: set[str],
) -> list[KpiObservedColumnV8]:
    columns: list[KpiObservedColumnV8] = []
    if unit_snapshot is None:
        return columns
    for item in unit_snapshot.get("columns", ()) if isinstance(unit_snapshot.get("columns", ()), (list, tuple)) else ():
        if not isinstance(item, Mapping):
            continue
        source_key = item.get("source_column_key")
        raw_header = item.get("raw_header")
        match_state = item.get("match_state")
        data_status = item.get("data_status")
        if not isinstance(source_key, str) or not source_key.strip():
            continue
        if not isinstance(raw_header, str) or not raw_header.strip():
            raw_header = source_key
        if match_state not in KpiMatchStateV8._value2member_map_:
            continue
        if data_status not in KpiDataStatusV8._value2member_map_:
            continue
        semantic_key = item.get("semantic_key")
        columns.append(
            KpiObservedColumnV8(
                source_column_key=source_key,
                raw_header=raw_header,
                semantic_key=normalize_text_key(
                    semantic_key if isinstance(semantic_key, str) and semantic_key else raw_header
                ),
                display_unit=item.get("display_unit") if isinstance(item.get("display_unit"), str) else None,
                matched_metric_resource_id=(
                    item.get("matched_metric_resource_id")
                    if isinstance(item.get("matched_metric_resource_id"), str)
                    else None
                ),
                match_state=KpiMatchStateV8(match_state),
                ignored=normalize_text_key(source_key) in ignored_keys,
                source_files=[
                    str(file) for file in (item.get("source_files", ()) or ()) if isinstance(file, str) and file.strip()
                ],
                data_status=KpiDataStatusV8(data_status),
            )
        )
    return columns


def _last_matched_file_count(unit_snapshot: Mapping[str, Any] | None) -> int:
    files: set[str] = set()
    if unit_snapshot is None:
        return 0
    columns = unit_snapshot.get("columns", ())
    if isinstance(columns, (list, tuple)):
        for column in columns:
            if not isinstance(column, Mapping):
                continue
            source_files = column.get("source_files", ())
            if isinstance(source_files, (list, tuple)):
                files.update(item for item in source_files if isinstance(item, str) and item.strip())
    return len(files)


def _unit_payload(
    resource: KpiV8Resource,
    snapshot: Mapping[str, Any] | None,
    ignored_keys: set[str],
) -> KpiMeasurementUnitV8:
    unit_snapshot = _unit_snapshot(snapshot, resource.resource_id)
    manual_fragments = [
        fragment
        for fragment in resource.fragments
        if fragment.origin == "manual" and fragment.enabled and fragment.fragment.strip()
    ]
    fragment = manual_fragments[0].fragment if manual_fragments else resource.resource_code
    return KpiMeasurementUnitV8(
        unit_id=resource.resource_id,
        code=resource.resource_code,
        name_zh=resource.name_zh,
        name_en=resource.name_en,
        fragment=fragment,
        fragment_override=bool(manual_fragments and manual_fragments[0].fragment_override),
        enabled=resource.enabled,
        observed_columns=_observed_columns(unit_snapshot, ignored_keys),
        last_matched_file_count=_last_matched_file_count(unit_snapshot),
        created_at=_iso_timestamp(_aware(resource.created_at)),
        updated_at=_iso_timestamp(_aware(resource.updated_at)),
    )


def _ignore_rows(output_root: Path | str | None = None) -> list[KpiV8ColumnIgnore]:
    with session_factory() as session:
        return list(session.scalars(select(KpiV8ColumnIgnore).order_by(KpiV8ColumnIgnore.ignore_id)).all())


def ignored_columns(output_root: Path | str | None = None) -> dict[str, set[str]]:
    """读取长期忽略标记；调用方只应冻结任务实际出现的列。"""
    result: dict[str, set[str]] = {}
    for row in _ignore_rows(output_root):
        result.setdefault(row.unit_resource_id, set()).add(normalize_text_key(row.source_column_key))
    return result


def set_column_ignored(
    unit_id: str,
    source_column_key: str,
    *,
    ignored: bool,
    actor: str,
    request_id: str | None = None,
    output_root: Path | str | None = None,
) -> KpiMeasurementUnitV8:
    """设置或恢复一列长期忽略标记；发现记录保持不变。"""
    now = _utc_now()
    with session_factory() as session:
        resource = session.get(KpiV8Resource, unit_id)
        if resource is None:
            raise UnitNotFoundError(unit_id)
        snapshot = _latest_snapshot(output_root)
        unit_snapshot = _unit_snapshot(snapshot, unit_id)
        observed = _observed_columns(unit_snapshot, set())
        target = next(
            (
                column
                for column in observed
                if normalize_text_key(column.source_column_key) == normalize_text_key(source_column_key)
            ),
            None,
        )
        if target is None:
            raise ColumnConflictError(unit_id, source_column_key)
        key = target.source_column_key
        row = session.scalars(
            select(KpiV8ColumnIgnore).where(
                KpiV8ColumnIgnore.unit_resource_id == unit_id,
                KpiV8ColumnIgnore.source_column_key == key,
            )
        ).first()
        existed = row is not None
        before = {"ignored": existed}
        if ignored and row is None:
            row = KpiV8ColumnIgnore(
                unit_resource_id=unit_id,
                source_column_key=key,
                created_by=actor,
                updated_by=actor,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        elif not ignored and row is not None:
            session.delete(row)
        if ignored and row is not None:
            row.updated_by = actor
            row.updated_at = now
        action = "ignore" if ignored and not existed else "restore" if not ignored and existed else "update"
        canonical = json.dumps(
            {
                "unit": unit_id,
                "column": key,
                "action": action,
                "at": now.isoformat(),
                "nonce": uuid.uuid4().hex,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        record_audit(
            session,
            audit_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
            entity_type="kpi_v8_column_ignore",
            entity_id=f"{unit_id}:{key}",
            action=action,
            actor=actor,
            source=_AUDIT_SOURCE,
            created_at=now,
            before_snapshot=before,
            after_snapshot={"ignored": ignored},
            request_id=request_id,
        )
        session.commit()
        rows = session.scalars(select(KpiV8ColumnIgnore).where(KpiV8ColumnIgnore.unit_resource_id == unit_id)).all()
        ignored_keys = {normalize_text_key(item.source_column_key) for item in rows}
        return _unit_payload(resource, snapshot, ignored_keys)
