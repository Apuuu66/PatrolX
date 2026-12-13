"""KPI 判定器单元测试：只验证结果状态、聚合与证据契约。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from app.models.kpi import (
    KpiMetric,
    KpiTaskSnapshot,
    KpiThreshold,
    KpiUnitFile,
    KpiUnitSnapshot,
    MetricStatus,
    ThresholdComparison,
)
from app.services.kpi.evaluator import evaluate_snapshot

FIXED_AT = datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC)
SEEN_AT = datetime(2026, 12, 14, 8, 0, 0, tzinfo=UTC)


def _metric(unit_id: str, column: str, threshold: KpiThreshold | None = None) -> KpiMetric:
    return KpiMetric(
        metric_id=f"m-{unit_id}-{column}",
        unit_id=unit_id,
        column_name=column,
        column_norm=column.casefold(),
        display_name=column,
        first_seen_at=SEEN_AT,
        last_seen_at=SEEN_AT,
        threshold=threshold,
    )


def _snapshot(metrics: list[KpiMetric], file_name: str = "kpi/unit_15_0_202612140900.csv") -> KpiTaskSnapshot:
    unit = KpiUnitSnapshot(
        unit_id="u1",
        unit_code="unit",
        revision=2,
        name_en="Unit",
        period_minutes=15,
        files=[file_name],
        metrics=metrics,
        registered_new_metric_count=len(metrics),
    )
    return KpiTaskSnapshot(
        schema_version="1",
        rule_version="9.0.0",
        task_id="task-evaluator",
        network_element_type="UMF",
        frozen_at=FIXED_AT,
        format_config_sha256="0" * 64,
        units=[unit],
        files=[KpiUnitFile(path=file_name, outcome="matched", period_minutes=15, fragment=0)],
    )


def test_evaluates_above_thresholds_by_object_and_worst_sample(tmp_path: Path) -> None:
    """逐采样判定方向与对象聚合；失败证据可追溯到文件、时间、数值和阈值。"""
    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi" / "unit_15_0_202612140900.csv").write_text(
        "\n".join(
            [
                "NE Type:UMF",
                "Measurement Unit Name:Unit",
                "Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)",
                "pod-pass,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,70.00",
                "pod-warn,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,92.00",
                "pod-fail,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,96.00",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    metric = _metric(
        "u1",
        "CPU Usage(%)",
        KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90, fail_value=95, revision=3),
    )
    evaluation = evaluate_snapshot(_snapshot([metric]), tmp_path)
    unit_result, summary = evaluation.results[0], evaluation.summary

    assert unit_result.status is MetricStatus.FAIL
    assert [(obj.object_key, obj.dimensions, obj.status) for obj in unit_result.objects] == [
        ("pod-fail", ["pod-fail"], MetricStatus.FAIL),
        ("pod-pass", ["pod-pass"], MetricStatus.PASS),
        ("pod-warn", ["pod-warn"], MetricStatus.WARN),
    ]
    assert unit_result.unreliable_rows == 0
    assert summary.rule_status.value == "fail"
    assert [unit.status for unit in summary.units] == [MetricStatus.FAIL]
    assert [unit.fail_objects for unit in summary.units] == [1]
    assert [unit.warn_objects for unit in summary.units] == [1]
    assert [unit.judged_metrics for unit in summary.units] == [1]
    assert [unit.new_metrics for unit in summary.units] == [1]

    failed_metric = next(item for item in unit_result.objects[0].metrics if item.metric_id == metric.metric_id)
    assert failed_metric.status is MetricStatus.FAIL
    assert failed_metric.worst_value == 96.0
    assert failed_metric.worst_sample is not None
    assert failed_metric.worst_sample.path == "kpi/unit_15_0_202612140900.csv"
    assert failed_metric.worst_sample.start_time == "2026-12-14 09:00:00"
    assert failed_metric.worst_sample.value == 96.0
    assert failed_metric.worst_sample.threshold.fail_value == 95.0


def test_evaluates_single_below_threshold(tmp_path: Path) -> None:
    """只配置告警阈值时也必须能产生告警。"""
    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi" / "unit_15_0_202612140900.csv").write_text(
        "Service,StarTime,EndTime,Period(Minute),Reliability,Cause,Call Success Rate(%)\n"
        "service-a,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,88.00\n"
        "service-b,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,95.00\n",
        encoding="utf-8",
    )
    metric = _metric(
        "u1",
        "Call Success Rate(%)",
        KpiThreshold(comparison=ThresholdComparison.BELOW, warn_value=90, revision=1),
    )
    evaluation = evaluate_snapshot(_snapshot([metric]), tmp_path)
    unit_result = evaluation.results[0]

    assert unit_result.status is MetricStatus.WARN
    assert [obj.status for obj in unit_result.objects] == [MetricStatus.WARN, MetricStatus.PASS]


def test_unreliable_not_judged_and_no_data_are_distinguished(tmp_path: Path) -> None:
    """不可靠保留为 unreliable，无阈值是 not_judged，真的没有数据才是 no_data。"""
    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi" / "unit_15_0_202612140900.csv").write_text(
        "Object,StarTime,EndTime,Period(Minute),Reliability,Cause,"
        "Bad Rate(%),Display Rate(%),Absent Rate(%),Only Unreliable Rate(%)\n"
        "obj-a,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Unreliable,timeout,,80.00,,\n"
        "obj-b,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,10.00,90.00,,\n",
        encoding="utf-8",
    )
    metrics = [
        _metric("u1", "Bad Rate(%)", KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=0)),
        _metric("u1", "Display Rate(%)"),
        _metric("u1", "Absent Rate(%)"),
        _metric("u1", "Only Unreliable Rate(%)", KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=0)),
    ]
    evaluation = evaluate_snapshot(_snapshot(metrics), tmp_path)
    unit_result = evaluation.results[0]
    assert unit_result.status is MetricStatus.WARN
    assert unit_result.unreliable_rows == 1
    assert unit_result.objects[0].status is MetricStatus.UNRELIABLE
    assert all(item.status is MetricStatus.UNRELIABLE for item in unit_result.objects[0].metrics)
    statuses = {item.column_name: item.status for item in unit_result.objects[1].metrics}
    assert statuses == {
        "Bad Rate(%)": MetricStatus.WARN,
        "Display Rate(%)": MetricStatus.NOT_JUDGED,
        "Absent Rate(%)": MetricStatus.NO_DATA,
        "Only Unreliable Rate(%)": MetricStatus.NO_DATA,
    }


def test_empty_object_dimensions_become_all_and_files_are_atomic(tmp_path: Path) -> None:
    """对象维度值全空时使用 __all__；先写单元结果，最后写 summary。"""
    (tmp_path / "kpi").mkdir()
    path = tmp_path / "kpi" / "unit_15_0_202612140900.csv"
    path.write_text(
        "NE Type:UMF\n"
        "Measurement Unit Name:Unit\n"
        "Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        ",2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,71.00\n",
        encoding="utf-8",
    )
    metric = _metric("u1", "CPU Usage(%)", KpiThreshold(comparison=ThresholdComparison.ABOVE, fail_value=70))
    evaluation = evaluate_snapshot(_snapshot([metric]), tmp_path)
    unit_result = evaluation.results[0]

    assert [obj.object_key for obj in unit_result.objects] == ["__all__"]
    assert unit_result.objects[0].dimensions == []
    assert (tmp_path / "kpi/results/unit.json").is_file()
    assert (tmp_path / "kpi/summary.json").is_file()
    persisted = json.loads((tmp_path / "kpi/results/unit.json").read_text(encoding="utf-8"))
    assert persisted["objects"][0]["status"] == "fail"


def test_corrupt_selected_file_does_not_stop_other_units(tmp_path: Path) -> None:
    """单文件解析失败只让对应单元缺失，不中断任务。"""
    first = "kpi/first_15_0_202612140900.csv"
    second = "kpi/second_15_0_202612140900.csv"
    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi" / "first_15_0_202612140900.csv").write_bytes(b"\xff\xfe\x00broken")
    (tmp_path / "kpi" / "second_15_0_202612140900.csv").write_text(
        "Object,StarTime,EndTime,Period(Minute),Reliability,Cause,Value\n"
        "ok,2026-12-14 09:00:00,2026-12-14 09:15:00,15,Reliable,,10.00\n",
        encoding="utf-8",
    )

    def snap(unit_id: str, unit_code: str, path: str) -> KpiTaskSnapshot:
        metric = _metric(
            unit_id,
            "Value",
            KpiThreshold(comparison=ThresholdComparison.ABOVE, fail_value=0),
        )
        return _snapshot([metric], path).model_copy(
            update={
                "units": [
                    KpiUnitSnapshot(
                        unit_id=unit_id,
                        unit_code=unit_code,
                        revision=1,
                        name_en=unit_code,
                        period_minutes=15,
                        files=[path],
                        metrics=[metric],
                    )
                ],
                "files": [KpiUnitFile(path=path, outcome="matched", period_minutes=15, fragment=0)],
            }
        )

    evaluation1 = evaluate_snapshot(snap("u1", "first", first), tmp_path)
    result1, summary1 = evaluation1.results[0], evaluation1.summary
    evaluation2 = evaluate_snapshot(snap("u2", "second", second), tmp_path)
    result2, summary2 = evaluation2.results[0], evaluation2.summary
    assert result1.status is MetricStatus.NO_DATA
    assert result2.status is MetricStatus.FAIL
    assert summary1.rule_status.value == "no_data"
    assert summary2.rule_status.value == "fail"
