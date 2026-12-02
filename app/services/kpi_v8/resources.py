"""KPI v8 资源目录导入。

本模块实现 CSV 解析、三前缀归一化、原子校验、预览与 commit 事件。资源只描述自身，
不建立测量单元与指标关系；指标语义键始终由规范化英文名派生。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.db import KpiV8ImportEvent, KpiV8Resource, runtime_sqlite_engine
from app.models.kpi_v8 import (
    KpiImportModeV8,
    KpiImportStatusV8,
    KpiResourceImportCountsV8,
    KpiResourceImportErrorV8,
    KpiResourceImportResultV8,
    KpiResourcePageV8,
    KpiResourceSourceV8,
    KpiResourceTypeV8,
    KpiResourceV8,
)
from app.services.kpi_v8 import repository

_HEADER_ALIASES = {
    "resource_id": {"resource_id", "资源id"},
    "name_zh": {"name_zh", "中文描述"},
    "name_en": {"name_en", "英文描述"},
    "uom_code": {"uom_code", "计量单位"},
}
_REQUIRED_FIELDS = ("resource_id", "name_zh", "name_en")
_NON_ALNUM = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
_RESOURCE_ID = re.compile(r"^(MU|ME|UNIT)_(.+)$")


@dataclass(frozen=True)
class _ResourceDraft:
    resource_id: str
    resource_type: KpiResourceTypeV8
    resource_code: str
    name_zh: str
    name_en: str
    semantic_key: str
    uom_code: str | None
    fragment: str | None
    row_number: int


def _utc_now() -> datetime:
    return datetime.now(UTC)


def runtime_engine() -> Engine:
    """按当前运行配置创建资源目录使用的 SQLite 引擎。"""
    return runtime_sqlite_engine()


def normalize_text_key(value: str) -> str:
    """按 v8 通用规则规范化文本：NFKC、非字母数字转下划线、小写。"""
    normalized = unicodedata.normalize("NFKC", value.strip()).lower()
    key = _NON_ALNUM.sub("_", normalized).strip("_")
    return re.sub(r"_+", "_", key)


def normalize_resource_id(value: str) -> tuple[str, str, str]:
    """归一化资源 ID，返回 (resource_id, type, code)。"""
    raw = unicodedata.normalize("NFKC", value.strip()).upper()
    raw = re.sub(r"^(MU|ME|UNIT)_+", r"\1_", raw)
    match = _RESOURCE_ID.fullmatch(raw)
    if match is None:
        raise ValueError("unknown_resource_prefix")
    resource_type, suffix = match.groups()
    if resource_type == "ME" and not suffix.isdigit():
        raise ValueError("invalid_me_code")
    return f"{resource_type}_{suffix}", resource_type, suffix.lower()


def _decode_csv(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("invalid_csv_encoding")


def _header_map(fieldnames: list[str]) -> dict[str, str]:
    headers = {name.strip().lstrip("\ufeff").lower(): name for name in fieldnames if name is not None}
    mapped: dict[str, str] = {}
    for canonical, aliases in _HEADER_ALIASES.items():
        match = next((headers[alias] for alias in aliases if alias in headers), None)
        if match is not None:
            mapped[canonical] = match
    return mapped


def _parse_csv(payload: bytes) -> tuple[list[_ResourceDraft], list[KpiResourceImportErrorV8]]:
    try:
        text = _decode_csv(payload)
    except ValueError as exc:
        return [], [_error(0, column=None, resource_id=None, code=exc.args[0], message="CSV 编码非法")]
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        return [], [_error(0, None, None, "invalid_csv_header", "CSV 缺少表头")]
    header_map = _header_map(reader.fieldnames)
    missing = [field for field in _REQUIRED_FIELDS if field not in header_map]
    unknown = [name for name in reader.fieldnames if name not in set(header_map.values())]
    errors: list[KpiResourceImportErrorV8] = []
    if unknown:
        errors.append(_error(0, ",".join(unknown), None, "unexpected_column", f"CSV 包含未知列: {','.join(unknown)}"))
    if missing:
        errors.append(
            _error(0, ",".join(missing), None, "missing_required_field", f"CSV 缺少必填列: {','.join(missing)}")
        )
    if errors:
        return [], errors
    assert set(header_map) == set(_REQUIRED_FIELDS) or "uom_code" in header_map
    drafts: list[_ResourceDraft] = []
    for row_number, row in enumerate(reader, start=2):
        if None in row or any(row.get(name) is None for name in header_map.values()):
            errors.append(_error(row_number, None, None, "invalid_csv_row", "CSV 行列数不匹配"))
            continue
        raw_id = (row.get(header_map["resource_id"]) or "").strip()
        name_zh = (row.get(header_map["name_zh"]) or "").strip()
        name_en = (row.get(header_map["name_en"]) or "").strip()
        uom = (row.get(header_map.get("uom_code", "")) or "").strip() or None if header_map.get("uom_code") else None
        values = {"resource_id": raw_id, "name_zh": name_zh, "name_en": name_en}
        if not raw_id or not name_zh or not name_en:
            field = next((field for field in _REQUIRED_FIELDS if not values[field]), None)
            errors.append(
                _error(
                    row_number,
                    field,
                    raw_id or None,
                    "missing_required_field",
                    "resource_id、name_zh 和 name_en 均不能为空",
                )
            )
            continue
        try:
            resource_id, resource_type_value, code = normalize_resource_id(raw_id)
        except ValueError as exc:
            errors.append(_error(row_number, "resource_id", raw_id, exc.args[0], "资源 ID 前缀未知或 ME 编码非数字"))
            continue
        resource_type = KpiResourceTypeV8(resource_type_value)
        drafts.append(
            _ResourceDraft(
                resource_id=resource_id,
                resource_type=resource_type,
                resource_code=code,
                name_zh=name_zh,
                name_en=name_en,
                semantic_key=normalize_text_key(name_en),
                uom_code=uom,
                fragment=normalize_text_key(name_en) if resource_type == KpiResourceTypeV8.MU else None,
                row_number=row_number,
            )
        )
    return drafts, errors


def _error(
    row_number: int,
    column: str | None = None,
    resource_id: str | None = None,
    code: str = "",
    message: str = "",
) -> KpiResourceImportErrorV8:
    return KpiResourceImportErrorV8(
        row_number=row_number, column=column, resource_id=resource_id, code=code, message=message
    )


def _resource_dto(row: KpiV8Resource) -> KpiResourceV8:
    return KpiResourceV8(
        resource_id=row.resource_id,
        type=KpiResourceTypeV8(row.resource_type),
        code=row.resource_code,
        name_zh=row.name_zh,
        name_en=row.name_en,
        semantic_key=row.semantic_key,
        uom_code=row.uom_code,
        source=KpiResourceSourceV8(row.source),
        created_at=_iso(row.created_at),
        updated_at=_iso(row.updated_at),
    )


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _database_maps(session: Session) -> tuple[dict[str, KpiV8Resource], dict[tuple[str, str], KpiV8Resource]]:
    rows = list(session.scalars(select(KpiV8Resource)).all())
    by_code = {row.resource_code: row for row in rows}
    by_semantic: dict[tuple[str, str], KpiV8Resource] = {}
    for row in rows:
        key = (row.resource_type, row.semantic_key)
        if key not in by_semantic:
            by_semantic[key] = row
    return by_code, by_semantic


def _validate_drafts(
    drafts: list[_ResourceDraft],
    by_code: dict[str, KpiV8Resource],
    by_semantic: dict[tuple[str, str], KpiV8Resource],
) -> tuple[dict[str, _ResourceDraft], list[KpiResourceImportErrorV8]]:
    by_id: dict[str, _ResourceDraft] = {}
    seen_codes: dict[str, str] = {}
    seen_semantic: dict[tuple[str, str], str] = {}
    errors: list[KpiResourceImportErrorV8] = []
    for draft in drafts:
        existing = by_id.get(draft.resource_id)
        if existing is not None:
            identity = (draft.name_zh, draft.name_en, draft.uom_code)
            existing_identity = (existing.name_zh, existing.name_en, existing.uom_code)
            if identity != existing_identity:
                errors.append(
                    _error(
                        draft.row_number,
                        column="resource_id",
                        resource_id=draft.resource_id,
                        code="duplicate_resource_conflict",
                        message="同一资源 ID 在本次文件中包含不同定义",
                    )
                )
            continue
        code_owner = seen_codes.get(draft.resource_code)
        if code_owner is not None and code_owner != draft.resource_id:
            errors.append(
                _error(
                    draft.row_number,
                    column="resource_id",
                    resource_id=draft.resource_id,
                    code="resource_code_conflict",
                    message="资源编码已被本次文件中的其他资源使用",
                )
            )
            continue
        semantic_owner = seen_semantic.get((draft.resource_type.value, draft.semantic_key))
        if semantic_owner is not None and semantic_owner != draft.resource_id:
            errors.append(
                _error(
                    draft.row_number,
                    column="name_en",
                    resource_id=draft.resource_id,
                    code="semantic_key_conflict",
                    message="同类型语义键已被本次文件中的其他资源使用",
                )
            )
            continue
        db_by_code = by_code.get(draft.resource_code)
        if db_by_code is not None and db_by_code.resource_id != draft.resource_id:
            errors.append(
                _error(
                    draft.row_number,
                    column="resource_id",
                    resource_id=draft.resource_id,
                    code="resource_code_conflict",
                    message="资源编码已被既有资源使用",
                )
            )
            continue
        db_by_semantic = by_semantic.get((draft.resource_type.value, draft.semantic_key))
        if db_by_semantic is not None and db_by_semantic.resource_id != draft.resource_id:
            errors.append(
                _error(
                    draft.row_number,
                    column="name_en",
                    resource_id=draft.resource_id,
                    code="semantic_key_conflict",
                    message="同类型语义键已被既有资源使用",
                )
            )
            continue
        by_id[draft.resource_id] = draft
        seen_codes[draft.resource_code] = draft.resource_id
        seen_semantic[(draft.resource_type.value, draft.semantic_key)] = draft.resource_id
    return by_id, errors


def _plan_actions(
    session: Session,
    drafts: dict[str, _ResourceDraft],
) -> tuple[dict[str, str], list[KpiResourceImportErrorV8]]:
    actions: dict[str, str] = {}
    errors: list[KpiResourceImportErrorV8] = []
    for resource_id, draft in drafts.items():
        existing = session.get(KpiV8Resource, resource_id)
        if existing is None:
            actions[resource_id] = "created"
            continue
        changed = (
            existing.name_zh != draft.name_zh
            or existing.name_en != draft.name_en
            or existing.semantic_key != draft.semantic_key
            or existing.uom_code != draft.uom_code
        )
        actions[resource_id] = (
            "updated" if changed and existing.source == KpiResourceSourceV8.IMPORT.value else "skipped"
        )
        if changed and existing.source != KpiResourceSourceV8.IMPORT.value:
            errors.append(
                _error(
                    draft.row_number,
                    column="name_zh",
                    resource_id=resource_id,
                    code="managed_resource_conflict",
                    message="预置或人工资源不允许被资源目录导入覆盖",
                )
            )
    return actions, errors


def _counts(
    total: int,
    drafts: dict[str, _ResourceDraft],
    actions: dict[str, str],
    errors: list[KpiResourceImportErrorV8],
) -> KpiResourceImportCountsV8:
    if errors:
        return KpiResourceImportCountsV8(
            total=total,
            created=0,
            updated=0,
            skipped=0,
            errors=len(errors),
        )
    skipped = total - sum(1 for action in actions.values() if action != "skipped")
    return KpiResourceImportCountsV8(
        total=total,
        created=sum(action == "created" for action in actions.values()),
        updated=sum(action == "updated" for action in actions.values()),
        skipped=skipped,
        errors=0,
    )


def _result(
    *,
    event_id: str,
    file_sha256: str,
    mode: KpiImportModeV8,
    status: KpiImportStatusV8,
    counts: KpiResourceImportCountsV8,
    errors: list[KpiResourceImportErrorV8],
    resources: list[KpiResourceV8],
) -> KpiResourceImportResultV8:
    return KpiResourceImportResultV8(
        event_id=event_id,
        file_sha256=file_sha256,
        mode=mode,
        status=status,
        counts=counts,
        errors=errors,
        resources=resources,
    )


def _apply_resource(session: Session, draft: _ResourceDraft, action: str, event_id: str) -> KpiV8Resource:
    existing = session.get(KpiV8Resource, draft.resource_id)
    now = _utc_now()
    if existing is None:
        resource, _ = repository.upsert_resource(
            session,
            resource_id=draft.resource_id,
            resource_type=draft.resource_type.value,
            resource_code=draft.resource_code,
            name_zh=draft.name_zh,
            name_en=draft.name_en,
            semantic_key=draft.semantic_key,
            source=KpiResourceSourceV8.IMPORT.value,
            created_at=now,
            updated_at=now,
            uom_code=draft.uom_code,
            source_import_event_id=event_id,
        )
    else:
        resource = existing
        if action == "updated":
            resource.name_zh = draft.name_zh
            resource.name_en = draft.name_en
            resource.semantic_key = draft.semantic_key
            resource.uom_code = draft.uom_code
            resource.source_import_event_id = event_id
            resource.revision += 1
            resource.updated_at = now
    if draft.fragment is not None:
        repository.upsert_unit_fragment(
            session,
            unit_resource_id=resource.resource_id,
            fragment=draft.fragment,
            origin="derived",
            created_at=now,
            updated_at=now,
        )
    return resource


def _last_committed_result(session: Session, file_sha256: str) -> KpiResourceImportResultV8 | None:
    event = session.scalars(
        select(KpiV8ImportEvent)
        .where(
            KpiV8ImportEvent.file_sha256 == file_sha256,
            KpiV8ImportEvent.mode == KpiImportModeV8.COMMIT.value,
            KpiV8ImportEvent.status == KpiImportStatusV8.COMMITTED.value,
        )
        .order_by(KpiV8ImportEvent.created_at.desc(), KpiV8ImportEvent.event_id.desc())
        .limit(1)
    ).first()
    if event is not None and isinstance(event.result, dict):
        try:
            return KpiResourceImportResultV8.model_validate(event.result)
        except ValueError:
            return None
    return None


def list_resources(
    engine: Engine,
    *,
    page: int = 1,
    page_size: int = 50,
    resource_type: KpiResourceTypeV8 | None = None,
    keyword: str | None = None,
) -> KpiResourcePageV8:
    """返回资源目录分页；当前数据量有限，先读全表后稳定过滤。"""
    with Session(bind=engine) as session:
        rows = repository.list_resources(session)
    if resource_type is not None:
        rows = [row for row in rows if row.resource_type == resource_type.value]
    if keyword:
        normalized = keyword.casefold()
        rows = [
            row
            for row in rows
            if normalized in row.resource_id.casefold()
            or normalized in row.name_zh.casefold()
            or normalized in row.name_en.casefold()
            or normalized in row.semantic_key.casefold()
        ]
    start = (page - 1) * page_size
    selected = rows[start : start + page_size]
    return KpiResourcePageV8(
        items=[_resource_dto(row) for row in selected],
        page=page,
        page_size=page_size,
        total=len(rows),
    )


def get_import_result(engine: Engine, event_id: str) -> KpiResourceImportResultV8 | None:
    """读取导入事件结果快照；不存在或旧库缺少快照时返回 None。"""
    with Session(bind=engine) as session:
        event = session.get(KpiV8ImportEvent, event_id)
        if event is None or not isinstance(event.result, dict):
            return None
    try:
        return KpiResourceImportResultV8.model_validate(event.result)
    except ValueError:
        return None


def import_resources(
    engine: Engine,
    payload: bytes,
    *,
    mode: str,
    actor: str,
    request_id: str | None = None,
) -> KpiResourceImportResultV8:
    """解析、校验并导入资源目录 CSV；预览不产生持久化副作用。"""
    import_mode = KpiImportModeV8(mode)
    file_sha256 = hashlib.sha256(payload).hexdigest()
    drafts, parse_errors = _parse_csv(payload)
    with Session(bind=engine) as session:
        if import_mode == KpiImportModeV8.COMMIT:
            cached = _last_committed_result(session, file_sha256)
            if cached is not None:
                return cached.model_copy(
                    update={"counts": cached.counts.model_copy(update={"skipped": cached.counts.created})}
                )
        by_code, by_semantic = _database_maps(session)
        drafts_by_id, validation_errors = _validate_drafts(drafts, by_code, by_semantic)
        actions, action_errors = _plan_actions(session, drafts_by_id)
        all_errors = parse_errors + validation_errors + action_errors
        counts = _counts(len(drafts), drafts_by_id, actions, all_errors)
        if all_errors:
            return _result(
                event_id=str(uuid.uuid4()),
                file_sha256=file_sha256,
                mode=import_mode,
                status=KpiImportStatusV8.FAILED,
                counts=counts,
                errors=all_errors,
                resources=[],
            )
        projected = [
            _resource_dto_from_draft(draft, actions[draft.resource_id], session) for draft in drafts_by_id.values()
        ]
        result = _result(
            event_id=str(uuid.uuid4()),
            file_sha256=file_sha256,
            mode=import_mode,
            status=KpiImportStatusV8.PREVIEW,
            counts=counts,
            errors=[],
            resources=projected,
        )
        if import_mode == KpiImportModeV8.PREVIEW:
            return result
        event = repository.record_import_event(
            session,
            event_id=result.event_id,
            mode=import_mode.value,
            status=KpiImportStatusV8.COMMITTED.value,
            file_sha256=file_sha256,
            counts=counts.model_dump(mode="json"),
            actor=actor,
            request_id=request_id,
            created_at=_utc_now(),
            completed_at=_utc_now(),
        )
        session.flush()
        for draft in drafts_by_id.values():
            action = actions[draft.resource_id]
            if action == "skipped":
                continue
            row = _apply_resource(session, draft, action, event.event_id)
            repository.record_audit(
                session,
                audit_id=f"{event.event_id}:{row.resource_id}",
                entity_type="resource",
                entity_id=row.resource_id,
                action=action,
                actor=actor,
                source="import",
                created_at=_utc_now(),
                request_id=request_id,
            )
        event.result = result.model_copy(update={"status": KpiImportStatusV8.COMMITTED}).model_dump(mode="json")
        session.commit()
        return result.model_copy(update={"status": KpiImportStatusV8.COMMITTED})


def _resource_dto_from_draft(draft: _ResourceDraft, action: str, session: Session) -> KpiResourceV8:
    existing = session.get(KpiV8Resource, draft.resource_id)
    now = _utc_now()
    if existing is None or action == "updated":
        return KpiResourceV8(
            resource_id=draft.resource_id,
            type=draft.resource_type,
            code=draft.resource_code,
            name_zh=draft.name_zh,
            name_en=draft.name_en,
            semantic_key=draft.semantic_key,
            uom_code=draft.uom_code,
            source=KpiResourceSourceV8.IMPORT,
            created_at=_iso(existing.created_at if existing is not None else now),
            updated_at=_iso(now),
        )
    return _resource_dto(existing)
