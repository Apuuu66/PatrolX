"""KPI 语义自动阈值配置与注册行为测试。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.db import KpiMetric, KpiMetricThreshold, KpiThresholdAudit, KpiUnit, session_factory
from app.models.kpi import FileOutcome
from app.services.kpi.files import FileDiscovery, FileDiscoveryResult
from app.services.kpi.formats import load_formats
from app.services.kpi.semantic_thresholds import (
    KpiSemanticThresholdError,
    load_semantic_thresholds,
)
from app.services.kpi.snapshot import _upsert_metrics

NOW = datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "patrolx-semantic.db"
    monkeypatch.setattr("app.models.db.settings.sqlite_path", path)
    from app.models.db import init_db

    init_db()
    return path


def _write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "kpi_semantic_thresholds.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _create_unit(unit_id: str = "u-1", unit_code: str = "pod_metric_unit") -> None:
    with session_factory() as session:
        session.add(
            KpiUnit(
                unit_id=unit_id,
                unit_code=unit_code,
                name_en="Pod Metric Unit",
                network_element_types=["UMF"],
                enabled=True,
                source="confirm",
                revision=1,
                created_by="local",
                updated_by="local",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()


def _metric_by_column(column_name: str) -> KpiMetric | None:
    with session_factory() as session:
        row = session.scalar(
            select(KpiMetric).options(selectinload(KpiMetric.threshold)).where(KpiMetric.column_name == column_name)
        )
        if row is None:
            return None
        session.refresh(row)
        return row


def _run_upsert(data_dir: Path, path: str, unit_code: str = "pod_metric_unit") -> None:
    resolved = load_formats(None, {"UMF"}).resolve("UMF")
    with session_factory() as session:
        unit = session.scalar(select(KpiUnit).where(KpiUnit.unit_code == unit_code))
        assert unit is not None
        discovery = FileDiscoveryResult(
            files=[
                FileDiscovery(
                    path=path,
                    outcome=FileOutcome.MATCHED,
                    unit_id=unit.unit_id,
                    unit_code=unit.unit_code,
                )
            ],
            selected_periods={},
            candidates=[],
        )
        _upsert_metrics(
            task_id="task-semantic",
            data_dir=data_dir,
            snapshot=discovery,
            ne_type="UMF",
            resolved=resolved,
            units_by_code={unit.unit_code: unit},
        )


def test_shipped_config_contains_bilingual_clear_semantics() -> None:
    bundle = load_semantic_thresholds(None)
    success = bundle.match("Call Success Rate(%)")
    failure_rate = bundle.match("呼叫失败率")
    failure_count = bundle.match("呼叫请求失败次数")
    assert success is not None and success.comparison.value == "below"
    assert failure_rate is not None and failure_rate.comparison.value == "above"
    assert failure_count is not None and failure_count.comparison.value == "above"
    assert bundle.match("CPU Usage(%)") is None
    assert bundle.match("Success Requests") is None


def test_invalid_config_is_rejected(tmp_path: Path) -> None:
    path = _write_config(
        tmp_path,
        """
version: 1
semantic_thresholds:
  - id: success_rate
    match: ["success rate"]
    comparison: below
    warn_value: 95
    fail_value: 99
""",
    )
    with pytest.raises(KpiSemanticThresholdError):
        load_semantic_thresholds(path)


def test_snapshot_registers_semantic_thresholds(isolated_db: Path, tmp_path: Path) -> None:
    _create_unit()
    csv_path = "pod_metric_unit_15_0_202612140900.csv"
    (tmp_path / csv_path).write_text(
        "NE Type:UMF\n"
        'Measurement Unit Name:"Pod Metric Unit"\n'
        "Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
        "Call Success Rate(%),Failed Call Requests(times),CPU Usage(%)\n"
        "pod-a,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,99.90,0,70.00\n",
        encoding="utf-8",
    )
    _run_upsert(tmp_path, csv_path)

    success = _metric_by_column("Call Success Rate(%)")
    failure_count = _metric_by_column("Failed Call Requests(times)")
    cpu = _metric_by_column("CPU Usage(%)")
    assert success is not None and success.threshold is not None
    assert (success.threshold.comparison, success.threshold.warn_value, success.threshold.fail_value) == (
        "below",
        99,
        95,
    )
    assert failure_count is not None and failure_count.threshold is not None
    assert (
        failure_count.threshold.comparison,
        failure_count.threshold.warn_value,
        failure_count.threshold.fail_value,
    ) == (
        "above",
        0,
        10,
    )
    assert cpu is not None and cpu.threshold is None
    with session_factory() as session:
        audits = session.scalars(select(KpiThresholdAudit).order_by(KpiThresholdAudit.metric_id)).all()
    assert [audit.actor for audit in sorted(audits, key=lambda item: item.actor)] == [
        "semantic:failure_count",
        "semantic:success_rate",
    ]


def test_manual_threshold_and_deletion_are_preserved(isolated_db: Path, tmp_path: Path) -> None:
    _create_unit()
    csv_path = "pod_metric_unit_15_0_202612140900.csv"
    (tmp_path / csv_path).write_text(
        "NE Type:UMF\n"
        'Measurement Unit Name:"Pod Metric Unit"\n'
        "Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
        "Call Success Rate(%),Media Success Rate(%),CPU Usage(%)\n"
        "pod-a,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,99.90,99.80,70.00\n",
        encoding="utf-8",
    )
    _run_upsert(tmp_path, csv_path)

    existing = _metric_by_column("Call Success Rate(%)")
    deleted = _metric_by_column("Media Success Rate(%)")
    assert existing is not None and deleted is not None
    with session_factory() as session:
        manual = session.get(KpiMetricThreshold, existing.metric_id)
        assert manual is not None
        manual.comparison = "below"
        manual.warn_value = 98
        manual.fail_value = 90
        manual.revision = 2
        manual.updated_by = "admin"
        manual.updated_at = NOW
        removed = session.get(KpiMetricThreshold, deleted.metric_id)
        assert removed is not None
        session.delete(removed)
        session.add(
            KpiThresholdAudit(
                audit_id="audit-deleted",
                metric_id=deleted.metric_id,
                before=None,
                after=None,
                actor="local",
                created_at=NOW,
            )
        )
        session.commit()

    # 已有阈值不覆盖；明确清除过的语义指标也不被自动恢复。
    _run_upsert(tmp_path, csv_path)

    preserved = _metric_by_column("Call Success Rate(%)")
    skipped = _metric_by_column("Media Success Rate(%)")
    assert preserved is not None and preserved.threshold is not None
    assert (
        preserved.threshold.comparison,
        preserved.threshold.warn_value,
        preserved.threshold.fail_value,
    ) == ("below", 98, 90)
    assert skipped is not None and skipped.threshold is None
