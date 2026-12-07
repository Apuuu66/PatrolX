"""KPI v8 动态测量单元配置服务。"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.errors import AppError
from app.models.db import KpiV8Resource, session_factory
from app.models.kpi_v8 import (
    KpiMeasurementUnitCreateV8,
    KpiMeasurementUnitPageV8,
    KpiMeasurementUnitPatchV8,
    KpiMeasurementUnitV8,
)
from app.services.kpi_v8 import column_ignore, repository
from app.services.kpi_v8.resources import normalize_resource_id, normalize_text_key

_AUDIT_SOURCE = "kpi_v8_units"
_PREFIXED_CODE = re.compile(r"^(MU|ME|UNIT)_.+$")


class UnitNotFoundError(AppError):
    """测量单元不存在。"""

    def __init__(self, unit_id: str) -> None:
        super().__init__("kpi_unit_not_found", "测量单元不存在", 404, {"unit_id": unit_id})


class UnitConflictError(AppError):
    """测量单元标识或片段冲突。"""

    def __init__(self, code: str, fragment: str | None = None) -> None:
        detail: dict[str, object] = {"code": code}
        if fragment is not None:
            detail["fragment"] = fragment
        super().__init__("kpi_unit_conflict", "测量单元编码或片段冲突", 409, detail)


def _utc_now() -> datetime:
    return datetime.now(UTC).astimezone(UTC)


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _aware(value: datetime) -> datetime:
    """SQLite DateTime 可能返回 naive；统一视为 UTC。"""
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _unit_identity(code: str) -> tuple[str, str]:
    """返回人工新增单元的 (resource_id, resource_code)。"""
    normalized = unicodedata.normalize("NFKC", code.strip())
    if _PREFIXED_CODE.fullmatch(normalized):
        try:
            resource_id, _, resource_code = normalize_resource_id(normalized)
            if resource_id.startswith("MU_"):
                return resource_id, resource_code
        except ValueError as exc:
            raise UnitConflictError(normalized) from exc
        raise UnitConflictError(normalized)
    resource_code = normalize_text_key(normalized)
    return f"MU_{resource_code.upper()}", resource_code


def _fragment_conflict(
    resources: list[KpiV8Resource],
    *,
    fragment: str,
    current_id: str | None = None,
) -> bool:
    normalized = normalize_text_key(fragment)
    for resource in resources:
        if resource.resource_id == current_id:
            continue
        if any(normalize_text_key(item.fragment) == normalized for item in resource.fragments if item.enabled):
            return True
    return False


def _unit_payload(
    resource: KpiV8Resource,
    snapshot: Mapping[str, Any] | None,
    ignored_keys: Mapping[str, set[str]],
) -> KpiMeasurementUnitV8:
    unit_snapshot = column_ignore._unit_snapshot(snapshot, resource.resource_id)
    columns = column_ignore._observed_columns(unit_snapshot, ignored_keys.get(resource.resource_id, set()))
    manual_fragments = [
        fragment
        for fragment in resource.fragments
        if fragment.origin == "manual" and fragment.enabled and fragment.fragment.strip()
    ]
    manual_fragments = sorted(
        manual_fragments,
        key=lambda fragment: (_aware(fragment.updated_at), fragment.fragment),
        reverse=True,
    )
    fragment = manual_fragments[0].fragment if manual_fragments else normalize_text_key(resource.name_en)
    return KpiMeasurementUnitV8(
        unit_id=resource.resource_id,
        code=resource.resource_code,
        name_zh=resource.name_zh,
        name_en=resource.name_en,
        fragment=fragment,
        fragment_override=bool(manual_fragments and manual_fragments[0].fragment_override),
        enabled=resource.enabled,
        observed_columns=columns,
        last_matched_file_count=column_ignore._last_matched_file_count(unit_snapshot),
        created_at=_iso_timestamp(_aware(resource.created_at)),
        updated_at=_iso_timestamp(_aware(resource.updated_at)),
    )


def list_units(
    *,
    enabled: bool | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
    output_root: Path | str | None = None,
) -> KpiMeasurementUnitPageV8:
    """返回动态测量单元分页与最近任务观测事实。"""
    root = Path(output_root) if output_root is not None else column_ignore.default_output_root()
    snapshot = column_ignore._latest_snapshot(root)
    ignored_keys = column_ignore.ignored_columns(output_root=root)
    with session_factory() as session:
        resources = list(
            session.scalars(
                select(KpiV8Resource)
                .options(selectinload(KpiV8Resource.fragments))
                .where(KpiV8Resource.resource_type == "MU")
                .order_by(KpiV8Resource.resource_id)
            ).all()
        )
    if enabled is not None:
        resources = [resource for resource in resources if resource.enabled == enabled]
    if keyword:
        normalized = keyword.casefold()
        resources = [
            resource
            for resource in resources
            if any(
                normalized in field.casefold()
                for field in (
                    resource.resource_id,
                    resource.resource_code,
                    resource.name_zh,
                    resource.name_en,
                    resource.semantic_key,
                    *[fragment.fragment for fragment in resource.fragments],
                )
            )
        ]
    total = len(resources)
    start = (page - 1) * page_size
    return KpiMeasurementUnitPageV8(
        items=[_unit_payload(resource, snapshot, ignored_keys) for resource in resources[start : start + page_size]],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_unit(
    unit_id: str,
    *,
    output_root: Path | str | None = None,
) -> KpiMeasurementUnitV8:
    """返回一个测量单元详情。"""
    root = Path(output_root) if output_root is not None else column_ignore.default_output_root()
    snapshot = column_ignore._latest_snapshot(root)
    ignored_keys = column_ignore.ignored_columns(output_root=root)
    with session_factory() as session:
        resource = session.get(KpiV8Resource, unit_id)
        if resource is None:
            raise UnitNotFoundError(unit_id)
        return _unit_payload(resource, snapshot, ignored_keys)


def _unit_resources(session) -> list[KpiV8Resource]:
    return list(
        session.scalars(
            select(KpiV8Resource)
            .options(selectinload(KpiV8Resource.fragments))
            .where(KpiV8Resource.resource_type == "MU")
            .order_by(KpiV8Resource.resource_id)
        ).all()
    )


def create_unit(
    request: KpiMeasurementUnitCreateV8,
    *,
    actor: str,
    request_id: str | None = None,
    output_root: Path | str | None = None,
) -> KpiMeasurementUnitV8:
    """管理员显式新增测量单元；任务发现不会自动新增长期资源。"""
    now = _utc_now()
    resource_id, resource_code = _unit_identity(request.code)
    with session_factory() as session:
        resources = _unit_resources(session)
        if any(resource.resource_id == resource_id for resource in resources):
            raise UnitConflictError(resource_code)
        if any(resource.resource_code == resource_code for resource in resources):
            raise UnitConflictError(resource_code)
        if _fragment_conflict(resources, fragment=request.fragment):
            raise UnitConflictError(resource_code, request.fragment)
        resource, _ = repository.upsert_resource(
            session,
            resource_id=resource_id,
            resource_type="MU",
            resource_code=resource_code,
            name_zh=request.name_zh,
            name_en=request.name_en,
            semantic_key=normalize_text_key(request.name_en),
            source="manual",
            created_at=now,
            updated_at=now,
        )
        repository.upsert_unit_fragment(
            session,
            unit_resource_id=resource_id,
            fragment=request.fragment,
            origin="manual",
            fragment_override=True,
            created_at=now,
            updated_at=now,
        )
        canonical = json.dumps(
            {"action": "created", "unit": resource_id, "at": now.isoformat(), "nonce": uuid.uuid4().hex},
            sort_keys=True,
            separators=(",", ":"),
        )
        repository.record_audit(
            session,
            audit_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
            entity_type="kpi_v8_measurement_unit",
            entity_id=resource_id,
            action="created",
            actor=actor,
            source=_AUDIT_SOURCE,
            created_at=now,
            before_snapshot=None,
            after_snapshot={
                "code": resource_code,
                "name_zh": request.name_zh,
                "name_en": request.name_en,
                "fragment": request.fragment,
                "enabled": request.enabled,
            },
            request_id=request_id,
        )
        session.commit()
        session.refresh(resource, attribute_names=["fragments"])
        snapshot = column_ignore._latest_snapshot(output_root)
        ignored_keys = column_ignore.ignored_columns(output_root=output_root)
        return _unit_payload(resource, snapshot, ignored_keys)


def update_unit(
    unit_id: str,
    request: KpiMeasurementUnitPatchV8,
    *,
    actor: str,
    request_id: str | None = None,
    output_root: Path | str | None = None,
) -> KpiMeasurementUnitV8:
    """更新片段覆盖、片段启用与单元启停。"""
    now = _utc_now()
    with session_factory() as session:
        resource = session.get(KpiV8Resource, unit_id)
        if resource is None:
            raise UnitNotFoundError(unit_id)
        resources = _unit_resources(session)
        before = {
            "fragment": next(
                (fragment.fragment for fragment in resource.fragments if fragment.origin == "manual"),
                resource.resource_code,
            ),
            "fragment_override": any(
                fragment.fragment_override and fragment.origin == "manual" for fragment in resource.fragments
            ),
            "enabled": resource.enabled,
        }
        if request.fragment is not None:
            if _fragment_conflict(resources, fragment=request.fragment, current_id=unit_id):
                raise UnitConflictError(resource.resource_code, request.fragment)
            fragment, _ = repository.upsert_unit_fragment(
                session,
                unit_resource_id=unit_id,
                fragment=request.fragment,
                origin="manual",
                fragment_override=request.fragment_override is not False,
                created_at=now,
                updated_at=now,
            )
            fragment.fragment_override = request.fragment_override is not False
            fragment.enabled = True
            fragment.revision += 1
            fragment.updated_at = now
        elif request.fragment_override is False:
            for fragment in resource.fragments:
                fragment.fragment_override = False
                fragment.revision += 1
                fragment.updated_at = now
        if request.enabled is not None:
            resource.enabled = request.enabled
            resource.revision += 1
            resource.updated_at = now
        after = {
            "fragment": request.fragment or before["fragment"],
            "fragment_override": (
                before["fragment_override"]
                if request.fragment is None and request.fragment_override is None
                else request.fragment_override is not False
            ),
            "enabled": request.enabled if request.enabled is not None else before["enabled"],
        }
        canonical = json.dumps(
            {"action": "updated", "unit": unit_id, "at": now.isoformat(), "nonce": uuid.uuid4().hex},
            sort_keys=True,
            separators=(",", ":"),
        )
        repository.record_audit(
            session,
            audit_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
            entity_type="kpi_v8_measurement_unit",
            entity_id=unit_id,
            action="updated",
            actor=actor,
            source=_AUDIT_SOURCE,
            created_at=now,
            before_snapshot=before,
            after_snapshot=after,
            request_id=request_id,
        )
        session.commit()
        session.refresh(resource, attribute_names=["fragments"])
        snapshot = column_ignore._latest_snapshot(output_root)
        ignored_keys = column_ignore.ignored_columns(output_root=output_root)
        return _unit_payload(resource, snapshot, ignored_keys)
