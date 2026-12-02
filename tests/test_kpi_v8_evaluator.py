"""KPI v8 评估器判定测试。"""

from __future__ import annotations

from pathlib import Path

from app.services.kpi_v8.discovery import (
    DiscoveryMetricResourceInput,
    DiscoveryUnitInput,
    discover_task,
)
from app.services.kpi_v8.evaluator import (
    EvaluationBaseline,
    EvaluationThreshold,
    evaluate_task,
)

_UNIT = DiscoveryUnitInput(
    unit_id="MU_POD_METRIC_UNIT",
    code="pod_metric_unit",
    name_zh="Pod 指标测量单元",
    name_en="Pod Metric Unit",
    fragments=("pod_metric_unit",),
)

_RESOURCES = [
    DiscoveryMetricResourceInput(
        resource_id="ME_1001",
        name_zh="呼叫成功率",
        name_en="Call Success Rate",
        semantic_key="call_success_rate",
        uom_code="%",
    ),
    DiscoveryMetricResourceInput(
        resource_id="ME_1002",
        name_zh="呼叫失败数",
        name_en="Call Failure Count",
        semantic_key="call_failure_count",
        uom_code="次",
    ),
]


def _discover(tmp_path: Path, rows: list[str], resources=_RESOURCES):
    target = tmp_path / "pod_metric_unit_15_0_202612030000.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "Pod Metric Unit,Namespace,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
        "Call Success Rate(%),Call Failure Count\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    return discover_task(
        root=tmp_path,
        task_id="task-evaluator",
        units=[_UNIT],
        metric_resources=resources,
        config_version="preset-v1",
    )


def _row(values: str, reliability: str = "Reliable", cause: str = "") -> str:
    return f"Pod Metric Unit,ns-a,pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,{reliability},{cause},{values}"


def test_default_threshold_and_sustained_condition(tmp_path: Path) -> None:
    discovery = _discover(
        tmp_path,
        [
            _row("99.95,10"),
            _row("99.96,10"),
            _row("99.94,10"),
        ],
    )

    result = evaluate_task(tmp_path, discovery)
    by_column = {item.source_column_key: item for item in result.metrics}

    success = by_column["call_success_rate"]
    assert success.value == 99.94
    assert success.data_status == "with_data"
    assert success.judgment_status == "pass"
    assert success.need_action is False
    assert success.threshold_source == "preset"
    assert success.sustained_points == 0
    assert success.sustained_required == 3

    failure = by_column["call_failure_count"]
    assert failure.value == 30
    assert failure.judgment_status == "warn"
    assert failure.need_action is True
    assert failure.threshold_source == "preset"
    assert failure.sustained_points == 3
    assert failure.sustained_required == 3
    assert failure.severity == "warn"


def test_single_failure_point_does_not_breach_sustained_condition(tmp_path: Path) -> None:
    discovery = _discover(tmp_path, [_row("99.95,10")])

    result = evaluate_task(tmp_path, discovery)
    by_column = {item.source_column_key: item for item in result.metrics}

    assert by_column["call_failure_count"].judgment_status == "pass"
    assert by_column["call_failure_count"].need_action is False
    assert by_column["call_failure_count"].sustained_points == 1


def test_fail_threshold_and_managed_threshold_change_result(tmp_path: Path) -> None:
    discovery = _discover(
        tmp_path,
        [_row("99.95,11"), _row("99.95,11"), _row("99.95,11")],
    )

    default = evaluate_task(tmp_path, discovery)
    managed = evaluate_task(
        tmp_path,
        discovery,
        thresholds=[
            EvaluationThreshold(
                matcher="success_rate",
                unit_id="*",
                column_key="*",
                warn_below=100,
                fail_below=None,
                sustained_points=1,
                severity="warn",
                source="managed",
            )
        ],
    )

    by_column = {item.source_column_key: item for item in default.metrics}
    assert by_column["call_failure_count"].judgment_status == "fail"
    assert by_column["call_failure_count"].need_action is True

    managed_success = next(item for item in managed.metrics if item.source_column_key == "call_success_rate")
    assert managed_success.judgment_status == "warn"
    assert managed_success.need_action is True
    assert managed_success.threshold_source == "managed"
    assert managed_success.sustained_points == 3


def test_baseline_source_resolves_most_specific_selector(tmp_path: Path) -> None:
    discovery = _discover(
        tmp_path,
        [
            _row("99.95,11"),
            _row("99.95,11"),
            _row("99.95,11"),
        ],
    )

    result = evaluate_task(
        tmp_path,
        discovery,
        baselines=[
            EvaluationBaseline(
                unit_id="MU_POD_METRIC_UNIT",
                source_column_key="call_success_rate",
                source="task",
            ),
            EvaluationBaseline(
                unit_id="MU_POD_METRIC_UNIT",
                source_column_key="call_success_rate",
                object_selector={"pod_name": "pod-a"},
                source="managed",
            ),
        ],
    )
    metrics = {item.object_key: item for item in result.metrics if item.source_column_key == "call_success_rate"}

    assert metrics["namespace=ns_a|pod_name=pod_a"].baseline_source == "managed"
    assert metrics["namespace=ns_a|pod_name=pod_a"].threshold_source == "preset"


def test_baseline_source_is_none_without_match(tmp_path: Path) -> None:
    discovery = _discover(tmp_path, [_row("99.95,11")])

    result = evaluate_task(
        tmp_path,
        discovery,
        baselines=[
            EvaluationBaseline(
                unit_id="MU_OTHER_UNIT",
                source_column_key="call_success_rate",
            )
        ],
    )
    metric = next(item for item in result.metrics if item.source_column_key == "call_success_rate")

    assert metric.baseline_source == "none"


