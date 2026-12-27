"""047 后端修复的行为测试。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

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
from app.services.kpi.series import build_timeline, build_trend
from app.services.kpi.window import select_window

FIXED_AT = datetime(2026, 12, 20, 23, 0, tzinfo=UTC)
SEEN_AT = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)


def _metric(
    metric_id: str,
    column: str,
    *,
    threshold: KpiThreshold | None = None,
    key: bool = False,
    unit_id: str = "unit-1",
) -> KpiMetric:
    return KpiMetric(
        metric_id=metric_id,
        unit_id=unit_id,
        column_name=column,
        column_norm=column.casefold(),
        display_name=column,
        key=key,
        first_seen_at=SEEN_AT,
        last_seen_at=SEEN_AT,
        threshold=threshold,
    )


def _snapshot(metrics: list[KpiMetric], files: list[str], *, period_minutes: int = 15) -> KpiTaskSnapshot:
    unit = KpiUnitSnapshot(
        unit_id="unit-1",
        unit_code="unit-a",
        revision=1,
        name_en="Unit A",
        period_minutes=period_minutes,
        files=files,
        metrics=metrics,
    )
    return KpiTaskSnapshot(
        schema_version="1",
        rule_version="10.0.0",
        task_id="task-047-fixes",
        network_element_type="UMF",
        frozen_at=FIXED_AT,
        format_config_sha256="0" * 64,
        units=[unit],
        files=[KpiUnitFile(path=path, outcome="matched", period_minutes=period_minutes) for path in files],
    )


def test_evaluator_records_source_path_and_counts_all_key_metrics(tmp_path: Path) -> None:
    """最差采样能追溯到源文件；关键指标即使无数据也要计入关键指标数量。"""
    paths = ["kpi/first.csv", "kpi/second.csv"]
    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi/first.csv").write_text(
        "StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        "2026-12-20 23:00:00,2026-12-20 23:15:00,15,Reliable,,80\n",
        encoding="utf-8",
    )
    (tmp_path / "kpi/second.csv").write_text(
        "StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        "2026-12-20 23:15:00,2026-12-20 23:30:00,15,Reliable,,96\n"
        "2026-12-20 23:30:00,2026-12-20 23:45:00,15,Unreliable,bad\n",
        encoding="utf-8",
    )
    cpu = _metric(
        "m-cpu",
        "CPU Usage(%)",
        key=True,
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90, fail_value=95),
    )
    missing = _metric(
        "m-missing",
        "Missing Metric(%)",
        key=True,
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90),
    )
    evaluation = evaluate_snapshot(_snapshot([cpu, missing], paths), tmp_path)
    result = evaluation.results[0]
    cpu_result = next(item for item in result.metrics if item.metric_id == "m-cpu")

    assert cpu_result.status is MetricStatus.FAIL
    assert cpu_result.worst_sample is not None
    assert cpu_result.worst_sample.path == "kpi/second.csv"
    assert evaluation.summary.units[0].key_metrics == 2


def test_timeline_and_trend_use_unit_code_and_task_level_daily_judgment(tmp_path: Path) -> None:
    """只读序列返回测量单元编码；按天汇总是全部判定指标的数量。"""
    start = datetime(2026, 12, 20, 23, 0)
    rows = []
    for offset in (0, 15, 60, 75):
        at = start.replace(hour=23 if offset < 60 else 0) if offset >= 60 else start
        if offset >= 60:
            at = datetime(2026, 12, 21, 0, offset - 60)
        else:
            at = datetime(2026, 12, 20, 23, offset)
        rows.append(
            {
                "path": "kpi/a.csv",
                "start_time": at.isoformat(timespec="seconds"),
                "start_at": at,
                "end_time": (at.replace(minute=at.minute + 15)).isoformat(timespec="seconds"),
                "cpu": 100.0 if offset == 0 else 80.0,
                "requests": 10.0,
            }
        )

    from app.services.kpi.reader import UnitRow

    unit_rows = [
        UnitRow(
            path=item["path"],
            start_time=item["start_time"],
            start_at=item["start_at"],
            end_time=item["end_time"],
            period_minutes=15,
            unreliable=False,
            cause="",
            values={"m-cpu": item["cpu"], "m-requests": item["requests"]},
        )
        for item in rows
    ]
    metric = _metric(
        "m-cpu",
        "CPU Usage(%)",
        threshold=KpiThreshold(comparison=ThresholdComparison.ABOVE, warn_value=90, fail_value=95),
    )
    requests = _metric(
        "m-requests",
        "Call Requests",
        threshold=KpiThreshold(comparison=ThresholdComparison.BELOW, warn_value=5),
    )
    display = _metric("m-display", "Memory Usage(MB)")

    timeline = build_timeline(unit_rows, unit_rows, [metric, requests, display], unit_code="unit-a")
    assert timeline.unit_code == "unit-a"

    trend = build_trend(
        unit_rows,
        select_window(unit_rows, 15),
        metric,
        unit_code="unit-a",
        active_metrics=[metric, requests, display],
        granularity="period",
    )
    assert trend.unit_code == "unit-a"
    assert trend.daily[0].judged_metrics == 2
    # hourly 字段始终是小时健康度，不随原始周期趋势粒度变成周期格。
    assert [item.start_time for item in trend.hourly] == [
        "2026-12-20T23:00:00",
        "2026-12-21T00:00:00",
    ]


def test_hourly_trend_handles_not_judged_metric() -> None:
    """无阈值指标按小时聚合时保持未判定，不因状态 rank 缺失失败。"""
    start = datetime(2026, 12, 20, 23, 0)
    from app.services.kpi.reader import UnitRow

    row = UnitRow(
        path="kpi/a.csv",
        start_time=start.isoformat(timespec="seconds"),
        start_at=start,
        end_time=start.replace(minute=15).isoformat(timespec="seconds"),
        period_minutes=15,
        unreliable=False,
        cause="",
        values={"m-display": 10.0},
    )
    display = _metric("m-display", "Memory Usage(MB)")

    trend = build_trend([row], [row], display, unit_code="unit-a", active_metrics=[display])

    assert trend.unit_code == "unit-a"
    assert trend.hourly[0].status is MetricStatus.NOT_JUDGED
    assert trend.hourly[0].fail_periods == 0
    assert trend.hourly[0].warn_periods == 0
    assert trend.hourly[0].pass_periods == 0


def test_result_reader_uses_configured_output_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """结果读取必须使用 settings.output，而不是进程工作目录下的相对 output。"""
    from app.core.config import settings
    from app.models.db import TaskRecord, session_factory
    from app.services.task_db import task_exists

    output_root = tmp_path / "configured-output"
    output_root.mkdir()
    monkeypatch.setattr(settings, "output_dir", output_root)
    monkeypatch.chdir(tmp_path)
    task_id = "task-output-root-047"
    assert task_exists(task_id) is False

    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="local",
                status="completed",
                trigger="cli",
                package_file=f"{task_id}.zip",
                created_at=datetime.now(UTC),
                customer={},
            )
        )
        session.commit()

    (output_root / task_id).mkdir()
    (output_root / task_id / "kpi").mkdir()
    (output_root / task_id / "kpi/summary.json").write_text(
        '{"task_id":"task-output-root-047","rule_version":"10.0.0","network_element_type":"UMF",'
        '"generated_at":"2026-12-20T23:00:00Z","rule_status":"pass","skip_reason":null,"units":[]}',
        encoding="utf-8",
    )
    (output_root / task_id / "prepared/kpi.measurement_units/snapshot.json").parent.mkdir(parents=True)
    (output_root / task_id / "prepared/kpi.measurement_units/snapshot.json").write_text(
        '{"schema_version":"1","rule_version":"10.0.0","task_id":"task-output-root-047",'
        '"network_element_type":"UMF","frozen_at":"2026-12-20T23:00:00Z","format_config_sha256":"'
        + "0" * 64
        + '","units":[],"files":[]}',
        encoding="utf-8",
    )
    # 干扰文件证明不会读取进程 cwd/output。
    legacy_root = tmp_path / "output" / task_id
    legacy_root.mkdir(parents=True)
    (legacy_root / "kpi").mkdir(parents=True)
    (legacy_root / "kpi/summary.json").write_text("{}", encoding="utf-8")

    from app.services.kpi.results import load_task_result

    payload = load_task_result(task_id)
    assert payload.task_id == task_id
    assert payload.rule_status.value == "pass"


def test_kpi_047_fixture_pipeline_produces_expected_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """047 样例包走完登记、配置、重跑链路，并暴露预期判定窗口与计数。"""
    from sqlalchemy import select

    from app.cli import run_task
    from app.models.db import KpiMetric as KpiMetricRow
    from app.models.db import KpiUnitCandidate, session_factory
    from app.models.kpi import (
        KpiCandidateConfirmCreate,
        KpiMetricPatchRequest,
        KpiTagCreateRequest,
        KpiTagListRequest,
        KpiThresholdPutRequest,
    )
    from app.services.kpi.metrics import update_metric
    from app.services.kpi.results import load_task_result, load_unit_result
    from app.services.kpi.thresholds import put_threshold
    from app.services.kpi.units import confirm_create
    from tests.baseline_helpers import setup_env
    from tests.fixtures.make_real_package import build_kpi_047_fixture

    setup_env(tmp_path, monkeypatch, assign_rules_to="UMF")
    package = build_kpi_047_fixture(tmp_path / "uploads")
    customer = {"province": "北京", "operator": "移动", "product": "UMF"}

    run_task(package, task_id="task-047-fixture-candidates", customer=customer)
    with session_factory() as session:
        candidates = session.scalars(select(KpiUnitCandidate).where(KpiUnitCandidate.status == "pending")).all()
    assert {item.display_name for item in candidates} == {"Call Session 5 0", "Media Metric Unit"}
    for candidate in candidates:
        confirm_create(
            candidate.name_norm,
            KpiCandidateConfirmCreate(
                mode="create",
                unit_code=candidate.name_norm.replace(" ", "_").lower(),
                name_en=candidate.display_name,
                network_element_types=["UMF"],
            ),
        )

    run_task(package, task_id="task-047-fixture-register", customer=customer)
    threshold_specs = {
        "Call Requests(times)": ("above", 800, 1000, True, False),
        "Call Success Rate(%)": ("below", 99.9, 99, True, False),
        "Call Failure Responses(times)": ("above", None, 1, False, False),
        "Media Success Rate(%)": ("below", 99.5, 99, False, False),
        "Unused DC Requests(times)": (None, None, None, False, True),
    }
    with session_factory() as session:
        rows = session.execute(
            select(KpiMetricRow.metric_id, KpiMetricRow.column_name).where(
                KpiMetricRow.column_name.in_(threshold_specs)
            )
        ).all()
    assert len(rows) == len(threshold_specs)
    for metric_id, column_name in rows:
        comparison, warn, fail, key, ignored = threshold_specs[column_name]
        if comparison is not None:
            put_threshold(metric_id, KpiThresholdPutRequest(comparison=comparison, warn_value=warn, fail_value=fail))
        update_metric(metric_id, KpiMetricPatchRequest(key=key, ignored=ignored))

    from app.services.kpi.tags import create_tag, set_metric_tags

    tag = create_tag(KpiTagCreateRequest(name="047回归", color="#722ED1", sort_order=90))
    tagged_metric = next(row for row in rows if row.column_name == "Call Success Rate(%)")
    set_metric_tags(tagged_metric.metric_id, KpiTagListRequest(tag_ids=[tag.tag_id]))

    run_task(package, task_id="task-047-fixture-result", customer=customer)
    result = load_task_result("task-047-fixture-result")
    assert result.rule_status.value == "fail"
    assert result.judged_metrics == 4
    assert result.fail_metrics == 2
    assert result.warn_metrics == 1
    assert result.ignored_metrics == 1
    call_summary = next(item for item in result.units if item.unit_code == "call_session_5_0")
    call = load_unit_result("task-047-fixture-result", call_summary.unit_code)
    success = next(item for item in call.metrics if item.column_name == "Call Success Rate(%)")
    assert [item.name for item in success.tags] == ["047回归"]
    assert success.tags[0].tag_id == tag.tag_id
    assert call.window_start == "2026-12-19 00:00:00"
    assert call.window_end == "2026-12-20 23:45:00"
    assert call.period_count == 192
    assert call.sample_rows == 192
    assert call.unreliable_rows == 2
    media = next(item for item in result.units if item.unit_code == "media_metric_unit")
    assert media.judged_metrics == 1
    assert media.status.value == "fail"
    media_result = load_unit_result("task-047-fixture-result", "media_metric_unit")
    assert len(media_result.metrics) == 1
    assert media_result.metrics[0].status.value == "fail"


def test_reader_matches_metric_by_normalized_column_identity(tmp_path: Path) -> None:
    """共享库复用归一化指标时，读取器应匹配带计量单位的 CSV 表头。"""
    from app.services.kpi.formats import FileSpec, LanguageTexts, ResolvedFormatSpec
    from app.services.kpi.reader import read_unit_rows

    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi/call.csv").write_text(
        "StarTime,Period(Minute),Reliability,Cause,Call Requests(times)\n2026-12-20 23:00:00,15,Reliable,,1200\n",
        encoding="utf-8",
    )
    metric = _metric("m-requests", "Call Requests")
    unit = KpiUnitSnapshot(
        unit_id="unit-1",
        unit_code="unit-a",
        revision=1,
        name_en="Unit A",
        period_minutes=15,
        files=["kpi/call.csv"],
        metrics=[metric],
    )
    formats = ResolvedFormatSpec(
        "UMF",
        FileSpec(
            file_format="wide",
            measurement_unit_name_lines=LanguageTexts(en=["Measurement Unit"]),
            ne_type_lines=LanguageTexts(en=["NE Type"]),
            period_columns=LanguageTexts(en=["Period(Minute)"]),
            time_columns=LanguageTexts(en=["StarTime"]),
            quality_columns=LanguageTexts(en=["Reliability", "Cause"]),
        ),
    )

    rows, invalid_time_rows = read_unit_rows(tmp_path, unit, formats=formats)

    assert invalid_time_rows == 0
    assert len(rows) == 1
    assert rows[0].values[metric.metric_id] == 1200


def test_reader_parses_utc_offset_source_times(tmp_path: Path) -> None:
    """真实包时间值可能带 UTC 偏移；读取器不能把整行误判为无效时间。"""
    from app.services.kpi.formats import FileSpec, LanguageTexts, ResolvedFormatSpec
    from app.services.kpi.reader import read_unit_rows

    (tmp_path / "kpi").mkdir()
    (tmp_path / "kpi/call.csv").write_text(
        "StarTime,Period(Minute),Reliability,Cause,Call Requests(times)\n2026-10-31 17:25:00+00:00,5,Reliable,,1\n",
        encoding="utf-8",
    )
    metric = _metric("m-requests", "Call Requests")
    unit = KpiUnitSnapshot(
        unit_id="unit-1",
        unit_code="unit-a",
        revision=1,
        name_en="Unit A",
        period_minutes=5,
        files=["kpi/call.csv"],
        metrics=[metric],
    )
    formats = ResolvedFormatSpec(
        "UMF",
        FileSpec(
            file_format="wide",
            measurement_unit_name_lines=LanguageTexts(en=["Measurement Unit"]),
            ne_type_lines=LanguageTexts(en=["NE Type"]),
            period_columns=LanguageTexts(en=["Period(Minute)"]),
            time_columns=LanguageTexts(en=["StarTime"]),
            quality_columns=LanguageTexts(en=["Reliability", "Cause"]),
        ),
    )

    rows, invalid_time_rows = read_unit_rows(tmp_path, unit, formats=formats)

    assert invalid_time_rows == 0
    assert len(rows) == 1
    assert rows[0].start_at == datetime(2026, 10, 31, 17, 25)
    assert rows[0].values[metric.metric_id] == 1
