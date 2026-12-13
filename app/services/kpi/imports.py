"""测量单元目录与指标名称对照导入服务。"""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import UTC, datetime
from typing import IO, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import (
    KpiImportEvent as KpiImportEventRow,
)
from app.models.db import (
    KpiMetricNameLookup,
    KpiUnitAudit,
    session_factory,
)
from app.models.db import (
    KpiUnit as KpiUnitRow,
)
from app.models.db import (
    KpiUnitAlias as KpiUnitAliasRow,
)
from app.models.kpi import (
    KpiError,
    KpiErrorCode,
    KpiImportEvent,
    KpiImportPreviewResult,
    KpiImportPreviewRow,
    KpiNameLookup,
    KpiPage,
)
from app.services.kpi.normalization import is_valid_unit_code, normalize_name
from app.services.kpi.units import _upsert_aliases, _validate_ne_types

_UNIT_FIELDS = ("unit_code", "name_en", "network_element_types")
_LOOKUP_FIELDS = ("metric_id", "name_en")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _read_csv(upload: IO[bytes], kind: Literal["unit_catalog", "name_lookup"]) -> tuple[list[dict[str, str]], str]:
    content = upload.read()
    digest = hashlib.sha256(content).hexdigest()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise KpiError(KpiErrorCode.IMPORT_INVALID, "导入文件必须使用 UTF-8 编码") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise KpiError(KpiErrorCode.IMPORT_INVALID, "导入文件缺少表头")
    fields = [item.strip() for item in reader.fieldnames]
    required = _UNIT_FIELDS if kind == "unit_catalog" else _LOOKUP_FIELDS
    missing = [item for item in required if item not in fields]
    if missing:
        raise KpiError(KpiErrorCode.IMPORT_INVALID, "导入文件缺少必填列", detail={"columns": missing})
    reader.fieldnames = fields
    return list(reader), digest


def _names_for_unit(row: KpiUnitRow) -> set[str]:
    return {row.name_en, row.name_zh or "", *(item.name_raw for item in row.aliases)} - {""}


def _unit_import_rows(
    records: list[dict[str, str]],
) -> tuple[list[KpiImportPreviewRow], dict[str, dict[str, object]]]:
    """解析单元目录；返回预览行与按 unit_code 的导入计划。"""
    plans: dict[str, dict[str, object]] = {}
    rows: list[KpiImportPreviewRow] = []
    for line_no, record in enumerate(records, start=1):
        unit_code = (record.get("unit_code") or "").strip()
        name_en = (record.get("name_en") or "").strip()
        name_zh = (record.get("name_zh") or "").strip() or None
        aliases = [item.strip() for item in (record.get("aliases") or "").split("|") if item.strip()]
        ne_types = [item.strip() for item in (record.get("network_element_types") or "").split("|") if item.strip()]
        reasons: list[str] = []
        if not unit_code:
            reasons.append("unit_code 不能为空")
        elif not is_valid_unit_code(unit_code):
            reasons.append("unit_code 格式非法")
        if not name_en:
            reasons.append("name_en 不能为空")
        if not ne_types:
            reasons.append("network_element_types 不能为空")
        try:
            ne_types = _validate_ne_types(ne_types)
        except KpiError as exc:
            reasons.append(str(exc))
        plan = plans.get(unit_code)
        if unit_code and plan is not None:
            reasons.append("unit_code 在导入文件中重复")
            plan["action"] = "conflict"
        elif unit_code:
            plan = {
                "line": line_no,
                "name_en": name_en,
                "name_zh": name_zh,
                "network_element_types": ne_types,
                "aliases": aliases,
                "action": "create",
            }
            plans[unit_code] = plan
        if reasons:
            action = "conflict" if plan is None or plan["action"] != "conflict" else "conflict"
            if plan is not None:
                plan["action"] = "conflict"
        else:
            action = "create" if plan is not None and plan["action"] == "create" else "skip"
        rows.append(
            KpiImportPreviewRow(
                line=line_no,
                unit_code=unit_code or None,
                action="conflict" if reasons else action,  # type: ignore[arg-type]
                reasons=reasons,
            )
        )
    return rows, plans


def _detect_unit_conflicts(session: Session, plans: dict[str, dict[str, object]]) -> list[KpiImportPreviewRow]:
    conflicts: list[KpiImportPreviewRow] = []
    units = session.scalars(select(KpiUnitRow)).all()
    alias_owners = {item.name_norm: item.unit_id for item in session.scalars(select(KpiUnitAliasRow)).all()}
    for row in units:
        alias_owners.setdefault(normalize_name(row.name_en), row.unit_id)
    for unit_code, plan in plans.items():
        existing = session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_code == unit_code)).first()
        name_norm = normalize_name(str(plan["name_en"]))
        owner = alias_owners.get(name_norm)
        if existing is not None:
            plan["existing"] = existing
            plan["action"] = "update"
        elif owner is not None:
            conflicts.append(
                KpiImportPreviewRow(
                    line=int(plan["line"]), unit_code=unit_code, action="conflict", reasons=["name_en 已归属其他单元"]
                )
            )
        alias_owner_map = dict(alias_owners)
        for alias in map(normalize_name, plan["aliases"]):  # type: ignore[arg-type]
            owner = alias_owner_map.get(alias)
            if owner is not None and owner != getattr(existing, "unit_id", None):
                conflicts.append(
                    KpiImportPreviewRow(
                        line=int(plan["line"]),
                        unit_code=unit_code,
                        action="conflict",
                        reasons=[f"别名 {alias} 已归属其他单元"],
                    )
                )
    return conflicts


