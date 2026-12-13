"""KPI 046 HTML 报告上下文测试。"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from tests.baseline_helpers import setup_env


def _write_kpi_artifacts(task_dir: Path) -> None:
    (task_dir / "kpi/results").mkdir(parents=True)
    (task_dir / "kpi/summary.json").write_text(
        json.dumps(
            {
                "task_id": "task-kpi-report",
                "rule_version": "9.0.0",
                "network_element_type": "UMF",
                "generated_at": "2026-12-14T00:00:00+00:00",
                "rule_status": "fail",
                "skip_reason": None,
                "counts": {
                    "matched_units": 1,
                    "files_matched": 2,
                    "files_pending_candidate": 3,
                    "files_ignored_unit": 1,
                    "files_unit_out_of_scope": 0,
                    "files_unit_disabled": 0,
                    "files_ne_type_mismatch": 0,
                    "files_format_error": 0,
                    "files_unrecognized": 0,
                    "files_other_fragment": 0,
                    "files_other_period": 0,
                    "new_candidates": 4,
                    "new_metrics": 1,
                },
                "units": [
                    {
                        "unit_code": "pod_metric_unit",
                        "name": "Pod Metric Unit",
                        "status": "fail",
                        "period_minutes": 15,
                        "judged_metrics": 2,
                        "display_only_metrics": 1,
                        "fail_objects": 1,
                        "warn_objects": 1,
                        "new_metrics": 1,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (task_dir / "kpi/results/pod_metric_unit.json").write_text(
        json.dumps(
            {
                "unit_code": "pod_metric_unit",
                "revision": 2,
                "period_minutes": 15,
                "status": "fail",
                "objects": [
                    {
                        "object_key": "pod-b|node-a",
                        "dimensions": ["pod-b", "node-a"],
                        "status": "warn",
                        "metrics": [
                            {
                                "metric_id": "metric-cpu",
                                "column_name": "CPU Usage(%)",
                                "status": "warn",
                                "worst_value": 91.2,
                                "worst_sample": {
                                    "path": "kpi/pod.csv",
                                    "start_time": "2026-12-13 00:15:00",
                                    "value": 91.2,
                                    "threshold": {"comparison": "above", "warn_value": 90.0, "fail_value": 95.0},
                                },
                                "unreliable_rows": 0,
                                "missing_rows": 0,
                            }
                        ],
                    },
                    {
                        "object_key": "pod-c|node-a",
                        "dimensions": ["pod-c", "node-a"],
                        "status": "fail",
                        "metrics": [
                            {
                                "metric_id": "metric-cpu",
                                "column_name": "CPU Usage(%)",
                                "status": "fail",
                                "worst_value": 95.6,
                                "worst_sample": {
                                    "path": "kpi/pod.csv",
                                    "start_time": "2026-12-13 00:30:00",
                                    "value": 95.6,
                                    "threshold": {"comparison": "above", "warn_value": 90.0, "fail_value": 95.0},
                                },
                                "unreliable_rows": 0,
                                "missing_rows": 0,
                            }
                        ],
                    },
                ],
                "display_only_metrics": 1,
                "unreliable_rows": 0,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _visible_text(report: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", report))


def test_kpi_report_context_reads_frozen_results(tmp_path: Path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    from app.services.report import kpi_report_context

    task_dir = tmp_path / "output" / "task-kpi-report"
    _write_kpi_artifacts(task_dir)

    context = kpi_report_context(task_dir)

    assert context is not None
    assert context["rule_status"] == "fail"
    assert context["generated_at"] == "2026-12-14T00:00:00+00:00"
    assert context["counts"]["new_candidates"] == 4
    assert context["counts"]["new_metrics"] == 1
    unit = context["units"][0]
    assert unit["unit_code"] == "pod_metric_unit"
    assert unit["name"] == "Pod Metric Unit"
    assert unit["new_metrics"] == 1
    assert unit["total_objects"] == 2
    assert [item["object_key"] for item in unit["objects"]] == ["pod-b|node-a", "pod-c|node-a"]
    assert [item["status"] for item in unit["objects"]] == ["warn", "fail"]
    assert unit["objects"][0]["attention_metrics"] == ["CPU Usage(%)"]


def test_kpi_report_renders_frozen_kpi_results_without_v8(tmp_path: Path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    from app.models.schemas import Summary, SystemInspection, SystemStatus
    from app.services.report import render_report

    task_dir = tmp_path / "output" / "task-kpi-report"
    _write_kpi_artifacts(task_dir)
    system = SystemInspection(
        package_file="sample.zip",
        status=SystemStatus.COMPLETED,
        summary=Summary(total=1, pass_=0, warn=0, fail=1, error=0, skip=0),
        rules=[],
    )

    report_path = render_report(tmp_path / "output", "task-kpi-report", system)
    report = report_path.read_text(encoding="utf-8")
    text = _visible_text(report)

    assert "kpi_v8" not in report
    assert "KPI v8" not in report
    assert "KPI 巡检" in text
    assert "新识别测量单元 4 个" in text
    assert "新登记指标 1 个" in text
    assert "Pod Metric Unit" in text
    assert "周期 15 分钟" in text
    assert "pod-b|node-a" in text
    assert "pod-c|node-a" in text
    assert "CPU Usage(%)" in text
    assert "95.6" in report
    for status in ("fail", "warn", "not_judged", "unreliable", "no_data"):
        assert f"status-{status}" in report


def test_kpi_report_omits_kpi_section_without_artifacts(tmp_path: Path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    from app.models.schemas import Summary, SystemInspection, SystemStatus
    from app.services.report import kpi_report_context, render_report

    task_dir = tmp_path / "output" / "task-no-kpi"
    task_dir.mkdir(parents=True)
    system = SystemInspection(
        package_file="sample.zip",
        status=SystemStatus.COMPLETED,
        summary=Summary(total=1, pass_=1, warn=0, fail=0, error=0, skip=0),
        rules=[],
    )

    assert kpi_report_context(task_dir) is None
    report_path = render_report(tmp_path / "output", "task-no-kpi", system)
    report = report_path.read_text(encoding="utf-8")
    assert "KPI 巡检" not in report
