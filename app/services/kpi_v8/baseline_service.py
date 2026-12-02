"""KPI v8 基线与建议服务。"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.api.errors import AppError
from app.models.db import KpiV8Baseline, session_factory
from app.models.kpi_v8 import (
    KpiBaselineCreateV8,
    KpiBaselinePageV8,
    KpiBaselineSourceV8,
    KpiBaselineSuggestionPageV8,
    KpiBaselineSuggestionV8,
    KpiBaselineV8,
)
from app.services.kpi_v8.column_ignore import default_output_root
from app.services.kpi_v8.evaluator import EvaluationBaseline
from app.services.kpi_v8.repository import record_audit

_AUDIT_SOURCE = "kpi_v8_baseline"
_RECENT_TASK_LIMIT = 5


class BaselineConflictError(AppError):
    """基线身份冲突。"""

    def __init__(self, version: str, unit_id: str, column_key: str) -> None:
        super().__init__(
            "kpi_baseline_conflict",
            "基线身份冲突",
            409,
            {"version": version, "unit_id": unit_id, "column_key": column_key},
        )


def _utc_now() -> datetime:
    return datetime.now(UTC).astimezone(UTC)


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _selector_json(value: Mapping[str, str] | None) -> str:
    normalized = {str(key).strip(): str(item).strip() for key, item in (value or {}).items() if str(key).strip()}
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _baseline_payload(row: KpiV8Baseline) -> KpiBaselineV8:
    selector = json.loads(row.selector_json)
    return KpiBaselineV8(
        baseline_id=row.baseline_id,
        version=row.version,
        unit_id=row.unit_resource_id,
        column_key=row.source_column_key,
        object_selector=selector if selector else None,
        value=row.value,
        source_task_id=row.source_task_id,
        created_at=_iso_timestamp(_aware(row.created_at)),
        updated_at=_iso_timestamp(_aware(row.updated_at)),
    )


def create_baseline(
    request: KpiBaselineCreateV8,
    *,
    actor: str,
    request_id: str | None = None,
) -> KpiBaselineV8:
    """创建一条基线；身份冲突时不覆盖。"""
    now = _utc_now()
    selector_json = _selector_json(request.object_selector)
    identity = {
        "version": request.version,
        "unit_id": request.unit_id,
        "column_key": request.column_key,
        "selector_json": selector_json,
    }
    baseline_id = (
        "BL_"
        + hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:28]
    )
    with session_factory() as session:
        existing = session.get(KpiV8Baseline, baseline_id)
        if existing is not None:
            raise BaselineConflictError(request.version, request.unit_id, request.column_key)
        row = KpiV8Baseline(
            baseline_id=baseline_id,
            version=request.version,
            unit_resource_id=request.unit_id,
            source_column_key=request.column_key,
            selector_json=selector_json,
            value=request.value,
            source_task_id=request.source_task_id,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        audit_payload = {
            "action": "created",
            "baseline": baseline_id,
            "at": now.isoformat(),
            "nonce": hashlib.sha256(baseline_id.encode()).hexdigest()[:12],
        }
        canonical = json.dumps(audit_payload, sort_keys=True, separators=(",", ":"))
        record_audit(
            session,
            audit_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
            entity_type="kpi_v8_baseline",
            entity_id=baseline_id,
            action="created",
            actor=actor,
            source=_AUDIT_SOURCE,
            created_at=now,
            before_snapshot=None,
            after_snapshot={"identity": identity, "value": request.value, "source_task_id": request.source_task_id},
            request_id=request_id,
        )
        session.commit()
        return _baseline_payload(row)


def list_baselines(
    *,
    version: str | None = None,
    unit_id: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> KpiBaselinePageV8:
    """返回基线分页。"""
    with session_factory() as session:
        query = select(KpiV8Baseline)
        if version is not None:
            query = query.where(KpiV8Baseline.version == version)
        if unit_id is not None:
            query = query.where(KpiV8Baseline.unit_resource_id == unit_id)
        rows = list(session.scalars(query.order_by(KpiV8Baseline.version, KpiV8Baseline.baseline_id)).all())
        total = len(rows)
        start = (page - 1) * page_size
        return KpiBaselinePageV8(
            items=[_baseline_payload(row) for row in rows[start : start + page_size]],
            page=page,
            page_size=page_size,
            total=total,
        )


def get_evaluation_baselines(version: str) -> tuple[EvaluationBaseline, ...]:
    """读取指定版本全部基线，供评估器执行最具体选择器匹配。"""
    with session_factory() as session:
        rows = list(
            session.scalars(
                select(KpiV8Baseline).where(KpiV8Baseline.version == version).order_by(KpiV8Baseline.baseline_id)
            ).all()
        )
    return tuple(
        EvaluationBaseline(
            baseline_id=row.baseline_id,
            unit_id=row.unit_resource_id,
            source_column_key=row.source_column_key,
            object_selector=json.loads(row.selector_json) or None,
            source=KpiBaselineSourceV8.MANAGED,
        )
        for row in rows
    )


def match_baseline(
    *,
    version: str,
    unit_id: str,
    column_key: str,
    object: Mapping[str, str] | None = None,
) -> KpiBaselineV8 | None:
    """按任务冻结身份匹配基线；命中多条时取选择器最具体的一条。"""
    selector_items = {str(key).strip(): str(value).strip() for key, value in (object or {}).items() if str(key).strip()}
    with session_factory() as session:
        rows = list(
            session.scalars(
                select(KpiV8Baseline).where(
                    KpiV8Baseline.version == version,
                    KpiV8Baseline.unit_resource_id == unit_id,
                    KpiV8Baseline.source_column_key == column_key,
                )
            ).all()
        )
    candidates: list[tuple[int, KpiV8Baseline]] = []
    for row in rows:
        selector = json.loads(row.selector_json)
        if not selector:
            candidates.append((0, row))
            continue
        if all(selector_items.get(key) == value for key, value in selector.items()):
            candidates.append((len(selector), row))
    if not candidates:
        return None
    return _baseline_payload(max(candidates, key=lambda item: item[0])[1])


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _published_at(snapshot: Mapping[str, Any]) -> datetime:
    value = snapshot.get("published_at")
    if not isinstance(value, str):
        return datetime.min.replace(tzinfo=UTC)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        raise ValueError("values is empty")
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile / 100 * len(ordered)))
    return ordered[rank - 1]


def list_suggestions(
    *,
    page: int = 1,
    page_size: int = 50,
    output_root: Path | str | None = None,
    version: str | None = None,
    unit_id: str | None = None,
) -> KpiBaselineSuggestionPageV8:
    """基于最近任务结果输出基线建议；建议值始终记录最近来源任务。"""
    root = Path(output_root) if output_root is not None else default_output_root()
    candidates: list[tuple[datetime, Path, dict[str, Any]]] = []
    for snapshot_path in root.glob("*/kpi_v8/snapshot.json"):
        snapshot = _read_json(snapshot_path)
        if snapshot is None:
            continue
        summary = _read_json(snapshot_path.with_name("summary.json"))
        if summary is None or summary.get("status") not in {"ready", "partial"}:
            continue
        candidates.append((_published_at(snapshot), snapshot_path, summary))
    candidates.sort(key=lambda item: (item[0], item[1].as_posix()), reverse=True)
    collected: dict[tuple[str, str, str], tuple[list[float], str]] = {}
    for _published, _snapshot_path, summary in candidates[:_RECENT_TASK_LIMIT]:
        for unit_result in summary.get("units", ()) if isinstance(summary.get("units", ()), (list, tuple)) else ():
            if not isinstance(unit_result, Mapping):
                continue
            result_unit_id = unit_result.get("unit_id")
            if not isinstance(result_unit_id, str):
                continue
            metrics = unit_result.get("metrics", ())
            if not isinstance(metrics, (list, tuple)):
                continue
            for metric in metrics:
                if not isinstance(metric, Mapping):
                    continue
                column_key = metric.get("source_column_key")
                value = metric.get("value")
                if not isinstance(column_key, str) or not isinstance(value, (int, float)) or isinstance(value, bool):
                    continue
                if not math.isfinite(float(value)):
                    continue
                identity = (str(summary.get("config_version")), result_unit_id, column_key)
                if version is not None and identity[0] != version:
                    continue
                if unit_id is not None and identity[1] != unit_id:
                    continue
                values, source_task_id = collected.get(identity, ([], ""))
                values.append(float(value))
                collected[identity] = (values, source_task_id or str(summary.get("task_id")))
    items: list[KpiBaselineSuggestionV8] = []
    for (version, unit_id, column_key), (values, source_task_id) in sorted(collected.items()):
        items.append(
            KpiBaselineSuggestionV8(
                version=version,
                unit_id=unit_id,
                column_key=column_key,
                p95=_percentile(values, 95),
                p99=_percentile(values, 99),
                source_task_id=source_task_id,
            )
        )
    total = len(items)
    start = (page - 1) * page_size
    return KpiBaselineSuggestionPageV8(
        items=items[start : start + page_size],
        page=page,
        page_size=page_size,
        total=total,
    )
