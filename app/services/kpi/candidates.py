"""候选发现资产的仓储服务；保证发现表不随任务增长。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db import KpiUnitCandidate
from app.services.extraction.config import load_classification_config


@dataclass(frozen=True, slots=True)
class CandidateOccurrence:
    """一次文件级候选出现；任务内重复名称由仓储聚合。"""

    name_norm: str
    display_name: str
    path: str


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validate_ne_type(ne_type: str) -> str:
    normalized = ne_type.strip().upper()
    profiles = load_classification_config(settings.config / "classify_rules.yaml").profiles
    if normalized not in profiles:
        raise ValueError(f"未知网元类型: {normalized}")
    return normalized


def upsert_candidates(
    *,
    task_id: str,
    ne_type: str,
    occurrences: list[CandidateOccurrence],
    occurred_at: datetime | None = None,
    session: Session | None = None,
) -> int:
    """按 ``name_norm`` 去重更新候选；返回本任务新建候选数。

    已确认/已忽略候选的状态与归属不自动覆盖；仅刷新最近出现证据。
    """
    normalized_ne_type = _validate_ne_type(ne_type)
    seen = datetime.now(UTC) if occurred_at is None else occurred_at
    grouped: dict[str, CandidateOccurrence] = {}
    counts: dict[str, int] = {}
    for item in occurrences:
        if not item.name_norm:
            continue
        grouped[item.name_norm] = item
        counts[item.name_norm] = counts.get(item.name_norm, 0) + 1

    owns_session = session is None
    active_session = session or Session(bind=None)
    if owns_session:
        from app.models.db import session_factory

        active_session = session_factory()
    try:
        created = 0
        keys = sorted(grouped)
        rows = active_session.scalars(select(KpiUnitCandidate).where(KpiUnitCandidate.name_norm.in_(keys))).all()
        by_norm = {row.name_norm: row for row in rows}
        for key in keys:
            occurrence = grouped[key]
            row = by_norm.get(key)
            if row is None:
                row = KpiUnitCandidate(
                    name_norm=key,
                    display_name=occurrence.display_name,
                    status="pending",
                    network_element_types=[normalized_ne_type],
                    first_seen_at=seen,
                    last_seen_at=seen,
                    occurrence_count=counts[key],
                    example_path=occurrence.path,
                    last_task_id=task_id,
                )
                active_session.add(row)
                created += 1
                continue
            row.display_name = occurrence.display_name
            if normalized_ne_type not in row.network_element_types:
                row.network_element_types = [*row.network_element_types, normalized_ne_type]
            row.last_seen_at = seen
            row.occurrence_count += counts[key]
            row.example_path = occurrence.path
            row.last_task_id = task_id
        active_session.commit()
        return created
    except Exception:
        active_session.rollback()
        raise
    finally:
        if owns_session:
            active_session.close()


__all__ = ["CandidateOccurrence", "upsert_candidates"]
