"""KPI v7 限域发现与候选登记测试。"""

from __future__ import annotations

import csv
import io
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
    "CPU Avg Usage(%)",
    "Success Rate(%)",
    "Failure Count",
    "Physical Memory Usage(%)",
    "Session Count",
)


def _csv(rows: list[list[object]], columns: tuple[str, ...] = BASE_COLUMNS) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return buffer.getvalue().encode()


def _row(pod: str = "pod-a", *, unit: str = "pod_metric_unit", period: int = 15) -> list[object]:
    return ["ns", pod, "", "2026-09-18 09:00:00", "", period, "Reliable", "", 70, 60, 99, 2, 40, 3]


def _parsed(
    rows: list[list[object]],
    *,
    unit: str = "pod_metric_unit",
    period: int = 15,
    columns: tuple[str, ...] = BASE_COLUMNS,
    vendor: bool = False,
) -> parser.ParsedTask:
    file = parser.parse_csv_bytes(
        _csv(rows, columns),
        relative_path=(
            f"kpi/ne331_{unit.capitalize()}_{period}_0_202609180000.csv"
            if vendor
            else f"kpi/{unit}_{period}_0_202609180000.csv"
        ),
        measurement_unit_id=unit,
        period_minutes=period,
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
    from datetime import UTC, datetime

    now = datetime(2026, 9, 18, tzinfo=UTC)
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="ns/pod-a",
                display_name="Pod A",
                source="preset",
                revision=2,
                created_at=now,
                updated_at=now,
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
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def test_discovery_registers_unknown_object_metric_and_cpu_no_baseline(isolated_db: Path) -> None:
    _seed_confirmed_binding()
    with session_factory() as session:
        result = discovery.discover_task_candidates(
            session,
            task_id="task-discovery-1",
            snapshot=_snapshot(),
            parsed=_parsed([_row()]),
        )
        session.commit()

    assert result.objects_created == ()
    # CPU Max 已有 confirmed 绑定，不得覆盖；CPU Avg 是新 CPU 身份。
    cpu_avg_id = discovery.metric_definition_id_for("CPU Avg Usage(%)")
    assert cpu_avg_id in result.metrics_created
    assert len(result.bindings_created) == 5
    assert len(result.baselines_created) == 1

    with session_factory() as session:
        confirmed = session.scalars(
            select(KpiV7MeasurementBinding).where(KpiV7MeasurementBinding.binding_id == "binding-cpu")
        ).one()
        assert confirmed.state == "confirmed"
        assert confirmed.revision == 2
        avg_metric = session.get(KpiV7MetricDefinition, cpu_avg_id)
        assert avg_metric is not None
        assert avg_metric.primary_behavior == "cpu_guard"
        assert avg_metric.lifecycle_state == "pending"
        baseline = session.scalars(select(KpiV7Baseline).where(KpiV7Baseline.metric_definition_id == cpu_avg_id)).one()
        assert baseline.state == "no_baseline"
        assert baseline.baseline_value is None
        obj = session.get(KpiV7MeasurementObject, {"measurement_unit_id": "pod_metric_unit", "object_key": "ns/pod-a"})
        assert obj is not None


def test_discovery_does_not_overwrite_confirmed_binding(isolated_db: Path) -> None:
    _seed_confirmed_binding()
    with session_factory() as session:
        first = discovery.discover_task_candidates(
            session,
            task_id="task-discovery-2",
            snapshot=_snapshot(),
            parsed=_parsed([_row()]),
        )
        session.commit()
    with session_factory() as session:
        second = discovery.discover_task_candidates(
            session,
            task_id="task-discovery-2",
            snapshot=_snapshot(),
            parsed=_parsed([_row()]),
        )
        session.commit()
    assert first.objects_created == ()
    assert second.objects_created == ()
    assert second.bindings_created == ()
    with session_factory() as session:
        confirmed = session.scalars(
            select(KpiV7MeasurementBinding).where(
                KpiV7MeasurementBinding.state == "confirmed",
                KpiV7MeasurementBinding.object_key == "ns/pod-a",
                KpiV7MeasurementBinding.metric_definition_id == "metric-cpu",
            )
        ).all()
        assert len(confirmed) == 1
        assert confirmed[0].source == "preset"


def test_unknown_measurement_unit_is_conflict_without_writes(isolated_db: Path) -> None:
    with session_factory() as session:
        result = discovery.discover_task_candidates(
            session,
            task_id="task-discovery-3",
            snapshot=_snapshot(),
            parsed=_parsed([_row(unit="node_metric_unit")], unit="node_metric_unit"),
        )
        session.commit()
    assert [conflict.reason for conflict in result.conflicts] == ["unknown_measurement_unit"]
    assert result.objects_created == ()
    assert result.metrics_created == ()
    assert result.bindings_created == ()
    assert result.baselines_created == ()


def test_discovery_accepts_vendor_prefixed_selected_csv(isolated_db: Path) -> None:
    _seed_confirmed_binding()
    with session_factory() as session:
        result = discovery.discover_task_candidates(
            session,
            task_id="task-discovery-vendor",
            snapshot=_snapshot(),
            parsed=_parsed([_row()], vendor=True),
        )
        session.commit()
    assert result.conflicts == ()
    assert result.objects_created == ()


def test_discovery_ignores_columns_without_values_and_empty_files(isolated_db: Path) -> None:
    columns = BASE_COLUMNS
    row = ["ns", "pod-empty", "", "2026-09-18 09:00:00", "", 15, "Reliable", ""] + [None] * 6
    with session_factory() as session:
        result = discovery.discover_task_candidates(
            session,
            task_id="task-discovery-4",
            snapshot=_snapshot(),
            parsed=_parsed([row], columns=columns),
        )
        session.commit()
    assert result.objects_created == ("pod_metric_unit/ns/pod-empty",)
    assert result.bindings_created == ()