def import_units(upload: IO[bytes], *, mode: str, actor: str = "local") -> KpiImportPreviewResult:
    """预览或提交单元目录；提交任一行冲突时整批回滚。"""
    records, file_sha256 = _read_csv(upload, "unit_catalog")
    rows, plans = _unit_import_rows(records)
    event_id = f"imp_{uuid.uuid4().hex}"
    now = _utc_now()
    with session_factory() as session:
        conflicts = _detect_unit_conflicts(session, plans)
        conflict_by_line = {item.line: item for item in conflicts}
        for item in rows:
            conflict = conflict_by_line.get(item.line)
            if conflict is not None:
                item.action = "conflict"
                item.reasons.extend(conflict.reasons)
        counts = {
            "rows": len(records),
            "create": sum(1 for item in rows if item.action == "create"),
            "update": sum(1 for item in rows if item.action == "update"),
            "conflict": sum(1 for item in rows if item.action == "conflict"),
        }
        if mode == "preview":
            event = _event_model(
                KpiImportEventRow(
                    event_id=event_id,
                    kind="unit_catalog",
                    mode="preview",
                    file_sha256=file_sha256,
                    status="conflict" if counts["conflict"] else "ok",
                    counts=counts,
                    errors=[item.model_dump(mode="json") for item in rows if item.reasons],
                    rows=[item.model_dump(mode="json") for item in rows],
                    actor=actor,
                    created_at=now,
                )
            )
            session.add(_event_row(event))
            session.commit()
            return event

        if counts["conflict"]:
            raise KpiError(
                KpiErrorCode.IMPORT_CONFLICT,
                "导入存在冲突，已整批拒绝",
                status_code=400,
                detail={"rows": [item.model_dump(mode="json") for item in rows if item.action == "conflict"]},
            )
        for unit_code, plan in plans.items():
            existing: KpiUnitRow | None = plan.get("existing")  # type: ignore[assignment]
            if existing is None:
                existing = KpiUnitRow(
                    unit_id=f"unit_{uuid.uuid4().hex}",
                    unit_code=unit_code,
                    name_en=str(plan["name_en"]),
                    name_zh=plan.get("name_zh") or None,  # type: ignore[arg-type]
                    network_element_types=plan["network_element_types"],  # type: ignore[arg-type]
                    enabled=True,
                    source="import",
                    revision=1,
                    created_by=actor,
                    updated_by=actor,
                    created_at=now,
                    updated_at=now,
                )
                session.add(existing)
                session.flush()
            else:
                changed = (
                    existing.name_en != plan["name_en"]
                    or existing.name_zh != plan.get("name_zh")
                    or existing.network_element_types != plan["network_element_types"]
                )
                if changed:
                    existing.revision += 1
                    existing.name_en = str(plan["name_en"])
                    existing.name_zh = plan.get("name_zh") or None  # type: ignore[arg-type]
                    existing.network_element_types = plan["network_element_types"]  # type: ignore[arg-type]
                    existing.updated_by = actor
                    existing.updated_at = now
                    session.add(
                        KpiUnitAudit(
                            audit_id=f"audit_{uuid.uuid4().hex}",
                            unit_id=existing.unit_id,
                            revision=existing.revision,
                            action="import_update",
                            actor=actor,
                            created_at=now,
                        )
                    )
            _upsert_aliases(session, existing, plan["aliases"], actor, commit=False)  # type: ignore[arg-type]
        event = KpiImportEvent(
            event_id=event_id,
            kind="unit_catalog",
            mode="commit",
            file_sha256=file_sha256,
            status="ok",
            counts=counts,
            rows=rows,
            errors=[],
            actor=actor,
            created_at=now,
        )
        session.add(_event_row(event))
        session.commit()
        return event


def _parse_lookup(records: list[dict[str, str]]) -> tuple[list[KpiImportPreviewRow], list[KpiNameLookup]]:
    rows: list[KpiImportPreviewRow] = []
    items: list[KpiNameLookup] = []
    for line_no, record in enumerate(records, start=1):
        metric_id = (record.get("metric_id") or "").strip()
        name_en = (record.get("name_en") or "").strip()
        name_zh = (record.get("name_zh") or "").strip() or None
        reasons: list[str] = []
        if not metric_id:
            reasons.append("metric_id 不能为空")
        if not name_en:
            reasons.append("name_en 不能为空")
        action = "conflict" if reasons else "create"
        rows.append(KpiImportPreviewRow(line=line_no, unit_code=metric_id or None, action=action, reasons=reasons))  # type: ignore[arg-type]
        if not reasons:
            items.append(
                KpiNameLookup(metric_id=metric_id, name_zh=name_zh, name_en=name_en, name_norm=normalize_name(name_en))
            )
    return rows, items


