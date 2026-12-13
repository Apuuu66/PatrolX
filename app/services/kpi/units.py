"""测量单元与候选资产服务；API 层不直接访问 ORM。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TypeVar
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import KpiUnit as KpiUnitRow
from app.models.db import KpiUnitAlias as KpiUnitAliasRow
from app.models.db import KpiUnitAudit, KpiUnitCandidate, session_factory
from app.models.kpi import (
    CandidateStatus,
    KpiCandidate,
    KpiCandidateConfirmCreate,
    KpiCandidateConfirmMerge,
    KpiError,
    KpiErrorCode,
    KpiPage,
    KpiUnit,
    KpiUnitPatchRequest,
)
from app.models.kpi import (
    KpiUnitAlias as KpiUnitAliasModel,
)
from app.services.kpi.candidates import _validate_ne_type
from app.services.kpi.normalization import normalize_name, suggest_unit_code

T = TypeVar("T")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _candidate_model(row: KpiUnitCandidate) -> KpiCandidate:
    return KpiCandidate.model_validate(
        {
            "name_norm": row.name_norm,
            "display_name": row.display_name,
            "status": CandidateStatus(row.status),
            "unit_id": row.unit_id,
            "network_element_types": row.network_element_types,
            "first_seen_at": row.first_seen_at,
            "last_seen_at": row.last_seen_at,
            "occurrence_count": row.occurrence_count,
            "example_path": row.example_path,
            "last_task_id": row.last_task_id,
            "decided_by": row.decided_by,
            "decided_at": row.decided_at,
        }
    )


def _alias_model(row: KpiUnitAliasRow) -> KpiUnitAliasModel:
    return KpiUnitAliasModel.model_validate(
        {
            "alias_id": row.alias_id,
            "unit_id": row.unit_id,
            "name_raw": row.name_raw,
            "name_norm": row.name_norm,
            "created_at": row.created_at,
        }
    )


def _unit_model(row: KpiUnitRow, *, aliases: list[KpiUnitAliasRow] | None = None) -> KpiUnit:
    return KpiUnit.model_validate(
        {
            "unit_id": row.unit_id,
            "unit_code": row.unit_code,
            "name_zh": row.name_zh,
            "name_en": row.name_en,
            "network_element_types": row.network_element_types,
            "enabled": row.enabled,
            "source": row.source,
            "revision": row.revision,
            "created_by": row.created_by,
            "updated_by": row.updated_by,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "aliases": [_alias_model(item) for item in (aliases or [])],
            "metric_count": len(row.metrics),
            "judged_metric_count": sum(item.threshold is not None and not item.ignored for item in row.metrics),
        }
    )


def _owner_by_name(session: Session) -> dict[str, str]:
    owners: dict[str, str] = {}
    for unit in session.scalars(select(KpiUnitRow)).all():
        owners[normalize_name(unit.name_en)] = unit.unit_id
    for alias in session.scalars(select(KpiUnitAliasRow)).all():
        owners[alias.name_norm] = alias.unit_id
    return owners


def _candidate(session: Session, name_norm: str) -> KpiUnitCandidate:
    row = session.scalars(select(KpiUnitCandidate).where(KpiUnitCandidate.name_norm == name_norm)).first()
    if row is None:
        raise KpiError(KpiErrorCode.CANDIDATE_NOT_FOUND, "候选测量单元不存在", status_code=404)
    return row


def list_candidates(
    *,
    status: str = "pending",
    network_element_type: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 10,
) -> KpiPage[KpiCandidate]:
    query = select(KpiUnitCandidate).where(KpiUnitCandidate.status == status)
    if network_element_type:
        query = query.where(KpiUnitCandidate.network_element_types.contains([network_element_type]))
    if keyword:
        needle = normalize_name(keyword)
        query = query.where(
            (KpiUnitCandidate.display_name.ilike(f"%{keyword}%")) | (KpiUnitCandidate.name_norm.ilike(f"%{needle}%"))
        )
    with session_factory() as session:
        total = len(session.scalars(query).all())
        rows = session.scalars(
            query.order_by(KpiUnitCandidate.last_seen_at.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        return KpiPage[KpiCandidate](
            items=[_candidate_model(row) for row in rows],
            page=page,
            page_size=page_size,
            total=total,
        )


def suggested_code(name_norm: str) -> str:
    with session_factory() as session:
        existing = {row.unit_code for row in session.scalars(select(KpiUnitRow)).all()}
        display = session.scalars(
            select(KpiUnitCandidate.display_name).where(KpiUnitCandidate.name_norm == name_norm)
        ).first()
    if not display:
        raise KpiError(KpiErrorCode.CANDIDATE_NOT_FOUND, "候选测量单元不存在", status_code=404)
    return suggest_unit_code(display, existing=existing)


def confirm_create(
    name_norm: str,
    request: KpiCandidateConfirmCreate,
    *,
    session: Session | None = None,
) -> tuple[KpiUnit, KpiCandidate]:
    ne_types = [_validate_ne_type(item) for item in request.network_element_types]
    owns_session = session is None
    active_session = session or session_factory()
    try:
        candidate = _candidate(active_session, name_norm)
        if candidate.status != "pending":
            raise KpiError(KpiErrorCode.CANDIDATE_STATE_INVALID, "候选状态不允许确认", status_code=409)
        if active_session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_code == request.unit_code)).first():
            raise KpiError(KpiErrorCode.UNIT_CODE_CONFLICT, "单元编码已存在", status_code=409)
        owners = _owner_by_name(active_session)
        owner = owners.get(normalize_name(request.name_en))
        if owner is not None:
            raise KpiError(
                KpiErrorCode.NAME_CONFLICT,
                "单元名称已存在",
                status_code=409,
                detail={"norm_name": normalize_name(request.name_en)},
            )
        now = _utc_now()
        unit = KpiUnitRow(
            unit_id=f"unit_{uuid4().hex}",
            unit_code=request.unit_code,
            name_zh=request.name_zh,
            name_en=request.name_en,
            network_element_types=ne_types,
            enabled=True,
            source="confirm",
            revision=1,
            created_by=request.actor,
            updated_by=request.actor,
            created_at=now,
            updated_at=now,
        )
        active_session.add(unit)
        active_session.add(
            KpiUnitAudit(
                audit_id=f"audit_{uuid4().hex}",
                unit_id=unit.unit_id,
                revision=1,
                action="confirm_create",
                before=None,
                after={"unit_code": unit.unit_code, "name_en": unit.name_en},
                actor=request.actor,
                created_at=now,
            )
        )
        candidate.status = "confirmed"
        candidate.unit_id = unit.unit_id
        candidate.decided_by = request.actor
        candidate.decided_at = now
        active_session.commit()
        active_session.refresh(unit)
        return _unit_model(unit), _candidate_model(candidate)
    except Exception:
        active_session.rollback()
        raise
    finally:
        if owns_session:
            active_session.close()


def confirm_merge(
    name_norm: str,
    request: KpiCandidateConfirmMerge,
    *,
    session: Session | None = None,
) -> tuple[KpiUnit, KpiCandidate]:
    owns_session = session is None
    active_session = session or session_factory()
    try:
        candidate = _candidate(active_session, name_norm)
        if candidate.status != "pending":
            raise KpiError(KpiErrorCode.CANDIDATE_STATE_INVALID, "候选状态不允许确认", status_code=409)
        unit = active_session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_id == request.unit_id)).first()
        if unit is None:
            raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "目标测量单元不存在", status_code=404)
        owner = _owner_by_name(active_session).get(name_norm)
        if owner is not None and owner != unit.unit_id:
            raise KpiError(
                KpiErrorCode.NAME_CONFLICT, "名称已归属其他单元", status_code=409, detail={"norm_name": name_norm}
            )
        if owner is None:
            active_session.add(
                KpiUnitAliasRow(
                    alias_id=f"alias_{uuid4().hex}",
                    unit_id=unit.unit_id,
                    name_raw=candidate.display_name,
                    name_norm=name_norm,
                    created_at=_utc_now(),
                )
            )
        now = _utc_now()
        candidate.status = "confirmed"
        candidate.unit_id = unit.unit_id
        candidate.decided_by = request.actor
        candidate.decided_at = now
        active_session.add(
            KpiUnitAudit(
                audit_id=f"audit_{uuid4().hex}",
                unit_id=unit.unit_id,
                revision=unit.revision,
                action="confirm_merge",
                before=None,
                after={"name_norm": name_norm},
                actor=request.actor,
                created_at=now,
            )
        )
        active_session.commit()
        active_session.refresh(unit)
        aliases = active_session.scalars(select(KpiUnitAliasRow).where(KpiUnitAliasRow.unit_id == unit.unit_id)).all()
        return _unit_model(unit, aliases=aliases), _candidate_model(candidate)
    except Exception:
        active_session.rollback()
        raise
    finally:
        if owns_session:
            active_session.close()


def _candidate_action(name_norm: str, *, action: str, actor: str) -> KpiCandidate:
    with session_factory() as session:
        candidate = _candidate(session, name_norm)
        expected = "pending" if action == "ignore" else "ignored"
        if candidate.status != expected:
            raise KpiError(KpiErrorCode.CANDIDATE_STATE_INVALID, "候选状态不允许该操作", status_code=409)
        candidate.status = "ignored" if action == "ignore" else "pending"
        candidate.decided_by = actor
        candidate.decided_at = _utc_now()
        session.commit()
        return _candidate_model(candidate)


def ignore_candidate(name_norm: str, actor: str = "local") -> KpiCandidate:
    return _candidate_action(name_norm, action="ignore", actor=actor)


def restore_candidate(name_norm: str, actor: str = "local") -> KpiCandidate:
    return _candidate_action(name_norm, action="restore", actor=actor)


def _list_page(rows: list[T], page: int, page_size: int) -> tuple[list[T], int]:
    total = len(rows)
    start = (page - 1) * page_size
    return rows[start : start + page_size], total


def _validate_ne_types(ne_types: list[str]) -> list[str]:
    from app.services.kpi.candidates import _validate_ne_type

    normalized: list[str] = []
    for item in ne_types:
        value = _validate_ne_type(item)
        if value not in normalized:
            normalized.append(value)
    if not normalized:
        raise KpiError(KpiErrorCode.NE_TYPE_UNKNOWN, "归属网元类型不能为空")
    return normalized


def _upsert_aliases(
    session: Session,
    unit: KpiUnitRow,
    aliases: list[str],
    actor: str,
    *,
    commit: bool = True,
) -> None:
    """整体替换单元别名；name_en 归一化名始终归属本单元。"""
    normalized_names = {normalize_name(unit.name_en): unit.name_en}
    for raw in aliases:
        cleaned = raw.strip()
        if not cleaned:
            continue
        normalized_names[normalize_name(cleaned)] = cleaned

    owners: dict[str, str] = {}
    for row in session.scalars(select(KpiUnitRow)).all():
        owners[normalize_name(row.name_en)] = row.unit_id
    for alias in session.scalars(select(KpiUnitAliasRow)).all():
        if alias.unit_id != unit.unit_id:
            owners[alias.name_norm] = alias.unit_id
    conflicts = [name for name in normalized_names if owners.get(name, unit.unit_id) != unit.unit_id]
    if conflicts:
        raise KpiError(
            KpiErrorCode.NAME_CONFLICT,
            "单元名称已归属其他单元",
            status_code=409,
            detail={"norm_name": conflicts[0]},
        )

    existing = {
        alias.name_norm: alias
        for alias in session.scalars(select(KpiUnitAliasRow).where(KpiUnitAliasRow.unit_id == unit.unit_id)).all()
    }
    session.query(KpiUnitAliasRow).where(
        KpiUnitAliasRow.unit_id == unit.unit_id,
        KpiUnitAliasRow.name_norm.not_in(list(normalized_names)),
    ).delete(synchronize_session=False)
    for name, raw in normalized_names.items():
        row = existing.get(name)
        if row is None:
            session.add(
                KpiUnitAliasRow(
                    alias_id=f"alias_{uuid4().hex}",
                    unit_id=unit.unit_id,
                    name_raw=raw,
                    name_norm=name,
                    created_at=_utc_now(),
                )
            )
        else:
            row.name_raw = raw
    if commit:
        session.commit()


def list_units(
    *,
    keyword: str | None = None,
    network_element_type: str | None = None,
    enabled: bool | None = None,
    page: int = 1,
    page_size: int = 10,
) -> KpiPage[KpiUnit]:
    """按编码、中英文名与别名模糊检索测量单元。"""
    with session_factory() as session:
        rows = session.scalars(select(KpiUnitRow)).all()
        filtered: list[KpiUnitRow] = []
        needle = normalize_name(keyword) if keyword else None
        for row in rows:
            if enabled is not None and bool(row.enabled) != enabled:
                continue
            if network_element_type and network_element_type not in row.network_element_types:
                continue
            alias_names = [alias.name_norm for alias in row.aliases]
            row_needles = {
                normalize_name(row.unit_code),
                normalize_name(row.name_zh or ""),
                normalize_name(row.name_en),
                *alias_names,
            }
            if needle and needle not in row_needles and not any(needle in item for item in row_needles):
                continue
            filtered.append(row)
        page_rows, total = _list_page(sorted(filtered, key=lambda item: item.updated_at, reverse=True), page, page_size)
        return KpiPage[KpiUnit](
            items=[_unit_model(row) for row in page_rows], page=page, page_size=page_size, total=total
        )


def get_unit(unit_id: str) -> KpiUnit:
    with session_factory() as session:
        row = session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_id == unit_id)).first()
        if row is None:
            raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "测量单元不存在", status_code=404)
        return _unit_model(row)


def update_unit(unit_id: str, request: KpiUnitPatchRequest) -> KpiUnit:
    """整体替换可维护字段；unit_code 永不修改，变更写入审计。"""
    with session_factory() as session:
        row = session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_id == unit_id)).first()
        if row is None:
            raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "测量单元不存在", status_code=404)
        before = {
            "name_zh": row.name_zh,
            "name_en": row.name_en,
            "aliases": [alias.name_raw for alias in row.aliases],
            "network_element_types": row.network_element_types,
        }
        changed = False
        if request.name_en is not None:
            cleaned = request.name_en.strip()
            if not cleaned:
                raise KpiError(KpiErrorCode.NE_TYPE_UNKNOWN, "英文名不能为空")
            row.name_en = cleaned
            changed = True
        if request.name_zh is not None:
            row.name_zh = request.name_zh.strip() or None
            changed = True
        if request.network_element_types is not None:
            row.network_element_types = _validate_ne_types(request.network_element_types)
            changed = True
        if changed:
            row.updated_by = request.actor
            row.updated_at = _utc_now()
            row.revision += 1
            session.add(
                KpiUnitAudit(
                    audit_id=f"audit_{uuid4().hex}",
                    unit_id=row.unit_id,
                    revision=row.revision,
                    action="update",
                    before=before,
                    after={
                        "name_zh": row.name_zh,
                        "name_en": row.name_en,
                        "network_element_types": row.network_element_types,
                    },
                    actor=request.actor,
                    created_at=row.updated_at,
                )
            )
        if request.aliases is not None:
            _upsert_aliases(session, row, request.aliases, request.actor, commit=False)
        session.commit()
        session.refresh(row)
        return _unit_model(row)


def set_unit_enabled(unit_id: str, enabled: bool, actor: str = "local") -> KpiUnit:
    """启停测量单元；重复启停不递增 revision。"""
    with session_factory() as session:
        row = session.scalars(select(KpiUnitRow).where(KpiUnitRow.unit_id == unit_id)).first()
        if row is None:
            raise KpiError(KpiErrorCode.UNIT_NOT_FOUND, "测量单元不存在", status_code=404)
        if bool(row.enabled) != enabled:
            row.enabled = enabled
            row.updated_by = actor
            row.updated_at = _utc_now()
            row.revision += 1
            session.add(
                KpiUnitAudit(
                    audit_id=f"audit_{uuid4().hex}",
                    unit_id=row.unit_id,
                    revision=row.revision,
                    action="enable" if enabled else "disable",
                    before={"enabled": not enabled},
                    after={"enabled": enabled},
                    actor=actor,
                    created_at=row.updated_at,
                )
            )
            session.commit()
            session.refresh(row)
        return _unit_model(row)
