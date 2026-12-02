"""T041：基线清空、revision 冲突、并发写与审计同事务。"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from app.models.db import (
    KpiV7Baseline,
    KpiV7BaselineRevision,
    KpiV7ConfigAudit,
    KpiV7MetricDefinition,
    session_factory,
)
from app.models.kpi_v7 import KpiBaselinePatchV7
from app.services.kpi_v7 import config
from app.services.kpi_v7.errors import KpiConfigError

BASELINE_ID = "baseline-cpu"


def _seed(value: float | None = 80.0, *, revision: int = 4) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-cpu",
                metric_id="CPU",
                name_zh="CPU 使用率",
                name_en="CPU Usage",
                unit_code="percent",
                primary_behavior="cpu_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            KpiV7Baseline(
                baseline_id=BASELINE_ID,
                version_key="V1",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                baseline_value=value,
                state="no_baseline" if value is None else "active",
                source="preset",
                revision=revision,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def _patch(*, expected_revision: int, value: float | None, reason: str = "调整基线") -> KpiBaselinePatchV7:
    return KpiBaselinePatchV7(expected_revision=expected_revision, baseline_value=value, change_reason=reason)


def _update(session: Any, patch: KpiBaselinePatchV7, *, actor: str = "admin") -> Any:
    return config.update_baseline(
        session,
        BASELINE_ID,
        patch,
        actor=actor,
        request_id="req-baseline",
        request_fingerprint="f" * 64,
    )


def _counts() -> tuple[int, int, int]:
    with session_factory() as session:
        return (
            int(session.scalar(select(func.count()).select_from(KpiV7BaselineRevision)) or 0),
            int(
                session.scalar(
                    select(func.count()).select_from(KpiV7ConfigAudit).where(KpiV7ConfigAudit.entity_type == "baseline")
                )
                or 0
            ),
            int(
                session.scalar(
                    select(func.count())
                    .select_from(KpiV7MetricDefinition)
                    .where(KpiV7MetricDefinition.metric_id == "CPU")
                )
                or 0
            ),
        )


def test_clear_baseline_enters_no_baseline_and_audits_atomically(isolated_db: Path) -> None:
    _seed(80.0)

    with session_factory() as session:
        dto = _update(session, _patch(expected_revision=4, value=None, reason="清空基线"))
        session.commit()

    assert dto.state == "no_baseline"
    assert dto.baseline_value is None
    assert dto.revision == 5
    assert dto.last_edited_by == "admin"
    with session_factory() as session:
        row = session.get(KpiV7Baseline, BASELINE_ID)
        assert row is not None
        assert row.state == "no_baseline"
        assert row.baseline_value is None
        assert row.revision == 5
        revision = session.scalars(select(KpiV7BaselineRevision)).one()
        assert revision.before_value == 80.0
        assert revision.after_value is None
        assert revision.actor == "admin"
        assert revision.reason == "清空基线"
        audit = session.scalars(select(KpiV7ConfigAudit).where(KpiV7ConfigAudit.entity_type == "baseline")).one()
        assert audit.action == "value_change"
        assert audit.actor == "admin"
        assert audit.after_snapshot is not None
        assert audit.after_snapshot["state"] == "no_baseline"
        assert audit.after_snapshot["baseline_value"] is None
    assert _counts() == (1, 1, 1)


def test_stale_revision_conflict_writes_no_revision_or_audit(isolated_db: Path) -> None:
    _seed(80.0)
    with session_factory() as session:
        _update(session, _patch(expected_revision=4, value=85.0))
        session.commit()

    with session_factory() as session:
        with pytest.raises(KpiConfigError) as error_info:
            _update(session, _patch(expected_revision=4, value=99.0))
        assert error_info.value.code == "kpi_baseline_revision_conflict"
        session.rollback()

    assert _counts() == (1, 1, 1)
    with session_factory() as session:
        row = session.get(KpiV7Baseline, BASELINE_ID)
        assert row is not None
        assert row.baseline_value == 85.0
        assert row.revision == 5


def test_concurrent_writes_with_same_revision_only_commit_once(isolated_db: Path) -> None:
    _seed(80.0)
    start = threading.Barrier(2)
    succeeded: list[float] = []
    conflicts: list[str] = []
    failures: list[str] = []

    def worker(value: float) -> None:
        try:
            with session_factory() as session:
                start.wait(timeout=5)
                dto = _update(session, _patch(expected_revision=4, value=value))
                session.commit()
                succeeded.append(float(dto.baseline_value or 0.0))
        except KpiConfigError as exc:
            conflicts.append(exc.code)
        except Exception as exc:  # pragma: no cover - 仅用于暴露锁或事务异常
            failures.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(value,)) for value in (85.0, 90.0)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert failures == []
    assert len(succeeded) == 1
    assert conflicts == ["kpi_baseline_revision_conflict"]
    with session_factory() as session:
        row = session.get(KpiV7Baseline, BASELINE_ID)
        assert row is not None
        assert row.revision == 5
        assert row.baseline_value == succeeded[0]
    assert _counts() == (1, 1, 1)


def test_audit_failure_rolls_back_value_and_revision(isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(80.0)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(config, "_append_audit", boom)
    with session_factory() as session:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            _update(session, _patch(expected_revision=4, value=70.0))
        session.rollback()

    assert _counts() == (0, 0, 1)
    with session_factory() as session:
        row = session.get(KpiV7Baseline, BASELINE_ID)
        assert row is not None
        assert row.baseline_value == 80.0
        assert row.state == "active"
        assert row.revision == 4
