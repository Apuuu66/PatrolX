"""KPI 10.0.0 判定器行为测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.models.kpi import (
    KpiMetric,
    KpiTaskSnapshot,
    KpiThreshold,
    KpiUnitFile,
    KpiUnitSnapshot,
    MetricStatus,
    TaskKpiStatus,
    ThresholdComparison,
)
from app.services.kpi.evaluator import evaluate_snapshot

FIXED_AT = datetime(2026, 12, 20, 23, 0, tzinfo=UTC)
SEEN_AT = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)


def _metric(
    metric_id: str,
    column: str,
    *,
    threshold: KpiThreshold | None = None,
    key: bool = False,
    ignored: bool = False,
    unit_id: str = "unit-1",
) -> KpiMetric:
    return KpiMetric(
        metric_id=metric_id,
        unit_id=unit_id,
        column_name=column,
        column_norm=column.casefold(),
        display_name=column,
        key=key,
        ignored=ignored,
        first_seen_at=SEEN_AT,
        last_seen_at=SEEN_AT,
        threshold=threshold,
    )


def _snapshot(
    units: list[tuple[str, str, list[KpiMetric], list[str]]],
    *,
    period_minutes: int = 15,
) -> KpiTaskSnapshot:
    snapshots = [
        KpiUnitSnapshot(
            unit_id=unit_id,
            unit_code=unit_code,
            revision=1,
            name_en=unit_code,
            period_minutes=period_minutes,
            files=files,
            metrics=metrics,
        )
        for unit_id, unit_code, metrics, files in units
    ]
    return KpiTaskSnapshot(
        schema_version="1",
        rule_version="10.0.0",
        task_id="task-evaluator-047",
        network_element_type="UMF",
        frozen_at=FIXED_AT,
        format_config_sha256="0" * 64,
        units=snapshots,
        files=[
            KpiUnitFile(path=path, outcome="matched", period_minutes=period_minutes)
            for _, _, _, files in units
            for path in files
        ],
    )


def _csv(rows: list[str], columns: str = "CPU Usage(%)") -> str:
    header = f"StarTime,EndTime,Period(Minute),Reliability,Cause,{columns}"
    return "\n".join([header, *rows]) + "\n"


def _row(
    start: datetime,
    cpu: str,
    *,
    reliability: str = "Reliable",
    cause: str = "",
    prefix: str = "",
) -> str:
    end = start + timedelta(minutes=15)
    object_prefix = f"{prefix}," if prefix else ""
    return f"{object_prefix}{start:%Y-%m-%d %H:%M:%S},{end:%Y-%m-%d %H:%M:%S},15,{reliability},{cause},{cpu}"


def test_evaluates_unit_metrics_without_objects_and_keeps_evidence(tmp_path: Path) -> None:
    """单元内全部行视为同一对象；指标结果直接挂单元并保留源文件证据。"""
    path = "kpi/unit.csv"
    (tmp_path / "kpi").mkdir()
    (tmp_path / path).write_text(
        _csv(
            [
                _row(datetime(2026, 12, 20, 23, 0), "80"),
                _row(datetime(2026, 12, 20, 23, 15), "92"),
                _row(datetime(2026, 12, 20, 23, 30), "96"),
            ]
        ),
        encoding="utf-8",
    )
    metric = _metric(
        "m-cpu",
        "CPU Usage(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90, fail_value=95, revision=3),
    )
    evaluation = evaluate_snapshot(_snapshot([("unit-1", "unit-a", [metric], [path])]), tmp_path)
    result, summary = evaluation.results[0], evaluation.summary

    assert result.unit_code == "unit-a"
    assert result.status is MetricStatus.FAIL
    assert result.window_start == "2026-12-20 23:00:00"
    assert result.window_end == "2026-12-20 23:30:00"
    assert result.sample_rows == 3
    assert result.period_count == 3
    assert result.judged_metrics == 1
    assert [item.metric_id for item in result.metrics] == [metric.metric_id]
    failed = result.metrics[0]
    assert failed.status is MetricStatus.FAIL
    assert failed.worst_value == 96.0
    assert failed.worst_time == "2026-12-20 23:30:00"
    assert failed.worst_sample is not None
    assert failed.worst_sample.path == path
    assert failed.worst_sample.start_time == "2026-12-20 23:30:00"
    assert failed.fail_periods == 1
    assert summary.rule_status is TaskKpiStatus.FAIL
    assert summary.fail_metrics == 1
    assert summary.alerts[0].unit_code == "unit-a"
    assert summary.alerts[0].metric_id == metric.metric_id
    assert summary.units[0].key_metrics == 0


def test_evaluates_below_threshold_single_value(tmp_path: Path) -> None:
    path = "kpi/call.csv"
    (tmp_path / "kpi").mkdir()
    (tmp_path / path).write_text(
        "StarTime,EndTime,Period(Minute),Reliability,Cause,Call Success Rate(%)\n"
        "2026-12-20 23:00:00,2026-12-20 23:15:00,15,Reliable,,88.00\n",
        encoding="utf-8",
    )
    metric = _metric(
        "m-call",
        "Call Success Rate(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.BELOW, warn_value=90),
    )
    evaluation = evaluate_snapshot(_snapshot([("unit-1", "call", [metric], [path])]), tmp_path)

    assert evaluation.results[0].status is MetricStatus.WARN
    assert evaluation.summary.warn_metrics == 1


def test_unreliable_not_judged_and_no_data_are_distinguished(tmp_path: Path) -> None:
    path = "kpi/status.csv"
    (tmp_path / "kpi").mkdir()
    (tmp_path / path).write_text(
        "StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%),Memory Usage(MB),Disk Usage(%)\n"
        "2026-12-20 23:00:00,2026-12-20 23:15:00,15,Unreliable,bad,,,95\n"
        "2026-12-20 23:15:00,2026-12-20 23:30:00,15,Reliable,,80,,\n",
        encoding="utf-8",
    )
    cpu = _metric(
        "m-cpu",
        "CPU Usage(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90),
    )
    memory = _metric("m-memory", "Memory Usage(MB)")
    disk = _metric(
        "m-disk",
        "Disk Usage(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90),
    )
    evaluation = evaluate_snapshot(_snapshot([("unit-1", "status", [cpu, memory, disk], [path])]), tmp_path)
    result = evaluation.results[0]
    statuses = {item.metric_id: item.status for item in result.metrics}

    assert result.unreliable_rows == 1
    assert result.unreliable_periods == 1
    assert result.invalid_time_rows == 0
    assert statuses["m-cpu"] is MetricStatus.PASS
    assert statuses["m-memory"] is MetricStatus.UNRELIABLE
    assert statuses["m-disk"] is MetricStatus.UNRELIABLE
    assert result.unreliable_causes[0].cause == "bad"


def test_key_metrics_count_active_ignored_metrics_are_excluded(tmp_path: Path) -> None:
    path = "kpi/key.csv"
    (tmp_path / "kpi").mkdir()
    (tmp_path / path).write_text(_csv([_row(datetime(2026, 12, 20, 23, 0), "80")]), encoding="utf-8")
    cpu = _metric(
        "m-cpu",
        "CPU Usage(%)",
        key=True,
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90),
    )
    ignored = _metric("m-ignored", "Ignored Metric(%)", key=True, ignored=True)
    evaluation = evaluate_snapshot(_snapshot([("unit-1", "key", [cpu, ignored], [path])]), tmp_path)
    result, summary_unit = evaluation.results[0], evaluation.summary.units[0]

    assert [item.metric_id for item in result.metrics] == ["m-cpu"]
    assert result.ignored_metrics == 1
    assert result.judged_metrics == 1
    assert summary_unit.key_metrics == 1
    assert summary_unit.ignored_metrics == 1


def test_window_selects_latest_two_days_not_all_history(tmp_path: Path) -> None:
    path = "kpi/window.csv"
    (tmp_path / "kpi").mkdir()
    old = datetime(2026, 12, 15, 23, 0)
    rows = [
        _row(old, "99"),
        *[_row(datetime(2026, 12, 20, 22, 0) + timedelta(minutes=15 * index), "80") for index in range(8)],
    ]
    (tmp_path / path).write_text(_csv(rows), encoding="utf-8")
    metric = _metric(
        "m-cpu",
        "CPU Usage(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90, fail_value=95),
    )
    evaluation = evaluate_snapshot(_snapshot([("unit-1", "window", [metric], [path])]), tmp_path)
    result, failed = evaluation.results[0], evaluation.results[0].metrics[0]

    assert result.window_start == "2026-12-20 22:00:00"
    assert result.window_end == "2026-12-20 23:45:00"
    assert result.sample_rows == 8
    assert failed.fail_periods == 0


def test_corrupt_selected_file_does_not_stop_other_units(tmp_path: Path) -> None:
    good = "kpi/good.csv"
    bad = "kpi/bad.csv"
    (tmp_path / "kpi").mkdir()
    (tmp_path / good).write_text(_csv([_row(datetime(2026, 12, 20, 23, 0), "80")]), encoding="utf-8")
    (tmp_path / bad).write_text("not csv", encoding="utf-8")
    good_metric = _metric(
        "m-good",
        "CPU Usage(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90),
    )
    bad_metric = _metric(
        "m-bad",
        "CPU Usage(%)",
        unit_id="unit-2",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90),
    )
    evaluation = evaluate_snapshot(
        _snapshot(
            [
                ("unit-1", "good-unit", [good_metric], [good]),
                ("unit-2", "bad-unit", [bad_metric], [bad]),
            ]
        ),
        tmp_path,
    )

    assert evaluation.results[0].status is MetricStatus.PASS
    assert evaluation.results[1].status is MetricStatus.UNRELIABLE
    assert evaluation.summary.rule_status is TaskKpiStatus.PASS