def test_fail_above_requires_sustained_condition(tmp_path: Path) -> None:
    discovery = _discover(tmp_path, [_row("99.95,11")])

    result = evaluate_task(
        tmp_path,
        discovery,
        thresholds=[
            EvaluationThreshold(
                matcher="failure_count",
                warn_above=5,
                fail_above=10,
                sustained_points=3,
                severity="fail",
            )
        ],
    )

    metric = next(item for item in result.metrics if item.source_column_key == "call_failure_count")
    assert metric.judgment_status == "pass"
    assert metric.sustained_points == 1
    assert metric.sustained_required == 3


def test_effective_points_require_reliability_and_empty_cause(tmp_path: Path) -> None:
    discovery = _discover(
        tmp_path,
        [
            _row("99.80,10"),
            _row("99.20,10", reliability="Unreliable"),
            _row("99.20,10", cause="timeout"),
        ],
    )

    result = evaluate_task(tmp_path, discovery)
    by_column = {item.source_column_key: item for item in result.metrics}

    assert by_column["call_success_rate"].value == 99.80
    assert by_column["call_success_rate"].sustained_points == 1
    assert by_column["call_success_rate"].need_action is False
    assert by_column["call_success_rate"].quality.total_rows == 3
    assert by_column["call_success_rate"].quality.invalid_rows == 2


def test_non_actionable_and_status_enums_are_preserved(tmp_path: Path) -> None:
    discovered = _discover(tmp_path, [_row("99.95,1")])
    discovered_result = evaluate_task(
        tmp_path,
        discovered,
        thresholds=[],
        ignored_columns={"MU_POD_METRIC_UNIT": {"call_failure_count"}},
    )
    metrics = {item.source_column_key: item for item in discovered_result.metrics}
    assert metrics["call_success_rate"].judgment_status == "not_evaluated"
    assert metrics["call_success_rate"].need_action is False
    assert metrics["call_success_rate"].threshold_source == "none"
    assert "call_failure_count" not in metrics

    conflict_root = tmp_path / "conflict"
    conflict_resources = [
        DiscoveryMetricResourceInput(
            resource_id="ME_2001",
            name_zh="呼叫成功率",
            name_en="Call Success Rate",
            semantic_key="call_success_rate",
        ),
        DiscoveryMetricResourceInput(
            resource_id="ME_2002",
            name_zh="成功率别名",
            name_en="Call Success Rate",
            semantic_key="call_success_rate",
        ),
        _RESOURCES[1],
    ]
    conflict = _discover(conflict_root, [_row("99.95,1")], resources=conflict_resources)
    conflict_result = evaluate_task(conflict_root, conflict)
    conflict_metrics = {item.source_column_key: item for item in conflict_result.metrics}
    assert conflict_metrics["call_success_rate"].data_status == "config_conflict"
    assert conflict_metrics["call_success_rate"].judgment_status == "not_evaluated"


def test_out_of_period_and_no_data_and_undecidable(tmp_path: Path) -> None:
    root = tmp_path / "status"
    root.mkdir()
    (root / "pod_metric_unit_15_0_202612030000.csv").write_text(
        "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        "Pod Metric Unit,pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,88.40\n",
        encoding="utf-8",
    )
    (root / "pod_metric_unit_30_0_202612030000.csv").write_text(
        "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,Memory Usage(%)\n"
        "Pod Metric Unit,pod-a,2026-12-03 09:00:00,2026-12-03 09:30:00,30,Reliable,,72.10\n",
        encoding="utf-8",
    )
    discovery = discover_task(
        root=root,
        task_id="task-status",
        units=[
            DiscoveryUnitInput(
                unit_id="MU_POD_METRIC_UNIT",
                code="pod_metric_unit",
                name_zh="Pod 指标测量单元",
                name_en="Pod Metric Unit",
                fragments=("pod_metric_unit",),
            )
        ],
        metric_resources=[
            DiscoveryMetricResourceInput(
                resource_id="ME_3001",
                name_zh="CPU使用率",
                name_en="CPU Usage",
                semantic_key="cpu_usage",
            ),
            DiscoveryMetricResourceInput(
                resource_id="ME_3002",
                name_zh="内存使用率",
                name_en="Memory Usage",
                semantic_key="memory_usage",
            ),
        ],
    )

    result = evaluate_task(root, discovery)
    by_column = {item.source_column_key: item for item in result.metrics}
    assert by_column["cpu_usage"].data_status == "with_data"
    assert by_column["memory_usage"].data_status == "out_of_evaluated_period"
    assert by_column["memory_usage"].judgment_status == "not_evaluated"

    empty_root = tmp_path / "empty"
    empty_discovery = _discover(empty_root, [_row(",1")])
    empty_result = evaluate_task(empty_root, empty_discovery)
    empty_success = next(item for item in empty_result.metrics if item.source_column_key == "call_success_rate")
    assert empty_success.data_status == "no_data"

    missing_reliability_root = tmp_path / "missing"
    missing_reliability_root.mkdir()
    (missing_reliability_root / "pod_metric_unit_15_0_202612030000.csv").write_text(
        "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),CPU Usage(%)\n"
        "Pod Metric Unit,pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,88.40\n",
        encoding="utf-8",
    )
    missing = discover_task(
        root=missing_reliability_root,
        task_id="task-missing",
        units=[_UNIT],
        metric_resources=_RESOURCES,
    )
    missing_result = evaluate_task(missing_reliability_root, missing)
    assert missing_result.metrics[0].data_status == "undecidable"
    assert missing_result.metrics[0].judgment_status == "not_evaluated"
