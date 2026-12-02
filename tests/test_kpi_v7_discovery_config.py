"""T036：discovery 正常路径、冲突、未知指标与范围外 CSV 边界。"""

from __future__ import annotations

import builtins
import csv
import io
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.models.db import (
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    session_factory,
)
from app.services.kpi_v7 import discovery, parser
from app.services.kpi_v7.config_snapshot import RULE_VERSION, SCHEMA_VERSION

NOW = datetime(2026, 9, 18, tzinfo=UTC)
BASE_COLUMNS = (
    "Namespace",
    "Pod Name",
    "Container Name",
    "StarTime",
    "EndTime",
    "Period(Minute)",
    "Reliability",
    "Cause",
    "CPU Max Usage(%)",
)


def _csv(rows: list[list[object]], columns: tuple[str, ...]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return buffer.getvalue().encode()


def _parsed(rows: list[list[object]], columns: tuple[str, ...] = BASE_COLUMNS) -> parser.ParsedTask:
    file = parser.parse_csv_bytes(
        _csv(rows, columns),
        relative_path="kpi/pod_metric_unit_15_0_202609180000.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
    )
    return parser.parse_task_files([file])


def _snapshot() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "rule_version": RULE_VERSION,
        "measurement_units": [
            {
                "measurement_unit_id": "pod_metric_unit",
                "objects": [{"object_key": "ns/pod-a", "display_name": "Pod A"}],
                "metrics": [
                    {
                        "metric_definition_id": "metric-cpu",
                        "unit_code": "percent",
                        "additional_tags": [],
                    }
                ],
                "bindings": [
                    {
                        "object_key": "ns/pod-a",
                        "metric_definition_id": "metric-cpu",
                        "source_column": "CPU Max Usage(%)",
                        "source_path_patterns": [r"kpi/pod_metric_unit_15_0_\d{12}\.csv"],
                    }
                ],
                "baselines": [],
            },
            {
                "measurement_unit_id": "container_metric_unit",
                "objects": [],
                "metrics": [],
                "bindings": [],
                "baselines": [],
            },
            {
                "measurement_unit_id": "call_session_api_statistics",
                "objects": [],
                "metrics": [],
                "bindings": [],
                "baselines": [],
            },
        ],
    }


def _seed_confirmed_binding() -> None:
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="ns/pod-a",
                display_name="Pod A",
                source="preset",
                revision=2,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-cpu",
                measurement_unit_id="pod_metric_unit",
                object_key="ns/pod-a",
                metric_definition_id="metric-cpu",
                source_column="CPU Max Usage(%)",
                source_column_key="cpu_max_usage_percent",
                source_path_patterns=[r"kpi/pod_metric_unit_15_0_\d{12}\.csv"],
                state="confirmed",
                source="preset",
                revision=2,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()


def _discover(parsed: parser.ParsedTask, task_id: str = "task-discovery-config") -> discovery.DiscoveryResult:
    with session_factory() as session:
        result = discovery.discover_task_candidates(session, task_id=task_id, snapshot=_snapshot(), parsed=parsed)
        session.commit()
    return result


def test_normal_path_has_no_candidates_or_conflicts(isolated_db: Path) -> None:
    _seed_confirmed_binding()

    result = _discover(_parsed([["ns", "pod-a", "", "2026-09-18 09:00:00", "", 15, "Reliable", "", 70]]))

    assert result.objects_created == ()
    assert result.metrics_created == ()
    assert result.bindings_created == ()
    assert result.baselines_created == ()
    assert result.conflicts == ()
    with session_factory() as session:
        binding = session.get(KpiV7MeasurementBinding, "binding-cpu")
        assert binding is not None
        assert binding.state == "confirmed"
        assert binding.revision == 2


def test_unknown_metric_definition_is_created_before_candidate_binding(isolated_db: Path) -> None:
    columns = (*BASE_COLUMNS, "Custom Latency(ms)")
    parsed = _parsed(
        [["ns", "pod-a", "", "2026-09-18 09:00:00", "", 15, "Reliable", "", 70, 12]],
        columns=columns,
    )

    result = _discover(parsed)

    metric_id = discovery.metric_definition_id_for("Custom Latency(ms)")
    assert result.metrics_created == (metric_id,)
    assert len(result.bindings_created) == 1
    assert result.baselines_created == ()
    with session_factory() as session:
        metric = session.get(KpiV7MetricDefinition, metric_id)
        assert metric is not None
        assert metric.primary_behavior == "display_only"
        assert metric.lifecycle_state == "pending"
        binding = session.scalars(
            select(KpiV7MeasurementBinding).where(KpiV7MeasurementBinding.metric_definition_id == metric_id)
        ).one()
        assert binding.state == "candidate"
        assert binding.source == "discovered"
        assert binding.source_column == "Custom Latency(ms)"
        assert session.scalars(select(KpiV7Baseline)).all() == []


def test_unknown_measurement_unit_conflict_records_path_without_writes(isolated_db: Path) -> None:
    file = parser.ParsedCsvFile(
        relative_path="kpi/node_metric_unit_15_0_202609180000.csv",
        measurement_unit_id="node_metric_unit",
        period_minutes=15,
        volume=0,
        columns=(),
    )
    parsed = parser.ParsedTask(files=(file,), rows=(), window=None, source_errors=())

    result = _discover(parsed)

    assert [(conflict.reason, conflict.relative_path) for conflict in result.conflicts] == [
        ("unknown_measurement_unit", "kpi/node_metric_unit_15_0_202609180000.csv")
    ]
    assert result.objects_created == ()
    assert result.metrics_created == ()
    assert result.bindings_created == ()
    assert result.baselines_created == ()
    with session_factory() as session:
        bindings = session.scalars(select(KpiV7MeasurementBinding)).all()
        assert all(binding.source == "system" for binding in bindings)
        assert len(bindings) == 32
        metrics = session.scalars(select(KpiV7MetricDefinition)).all()
        assert all(metric.source == "system" for metric in metrics)
        assert len(metrics) == 32


def test_out_of_scope_csv_is_rejected_without_writes(isolated_db: Path) -> None:
    file = parser.ParsedCsvFile(
        relative_path="kpi/pod_metric_unit_15_1_202609180000.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
        volume=1,
        columns=BASE_COLUMNS,
    )
    parsed = parser.ParsedTask(files=(file,), rows=(), window=None, source_errors=())

    result = _discover(parsed)

    assert [(conflict.reason, conflict.relative_path) for conflict in result.conflicts] == [
        ("out_of_scope_csv", "kpi/pod_metric_unit_15_1_202609180000.csv")
    ]
    assert result.objects_created == ()
    assert result.metrics_created == ()
    assert result.bindings_created == ()
    assert result.baselines_created == ()


def test_discovery_never_opens_task_files(isolated_db: Path, monkeypatch) -> None:
    _seed_confirmed_binding()
    parsed = _parsed([["ns", "pod-a", "", "2026-09-18 09:00:00", "", 15, "Reliable", "", 70]])

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("discovery 只能消费 ParsedTask，不得读取任务文件")

    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(builtins, "open", forbidden)

    result = _discover(parsed)
    assert result.conflicts == ()
