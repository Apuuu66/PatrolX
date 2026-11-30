"""KPI v7 五类主行为判定测试。"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime

from app.models.kpi_v7 import (
    KpiBaselineStatusV7,
    KpiPrimaryBehaviorV7,
    KpiResultStatusV7,
    KpiTagRefV7,
    KpiUnitCodeV7,
)
from app.services.kpi_v7 import evaluator, parser
from app.services.kpi_v7.selector import SourceFileError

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


def _row(
    *,
    pod: str = "pod-a",
    start: str = "2026-09-18 09:00:00",
    cpu: object = 50,
    memory: object = 40,
    success: object = 100,
    failure: object = 0,
    reliability: str = "Reliable",
    cause: str = "",
) -> list[object]:
    return ["default", pod, "", start, "", 15, reliability, cause, cpu, memory, success, failure, 1]


def _task(rows: list[list[object]]) -> parser.ParsedTask:
    file = parser.parse_csv_bytes(
        _csv(rows),
        relative_path="kpi/pod_metric_unit_15_0_20260918.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
    )
    return parser.parse_task_files([file])


def _evaluate(task: parser.ParsedTask, **overrides):
    params = {
        "measurement_unit_id": "pod_metric_unit",
        "object_key": "default/pod-a",
        "display_name": "pod-a",
        "metric_definition_id": "cpu",
        "metric_id": "cpu_max",
        "name_zh": "CPU 最大使用率",
        "name_en": "CPU Max Usage",
        "unit_code": KpiUnitCodeV7.PERCENT,
        "display_unit": "%",
        "source_column": "CPU Max Usage(%)",
        "primary_behavior": KpiPrimaryBehaviorV7.CPU_GUARD,
    }
    params.update(overrides)
    return evaluator.evaluate_metric(task, **params)


def _three_day_rows() -> list[list[object]]:
    return [
        _row(start="2026-09-16 09:00:00", cpu=10),
        _row(start="2026-09-17 09:00:00", cpu=20),
        _row(start="2026-09-18 09:00:00", cpu=80),
    ]


def test_cpu_above_baseline_requires_attention() -> None:
    result = _evaluate(_task(_three_day_rows()), baseline_value=70.0, baseline_frozen_at="2026-09-01T00:00:00Z")
    assert result.status == KpiResultStatusV7.ATTENTION
    assert result.status_reason == "cpu_above_baseline"
    assert result.baseline.status == KpiBaselineStatusV7.CONFIGURED
    assert result.baseline.value == 70.0
    assert result.today.value == 80.0
    assert result.today.point_count == 1
    assert [(point.date, point.value) for point in result.trend] == [
        ("2026-09-16", 10.0),
        ("2026-09-17", 20.0),
        ("2026-09-18", 80.0),
    ]
    assert "80.000" in (result.status_detail or "")


def test_cpu_equal_or_below_baseline_is_normal() -> None:
    equal = _evaluate(_task([_row(cpu=70)]), baseline_value=70.0)
    below = _evaluate(_task([_row(cpu=69.9)]), baseline_value=70.0)
    assert equal.status == KpiResultStatusV7.NORMAL
    assert equal.status_reason is None
    assert below.status == KpiResultStatusV7.NORMAL


def test_cpu_without_baseline_is_no_baseline() -> None:
    result = _evaluate(_task([_row(cpu=80)]))
    assert result.status == KpiResultStatusV7.NO_BASELINE
    assert result.status_reason == "no_baseline"
    assert result.baseline.status == KpiBaselineStatusV7.MISSING


def test_success_rate_and_failure_count_thresholds() -> None:
    below = _evaluate(
        _task([_row(success=99.9)]),
        source_column="Success Rate(%)",
        primary_behavior=KpiPrimaryBehaviorV7.SUCCESS_RATE,
    )
    exact = _evaluate(
        _task([_row(success=100)]),
        source_column="Success Rate(%)",
        primary_behavior=KpiPrimaryBehaviorV7.SUCCESS_RATE,
    )
    failures = _evaluate(
        _task([_row(failure=2)]),
        source_column="Failure Count",
        primary_behavior=KpiPrimaryBehaviorV7.FAILURE_COUNT,
        unit_code=KpiUnitCodeV7.COUNT,
    )
    no_failure = _evaluate(
        _task([_row(failure=0)]),
        source_column="Failure Count",
        primary_behavior=KpiPrimaryBehaviorV7.FAILURE_COUNT,
        unit_code=KpiUnitCodeV7.COUNT,
    )
    assert (below.status, below.status_reason) == (KpiResultStatusV7.ATTENTION, "success_rate_below_100")
    assert (exact.status, exact.status_reason) == (KpiResultStatusV7.NORMAL, None)
    assert (failures.status, failures.status_reason) == (KpiResultStatusV7.ATTENTION, "failure_count_positive")
    assert failures.today.value == 2.0
    assert (no_failure.status, no_failure.status_reason) == (KpiResultStatusV7.NORMAL, None)


def test_memory_is_observe_and_never_needs_attention() -> None:
    result = _evaluate(
        _task([_row(memory=91.5)]),
        source_column="Physical Memory Usage(%)",
        primary_behavior=KpiPrimaryBehaviorV7.MEMORY_GUARD,
    )
    assert result.status == KpiResultStatusV7.OBSERVE
    assert result.status_reason == "memory_trend_display_only"
    assert result.baseline.status == KpiBaselineStatusV7.NOT_APPLICABLE
    assert evaluator.TaskEvaluation(results=(result,)).needs_attention == ()


def test_display_only_is_normal_and_never_needs_attention() -> None:
    result = _evaluate(
        _task([_row(success=12.5)]),
        source_column="Session Count",
        primary_behavior=KpiPrimaryBehaviorV7.DISPLAY_ONLY,
    )
    assert result.status == KpiResultStatusV7.NORMAL
    assert result.status_reason == "display_only"
    assert evaluator.TaskEvaluation(results=(result,)).needs_attention == ()


def test_no_window_and_no_effective_points_are_unjudgeable() -> None:
    no_window = _evaluate(_task([_row(start="not-a-valid-time")]))
    assert no_window.status == KpiResultStatusV7.UNJUDGEABLE
    assert no_window.status_reason == "no_valid_start_time"
    assert no_window.data_quality.invalid_time_count == 1

    no_points = _evaluate(
        _task(
            [
                _row(pod="pod-a", start="2026-09-18 09:00:00", cpu=1),
                _row(pod="pod-b", start="2026-09-18 10:00:00", reliability="Unreliable", cpu=2),
            ]
        ),
        object_key="default/pod-b",
    )
    assert no_points.status == KpiResultStatusV7.UNJUDGEABLE
    assert no_points.status_reason == "no_effective_points"


def test_file_parse_error_and_invalid_values_are_data_error() -> None:
    file = parser.ParsedCsvFile(
        relative_path="kpi/pod_metric_unit_15_0_bad.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
        volume=0,
        columns=(),
        error=SourceFileError(relative_path="kpi/pod_metric_unit_15_0_bad.csv", reason="file_parse_error"),
    )
    broken = parser.parse_task_files([file])
    file_error = _evaluate(broken)
    assert file_error.status == KpiResultStatusV7.DATA_ERROR
    assert file_error.status_reason == "file_parse_error"

    invalid = _evaluate(_task([_row(cpu="not-a-number")]))
    assert invalid.status == KpiResultStatusV7.DATA_ERROR
    assert invalid.status_reason == "invalid_metric_value"
    assert invalid.data_quality.invalid_value_count == 1
    assert invalid.data_quality.effective_point_count == 0


def test_data_quality_counts_and_non_effective_rows_excluded() -> None:
    task = _task(
        [
            _row(cpu=80),
            _row(start="2026-09-18 10:00:00", reliability="Unreliable", cpu=99),
            _row(start="2026-09-18 11:00:00", cause="SensorFault", cpu=99),
            _row(start="2026-09-18 12:00:00", cpu=None),
        ]
    )
    result = _evaluate(task, baseline_value=70.0)
    assert result.data_quality.input_point_count == 4
    assert result.data_quality.effective_point_count == 1
    assert result.data_quality.not_reliable_count == 1
    assert result.data_quality.nonempty_cause_count == 1
    assert result.data_quality.invalid_value_count == 1
    assert result.today.value == 80.0
    assert result.status == KpiResultStatusV7.ATTENTION


def test_evaluate_snapshot_uses_confirmed_bindings_and_frozen_order() -> None:
    task = _task(_three_day_rows())
    snapshot = {
        "measurement_units": [
            {
                "measurement_unit_id": "pod_metric_unit",
                "inspection_enabled": True,
                "objects": [{"object_key": "default/pod-a", "display_name": "工作负载 A"}],
                "metrics": [
                    {
                        "metric_definition_id": "cpu",
                        "metric_id": "cpu_max",
                        "name_zh": "CPU 最大使用率",
                        "name_en": "CPU Max Usage",
                        "unit_code": "percent",
                        "display_unit": "%",
                        "primary_behavior": "cpu_guard",
                        "additional_tags": [
                            {"tag_id": "tag-1", "code": "team_focus", "name": "团队重点", "color": "#FF0000"}
                        ],
                    },
                    {
                        "metric_definition_id": "mem",
                        "metric_id": "mem_usage",
                        "name_zh": "内存使用率",
                        "name_en": "Memory Usage",
                        "unit_code": "percent",
                        "display_unit": "%",
                        "primary_behavior": "memory_guard",
                        "additional_tags": [],
                    },
                ],
                "bindings": [
                    {
                        "object_key": "default/pod-a",
                        "metric_definition_id": "cpu",
                        "source_column": "CPU Max Usage(%)",
                    },
                    {
                        "object_key": "default/pod-a",
                        "metric_definition_id": "mem",
                        "source_column": "Physical Memory Usage(%)",
                    },
                ],
                "baselines": [
                    {
                        "object_key": "default/pod-a",
                        "metric_definition_id": "cpu",
                        "state": "active",
                        "value": 70.0,
                        "frozen_at": "2026-09-01T00:00:00Z",
                    }
                ],
            },
            {
                "measurement_unit_id": "container_metric_unit",
                "inspection_enabled": False,
                "objects": [],
                "metrics": [],
                "bindings": [],
                "baselines": [],
            },
        ]
    }
    evaluation = evaluator.evaluate_snapshot(snapshot, task)
    assert [item.metric_definition_id for item in evaluation.results] == ["cpu", "mem"]
    cpu = evaluation.results[0]
    assert cpu.status == KpiResultStatusV7.ATTENTION
    assert cpu.is_team_focus is True
    assert cpu.additional_tags == (KpiTagRefV7(tag_id="tag-1", code="team_focus", name="团队重点", color="#FF0000"),)
    assert cpu.object_display_name == "工作负载 A"
    assert [item.metric_definition_id for item in evaluation.needs_attention] == ["cpu"]
    assert evaluation.rule_version == "7.0.0"


def test_window_boundary_is_three_local_days() -> None:
    task = _task([_row(start="2026-09-16 00:00:00", cpu=1)])
    assert task.window is not None
    assert task.window.anchor_date.isoformat() == "2026-09-16"
    assert task.window.start_at_utc == datetime(2026, 9, 13, 16, 0, tzinfo=UTC)
    assert task.window.end_at_utc == datetime(2026, 9, 16, 16, 0, tzinfo=UTC)
    result = _evaluate(task, baseline_value=0.0)
    assert result.today.date == "2026-09-16"
    assert result.today.value == 1.0
