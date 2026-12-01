"""KPI v7 测量巡检接线测试。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.inspectors.kpi.measurement import inspector
from app.models.db import (
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    session_factory,
)
from app.models.schemas import RuleStatus
from app.services.executor import RuleContext
from app.services.kpi_v7 import snapshot
from app.services.scanning.catalog import CatalogEntry, TaskFileCatalog

TASK_ID = "task_20260918_001"
NOW = datetime(2026, 9, 18, 9, 59, 58, tzinfo=UTC)
COLUMNS = (
    "Namespace",
    "Pod Name",
    "Container Name",
    "StarTime",
    "EndTime",
    "Period(Minute)",
    "Reliability",
    "Cause",
    "CPU Max Usage(%)",
    "Physical Memory Usage(%)",
    "Success Rate(%)",
    "Failure Count",
    "Session Count",
)


def _csv(rows: list[list[object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return buffer.getvalue().encode()


def _row(*, pod: str = "pod-a", start: str = "2026-09-18 09:00:00", success: object = 100.0) -> list[object]:
    return ["default", pod, "", start, "", 15, "Reliable", "", 50.0, 40.0, success, 0, 1]


def _seed() -> None:
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="default/pod-a",
                display_name="pod-a",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-success",
                metric_id="SUCCESS_RATE",
                name_zh="成功率",
                name_en="Success Rate",
                unit_code="percent",
                display_unit="%",
                primary_behavior="success_rate",
                lifecycle_state="confirmed",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-success",
                measurement_unit_id="pod_metric_unit",
                object_key="default/pod-a",
                metric_definition_id="metric-success",
                source_column="Success Rate(%)",
                source_column_key="success_rate",
                source_path_patterns=[r"kpi/pod_metric_unit_.*\.csv"],
                state="confirmed",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()


def _catalog(tmp_path: Path, files: dict[str, bytes]) -> TaskFileCatalog:
    root = tmp_path / "site"
    root.mkdir(parents=True, exist_ok=True)
    entries: list[CatalogEntry] = []
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        entries.append(
            CatalogEntry(
                relative=Path(relative),
                sha256=hashlib.sha256(content).hexdigest(),
                size=len(content),
            )
        )
    return TaskFileCatalog(root=root, _entries=tuple(sorted(entries, key=lambda item: item.relative.as_posix())))


def _context(
    tmp_path: Path,
    files: dict[str, bytes],
    *,
    catalog: bool = True,
) -> RuleContext:
    ctx = RuleContext(task_id=TASK_ID, data_dir=tmp_path / "output" / TASK_ID, log=lambda *_args, **_kwargs: None)
    ctx.catalog = _catalog(tmp_path, files) if catalog else None
    ctx.files = [Path(relative) for relative in sorted(files)]
    return ctx


def _run(ctx: RuleContext) -> tuple[str | None, Any]:
    prepare = inspector.prepare
    assert prepare is not None
    prepare_state = prepare.run(ctx)
    return prepare_state, inspector.run(ctx)


def test_inspector_publishes_v7_snapshot_and_evidence(tmp_path: Path, isolated_db: Path) -> None:
    """正常 CSV 应发布 generation、current、commit 和单指标证据。"""
    _seed()
    ctx = _context(
        tmp_path,
        {"kpi/pod_metric_unit_15_0_202609180000.csv": _csv([_row()])},
    )

    prepare_state, result = _run(ctx)

    assert prepare_state == "REBUILT"
    assert result.status == RuleStatus.PASS
    assert result.code == inspector.code
    assert result.summary is not None
    assert "KPI" in result.summary
    assert inspector.rule_version == "7.0.1"
    generation_id = result.metadata["generation_id"]
    assert isinstance(generation_id, str)
    assert result.metadata["source_error_count"] == 0
    assert result.metadata["metric_result_count"] == 1
    assert result.metadata["needs_attention_count"] == 0
    assert {"daily_health", "point_generation"}.isdisjoint(result.metadata)

    task_root = ctx.data_dir
    kpi_root = task_root / "kpi"
    assert (kpi_root / "current.json").is_file()
    assert (kpi_root / "publish-commit.json").is_file()
    assert (ctx.prepared_dir / inspector.code / "config-snapshot.json").is_file()
    active = snapshot.read_active_current(task_root)
    assert active["generation_id"] == generation_id
    generation = kpi_root / "generations" / generation_id
    snapshot.validate_generation(generation, task_id=TASK_ID)
    evidence_files = list((generation / "evidence").glob("*.json"))
    assert len(evidence_files) == 1
    payload = json.loads(evidence_files[0].read_text(encoding="utf-8"))
    assert payload["result_id"].startswith("kr_")
    assert payload["points"][0]["value"] == 100.0
    assert payload["points"][0]["included_in_calculation"] is True


def test_one_bad_csv_is_isolated_and_task_still_publishes_partial(tmp_path: Path, isolated_db: Path) -> None:
    """单个 CSV 解析失败只隔离为 source error，正常单元仍可发布。"""
    _seed()
    ctx = _context(
        tmp_path,
        {
            "kpi/pod_metric_unit_15_0_202609180000.csv": _csv([_row()]),
            "kpi/pod_metric_unit_15_0_202609180100.csv": b"Namespace,Pod Name\nbroken,header",
        },
    )

    _prepare_state, result = _run(ctx)

    assert result.status == RuleStatus.ERROR
    assert result.metadata["source_error_count"] == 1
    assert result.metadata["metric_result_count"] == 1
    assert {"daily_health", "point_generation"}.isdisjoint(result.metadata)
    generation = ctx.data_dir / "kpi" / "generations" / result.metadata["generation_id"]
    snapshot.validate_generation(generation, task_id=TASK_ID)
    summary = json.loads((generation / "summary.json").read_text(encoding="utf-8"))
    assert summary["result_state"] == "partial"
    assert summary["state_reason"] == "partial_source_errors"
    assert summary["counts"]["metric_results_total"] == 1
    assert len(list((generation / "evidence").glob("*.json"))) == 1


def test_no_matching_file_returns_skip_without_publishing(tmp_path: Path, isolated_db: Path) -> None:
    """无匹配文件不得静默通过，必须返回 skip_reason 且不发布 current。"""
    _seed()
    ctx = _context(tmp_path, {"kpi/unrelated_metric_unit_15_0_202609180000.csv": b"Namespace\n"})
    prepare_state, result = _run(ctx)

    assert prepare_state == "REBUILT"
    assert result.status == RuleStatus.SKIP
    assert result.skip_reason
    assert not (ctx.data_dir / "kpi" / "current.json").exists()
    assert {"daily_health", "point_generation"}.isdisjoint(result.metadata)


def test_missing_config_snapshot_returns_skip(tmp_path: Path, isolated_db: Path) -> None:
    """prepare 缺失或无匹配源文件时，inspect 不能继续发布。"""
    del isolated_db
    ctx = RuleContext(task_id=TASK_ID, data_dir=tmp_path / "output" / TASK_ID, log=lambda *_args, **_kwargs: None)

    result = inspector.run(ctx)

    assert result.status == RuleStatus.SKIP
    assert result.skip_reason
    assert not (ctx.data_dir / "kpi" / "current.json").exists()
