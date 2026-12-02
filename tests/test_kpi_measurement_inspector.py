"""KPI v8 测量巡检接线测试。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.inspectors.kpi.measurement import inspector
from app.models.db import session_factory
from app.models.schemas import RuleStatus
from app.services.executor import RuleContext
from app.services.kpi_v8.presets import ensure_kpi_v8_presets
from app.services.kpi_v8.repository import upsert_resource
from app.services.kpi_v8.results import KpiResultService
from app.services.scanning.catalog import CatalogEntry, TaskFileCatalog

TASK_ID = "task_20260918_001"
NOW = datetime(2026, 9, 18, 9, 59, 58, tzinfo=UTC)
COLUMNS = (
    "Pod Metric Unit",
    "Namespace",
    "Pod Name",
    "StarTime",
    "EndTime",
    "Period(Minute)",
    "Reliability",
    "Cause",
    "Call Success Rate(%)",
    "Call Failure Count",
)


def _csv(rows: list[list[object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return buffer.getvalue().encode()


def _row(*, start: str = "2026-09-18 09:00:00", values: str = "99.95,1") -> list[object]:
    success, failure = values.split(",")
    return ["Pod Metric Unit", "default", "pod-a", start, "", 15, "Reliable", "", success, failure]


def _seed_metric_resources() -> None:
    with session_factory() as session:
        upsert_resource(
            session,
            resource_id="ME_1001",
            resource_type="ME",
            resource_code="1001",
            name_zh="呼叫成功率",
            name_en="Call Success Rate",
            semantic_key="call_success_rate",
            source="preset",
            created_at=NOW,
            updated_at=NOW,
            uom_code="%",
        )
        upsert_resource(
            session,
            resource_id="ME_1002",
            resource_type="ME",
            resource_code="1002",
            name_zh="呼叫失败数",
            name_en="Call Failure Count",
            semantic_key="call_failure_count",
            source="preset",
            created_at=NOW,
            updated_at=NOW,
            uom_code="次",
        )
        session.commit()


def _catalog(data_dir: Path, files: dict[str, bytes]) -> TaskFileCatalog:
    root = data_dir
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
    data_dir = tmp_path / "output" / TASK_ID
    ctx = RuleContext(task_id=TASK_ID, data_dir=data_dir, log=lambda *_args, **_kwargs: None)
    ctx.catalog = _catalog(data_dir, files) if catalog else None
    ctx.files = [Path(relative) for relative in sorted(files)]
    return ctx


def _run(ctx: RuleContext) -> tuple[str | None, Any]:
    prepare = inspector.prepare
    assert prepare is not None
    prepare_state = prepare.run(ctx)
    return prepare_state, inspector.run(ctx)


def _snapshot_payload(ctx: RuleContext) -> dict[str, Any]:
    return json.loads((ctx.data_dir / "kpi_v8" / "snapshot.json").read_text(encoding="utf-8"))


def test_inspector_publishes_v8_snapshot_results_and_evidence(tmp_path: Path, isolated_db: Path) -> None:
    """正常 CSV 应发布 v8 快照、结果、摘要和逐指标证据。"""
    del isolated_db
    ensure_kpi_v8_presets(session_factory().bind)
    _seed_metric_resources()
    ctx = _context(
        tmp_path,
        {"kpi/pod_metric_unit_15_0_202609180000.csv": _csv([_row()])},
    )

    prepare_state, result = _run(ctx)

    assert prepare_state == "REBUILT"
    assert result.status == RuleStatus.PASS
    assert result.code == inspector.code
    assert inspector.rule_version == "8.0.1"
    assert "KPI v8" in result.summary
    assert result.metadata["metric_result_count"] == 2
    assert result.metadata["needs_attention_count"] == 0

    snapshot = _snapshot_payload(ctx)
    assert snapshot["config_version"]
    assert snapshot["evaluation_config"]["volume_merge_strategy"] == "volume_0"
    unit = next(item for item in snapshot["units"] if item["unit_id"] == "MU_POD_METRIC_UNIT")
    assert {item["source_column_key"] for item in unit["columns"]} == {"call_success_rate", "call_failure_count"}

    result_path = ctx.data_dir / "kpi_v8" / "results" / "MU_POD_METRIC_UNIT.json"
    assert result_path.is_file()
    result_payload = json.loads(result_path.read_text(encoding="utf-8"))
    assert result_payload["schema_version"] == "patrolx.kpi.result.v8/1"
    assert result_payload["unit_id"] == "MU_POD_METRIC_UNIT"
    assert len(result_payload["metrics"]) == 2

    summary_path = ctx.data_dir / "kpi_v8" / "summary.json"
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["counts"]["metric_results_total"] == 2
    assert summary["counts"]["needs_attention_total"] == 0
    assert next(item for item in summary["units"] if item["unit_id"] == "MU_POD_METRIC_UNIT")["metrics_total"] == 2

    evidence_files = list((ctx.data_dir / "kpi_v8" / "evidence").rglob("*.json"))
    assert len(evidence_files) == 2
    metric = next(item for item in result_payload["metrics"] if item["source_column_key"] == "call_success_rate")
    evidence_path = (
        ctx.data_dir
        / "kpi_v8"
        / "evidence"
        / "MU_POD_METRIC_UNIT"
        / "call_success_rate"
        / f"{quote(metric['object_key'], safe='')}.json"
    )
    assert evidence_path.is_file()
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["points"][0]["included_in_calculation"] is True
    service = KpiResultService()
    service_evidence = service.get_evidence(
        TASK_ID,
        "MU_POD_METRIC_UNIT",
        "call_success_rate",
        metric["object_key"],
        output_root=ctx.data_dir.parent,
    )
    assert service_evidence.task_id == TASK_ID
    assert len(service_evidence.points) > 0
    assert service_evidence.points[0].value == 99.95


def test_threshold_failure_and_bad_csv_are_isolated(tmp_path: Path, isolated_db: Path) -> None:
    """阈值告警进入需处理；单个坏 CSV 记为格式错误且不中断正常指标。"""
    del isolated_db
    ensure_kpi_v8_presets(session_factory().bind)
    _seed_metric_resources()
    ctx = _context(
        tmp_path,
        {
            "kpi/pod_metric_unit_15_0_202609180000.csv": _csv(
                [
                    _row(start="2026-09-18 09:00:00", values="99.95,11"),
                    _row(start="2026-09-18 09:15:00", values="99.95,11"),
                    _row(start="2026-09-18 09:30:00", values="99.95,11"),
                ]
            ),
            "kpi/pod_metric_unit_15_0_202609180100.csv": b"Namespace,Pod Name\nbroken,header",
        },
    )

    _prepare_state, result = _run(ctx)

    assert result.status == RuleStatus.ERROR
    assert result.metadata["source_error_count"] == 1
    assert result.metadata["metric_result_count"] == 2
    assert result.metadata["needs_attention_count"] == 1
    summary = json.loads((ctx.data_dir / "kpi_v8" / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "partial"
    assert summary["state_reason"] == "source_errors"
    assert summary["counts"]["needs_attention_total"] == 1


def test_unrecognized_unit_is_skipped_but_pending_is_visible(tmp_path: Path, isolated_db: Path) -> None:
    """未识别单元不能静默通过；任务快照保留待处理，规则返回 skip。"""
    del isolated_db
    ensure_kpi_v8_presets(session_factory().bind)
    ctx = _context(
        tmp_path,
        {"kpi/unrelated_metric_unit_15_0_202609180000.csv": _csv([_row()])},
    )

    prepare_state, result = _run(ctx)

    assert prepare_state == "REBUILT"
    assert result.status == RuleStatus.SKIP
    assert result.skip_reason == "no_recognized_unit"
    snapshot = _snapshot_payload(ctx)
    assert any(item["kind"] == "unrecognized_unit" for item in snapshot["pending"])


def test_missing_snapshot_returns_skip(tmp_path: Path, isolated_db: Path) -> None:
    """prepare 缺失时 inspect 不能继续评估。"""
    del isolated_db
    ctx = RuleContext(task_id=TASK_ID, data_dir=tmp_path / "output" / TASK_ID, log=lambda *_args, **_kwargs: None)

    result = inspector.run(ctx)

    assert result.status == RuleStatus.SKIP
    assert result.skip_reason
    assert not (ctx.data_dir / "kpi_v8" / "summary.json").exists()