def import_name_lookup(upload: IO[bytes], *, mode: str, actor: str = "local") -> KpiImportPreviewResult:
    """全量替换指标名称对照；提交前校验整个文件。"""
    records, file_sha256 = _read_csv(upload, "name_lookup")
    rows, items = _parse_lookup(records)
    event_id = f"imp_{uuid.uuid4().hex}"
    now = _utc_now()
    counts = {
        "rows": len(records),
        "replace": len(items),
        "conflict": sum(1 for item in rows if item.action == "conflict"),
    }
    if mode == "commit" and counts["conflict"]:
        raise KpiError(KpiErrorCode.IMPORT_CONFLICT, "名称对照导入存在冲突，已整批拒绝", status_code=400)
    event = KpiImportEvent(
        event_id=event_id,
        kind="name_lookup",
        mode=mode,  # type: ignore[arg-type]
        file_sha256=file_sha256,
        status="conflict" if counts["conflict"] else "ok",
        counts=counts,
        rows=rows,
        errors=[item.model_dump(mode="json") for item in rows if item.reasons],
        actor=actor,
        created_at=now,
    )
    with session_factory() as session:
        if mode == "commit" and not counts["conflict"]:
            session.query(KpiMetricNameLookup).delete(synchronize_session=False)
            session.add_all(
                KpiMetricNameLookup(
                    metric_id=item.metric_id,
                    name_zh=item.name_zh,
                    name_en=item.name_en,
                    name_norm=item.name_norm,
                )
                for item in items
            )
        session.add(_event_row(event))
        session.commit()
    return event


def get_import_event(event_id: str) -> KpiImportEvent:
    with session_factory() as session:
        row = session.scalars(select(KpiImportEventRow).where(KpiImportEventRow.event_id == event_id)).first()
        if row is None:
            raise KpiError(
                KpiErrorCode.IMPORT_INVALID, "导入事件不存在", status_code=404, detail={"event_id": event_id}
            )
        return _event_model(row)


def list_import_events(*, kind: str | None = None, page: int = 1, page_size: int = 10) -> KpiPage[KpiImportEvent]:
    with session_factory() as session:
        rows = session.scalars(select(KpiImportEventRow)).all()
        if kind:
            rows = [row for row in rows if row.kind == kind]
        rows = sorted(rows, key=lambda item: item.created_at, reverse=True)
        total = len(rows)
        start = (page - 1) * page_size
        return KpiPage[KpiImportEvent](
            items=[_event_model(row) for row in rows[start : start + page_size]],
            page=page,
            page_size=page_size,
            total=total,
        )


def list_name_lookup(*, keyword: str | None = None, page: int = 1, page_size: int = 10) -> KpiPage[KpiNameLookup]:
    with session_factory() as session:
        rows = session.scalars(select(KpiMetricNameLookup)).all()
        if keyword:
            needle = keyword.casefold()
            rows = [
                row
                for row in rows
                if needle in row.name_en.casefold()
                or needle in (row.name_zh or "").casefold()
                or needle in row.metric_id.casefold()
            ]
        rows = sorted(rows, key=lambda item: (item.name_en.casefold(), item.metric_id))
        total = len(rows)
        start = (page - 1) * page_size
        return KpiPage[KpiNameLookup](
            items=[
                KpiNameLookup(
                    metric_id=row.metric_id,
                    name_zh=row.name_zh,
                    name_en=row.name_en,
                    name_norm=row.name_norm,
                )
                for row in rows[start : start + page_size]
            ],
            page=page,
            page_size=page_size,
            total=total,
        )


def _event_model(row: KpiImportEventRow) -> KpiImportEvent:
    return KpiImportEvent(
        event_id=row.event_id,
        kind=row.kind,  # type: ignore[arg-type]
        mode=row.mode,  # type: ignore[arg-type]
        file_sha256=row.file_sha256,
        status=row.status,  # type: ignore[arg-type]
        counts=row.counts,
        errors=row.errors,
        rows=row.rows,
        actor=row.actor,
        created_at=row.created_at,
    )


def _event_row(model: KpiImportEvent) -> KpiImportEventRow:
    return KpiImportEventRow(
        event_id=model.event_id,
        kind=model.kind,
        mode=model.mode,
        file_sha256=model.file_sha256,
        status=model.status,
        counts=model.counts,
        errors=model.errors,
        rows=[item.model_dump(mode="json") for item in model.rows],
        actor=model.actor,
        created_at=model.created_at,
    )


__all__ = [
    "get_import_event",
    "import_name_lookup",
    "import_units",
    "list_import_events",
    "list_name_lookup",
]
