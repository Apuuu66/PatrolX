"""候选 upsert 的状态保留与去重行为测试（FR-006/007）。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.db import KpiUnitCandidate, init_db, session_factory
from app.services.kpi.candidates import CandidateOccurrence, upsert_candidates


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "sqlite_path", tmp_path / "patrolx.db")
    init_db()


def _seed(name_norm: str, status: str = "pending", occurrences: int = 1) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        session.add(
            KpiUnitCandidate(
                name_norm=name_norm,
                display_name="历史写法",
                status=status,
                unit_id="u-1" if status == "confirmed" else None,
                network_element_types=["UMF"],
                first_seen_at=now,
                last_seen_at=now,
                occurrence_count=occurrences,
                example_path="old.csv",
                last_task_id="old-task",
            )
        )
        session.commit()


def test_repeated_pending_occurrence_updates_without_new_row(isolated_db: None) -> None:
    _seed("pod metric unit")
    first = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    count = upsert_candidates(
        task_id="task-2",
        ne_type="UMF",
        occurrences=[
            CandidateOccurrence(name_norm="pod metric unit", display_name="Pod Metric Unit", path="kpi/a.csv"),
            CandidateOccurrence(name_norm="pod metric unit", display_name="Pod Metric Unit", path="kpi/b.csv"),
        ],
        occurred_at=first,
    )
    assert count == 0
    with session_factory() as session:
        rows = session.scalars(select(KpiUnitCandidate)).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.occurrence_count == 3
        assert row.display_name == "Pod Metric Unit"
        assert row.example_path == "kpi/b.csv"
        assert row.last_task_id == "task-2"
        assert row.status == "pending"


def test_confirmed_and_ignored_state_is_not_overwritten(isolated_db: None) -> None:
    _seed("confirmed unit", "confirmed")
    _seed("ignored unit", "ignored")
    count = upsert_candidates(
        task_id="task-2",
        ne_type="CSP",
        occurrences=[
            CandidateOccurrence(name_norm="confirmed unit", display_name="Confirmed Unit", path="kpi/a.csv"),
            CandidateOccurrence(name_norm="ignored unit", display_name="Ignored Unit", path="kpi/b.csv"),
            CandidateOccurrence(name_norm="new unit", display_name="New Unit", path="kpi/c.csv"),
        ],
        occurred_at=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
    )
    assert count == 1
    with session_factory() as session:
        rows = {row.name_norm: row for row in session.scalars(select(KpiUnitCandidate)).all()}
        assert rows["confirmed unit"].status == "confirmed"
        assert rows["confirmed unit"].unit_id == "u-1"
        assert rows["ignored unit"].status == "ignored"
        assert rows["new unit"].status == "pending"
        assert rows["confirmed unit"].network_element_types == ["UMF", "CSP"]
        assert rows["ignored unit"].network_element_types == ["UMF", "CSP"]


def test_unknown_ne_type_is_rejected(isolated_db: None) -> None:
    with pytest.raises(ValueError, match="未知网元类型"):
        upsert_candidates(
            task_id="task",
            ne_type="XXX",
            occurrences=[CandidateOccurrence(name_norm="x", display_name="X", path="x.csv")],
        )
