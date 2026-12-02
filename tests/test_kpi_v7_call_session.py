import re
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.db import KpiV7MeasurementBinding, ensure_kpi_v7_schema
from app.models.kpi_v7 import (
    KpiTaskMeasurementUnitSelectionV7,
    KpiTaskMeasurementUnitSummaryV7,
    KpiWindowV7,
)
from app.services.kpi_v7.call_metrics import CALL_SOURCE_PATH_PATTERN, ensure_call_session_metrics
from app.services.kpi_v7.config_snapshot import FIXED_UNIT_IDS, build_config_snapshot
from app.services.kpi_v7.parser import parse_csv_bytes
from app.services.kpi_v7.selector import parse_csv_relative_path
from app.services.scanning.matcher import match_paths


def test_call_session_metrics_seed_with_team_focus(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'patrolx.db'}")
    ensure_kpi_v7_schema(engine)
    assert "call_session_api_statistics" in FIXED_UNIT_IDS

    with Session(bind=engine) as session:
        unit = session.execute(
            _text_query := __import__("sqlalchemy").text(
                "select measurement_unit_id, unit_type, name_zh from kpi_v7_measurement_units "
                "where measurement_unit_id = 'call_session_api_statistics'"
            )
        ).one()
        assert unit.unit_type == "CALL"
        assert unit.name_zh == "呼叫会话 API 测量单元"

        bindings = session.execute(
            __import__("sqlalchemy").text(
                "select b.binding_id, b.object_key, b.metric_definition_id, b.source_column, b.state, "
                "m.metric_id, m.primary_behavior "
                "from kpi_v7_metric_bindings b join kpi_v7_metric_definitions m "
                "on m.metric_definition_id = b.metric_definition_id "
                "where b.measurement_unit_id = 'call_session_api_statistics' order by b.binding_id"
            )
        ).all()
        assert len(bindings) == 32
        assert all(row.state == "confirmed" for row in bindings)
        assert all(row.source_column == row.metric_id for row in bindings)
        assert all(row.object_key == "UMF_Basic_KPI(Basic service indicators for new calling)" for row in bindings)
        assert any(row.primary_behavior == "success_rate" for row in bindings)
        assert any(row.primary_behavior == "failure_count" for row in bindings)

        tagged = session.execute(
            __import__("sqlalchemy").text(
                "select count(*) from kpi_v7_metric_tags t join kpi_v7_metric_definitions m "
                "on m.metric_definition_id = t.metric_definition_id "
                "join kpi_v7_metric_bindings b on b.metric_definition_id = m.metric_definition_id "
                "where b.measurement_unit_id = 'call_session_api_statistics' "
                "and t.tag_id = 'tag_team_focus'"
            )
        ).one()[0]
        assert tagged == 32

        snapshot = build_config_snapshot(
            session,
            task_id="task-call",
            generation_id="g_call",
            task_context={"province": None, "operator": None, "product": None, "version": "UNVERSIONED"},
        )
    call_unit = next(
        unit for unit in snapshot["measurement_units"] if unit["measurement_unit_id"] == "call_session_api_statistics"
    )
    assert len(call_unit["bindings"]) == 32
    assert all(metric["additional_tags"][0]["code"] == "team_focus" for metric in call_unit["metrics"])


def test_call_session_seed_repairs_legacy_system_source_patterns(tmp_path: Path) -> None:
    """旧版系统预置绑定的通配样式必须升级为可执行正则。"""

    engine = create_engine(f"sqlite:///{tmp_path / 'patrolx.db'}")
    ensure_kpi_v7_schema(engine)
    with Session(bind=engine) as session:
        bindings = session.scalars(
            select(KpiV7MeasurementBinding).where(
                KpiV7MeasurementBinding.measurement_unit_id == "call_session_api_statistics",
                KpiV7MeasurementBinding.source == "system",
                KpiV7MeasurementBinding.state == "confirmed",
            )
        ).all()
        assert bindings
        for binding in bindings:
            binding.source_path_patterns = ["kpi/*_Call_Session_API_Statistics_*_0_*.csv"]
        session.commit()

    ensure_call_session_metrics(engine)

    with Session(bind=engine) as session:
        bindings = session.scalars(
            select(KpiV7MeasurementBinding).where(
                KpiV7MeasurementBinding.measurement_unit_id == "call_session_api_statistics",
                KpiV7MeasurementBinding.source == "system",
                KpiV7MeasurementBinding.state == "confirmed",
            )
        ).all()
        assert bindings
        assert all(binding.source_path_patterns == [CALL_SOURCE_PATH_PATTERN] for binding in bindings)


def test_call_session_csv_selector_and_parser() -> None:
    parsed_path = parse_csv_relative_path(Path("ne331_Call_Session_API_Statistics_30_0_202610251728.csv"))
    assert parsed_path is not None
    assert parsed_path.measurement_unit_id == "call_session_api_statistics"
    assert parsed_path.period_minutes == 30

    content = (
        b'"NE Type:UMF"\n'
        b'"Measurement Unit Name:Call Session API Statistics"\n'
        b'"Service Name","Reliability","Cause","StarTime","EndTime","Period(Minute)",'
        b'"Number of Failure Responses to Media Resource Creation Requests(times)",'
        b'"Media Resource Creation Success Rate(%)"\n'
        b'"UMF_Basic_KPI(Basic service indicators for new calling)","Reliable","",'
        b'"2026-10-31 17:00:00+00:00","2026-10-31 17:30:00+00:00","30","2","100.000"\n'
    )
    parsed = parse_csv_bytes(
        content,
        relative_path="kpi/ne331_Call_Session_API_Statistics_30_0_202610251728.csv",
        measurement_unit_id="call_session_api_statistics",
        period_minutes=30,
    )
    assert parsed.error is None
    assert len(parsed.rows) == 1
    row = parsed.rows[0]
    assert row.object_key == "UMF_Basic_KPI(Basic service indicators for new calling)"
    assert row.value("Media Resource Creation Success Rate(%)") == "100.000"


def test_call_session_source_pattern_matches_real_csv_name() -> None:
    """系统预置的呼叫绑定模式必须是可执行正则，并匹配真实命名文件。"""
    real_path = "kpi/ne331_Call_Session_API_Statistics_30_0_202610251728.csv"

    assert re.fullmatch(CALL_SOURCE_PATH_PATTERN, real_path) is not None
    assert match_paths([Path(real_path)], [CALL_SOURCE_PATH_PATTERN]) == [Path(real_path)]


def test_no_confirmed_bindings_is_contracted_unit_state_reason() -> None:
    """真实包中未确认绑定的固定单元必须能通过 v7 摘要契约。"""
    summary = KpiTaskMeasurementUnitSummaryV7(
        measurement_unit_id="pod_metric_unit",
        measurement_unit_name="Pod 指标测量单元",
        measurement_unit_name_en="Pod Metric Unit",
        measurement_unit_type="pod_metric_unit",
        status="skipped",
        status_reason="no_confirmed_bindings",
        window=KpiWindowV7(
            anchor_date="2026-11-01",
            start_at="2026-10-29T16:00:00.000Z",
            end_at="2026-11-01T16:00:00.000Z",
            timezone="Asia/Shanghai",
        ),
        selection=KpiTaskMeasurementUnitSelectionV7(volume=0, period_minutes=None, source_files=[]),
        metric_results_total=0,
        needs_attention_total=0,
    )
    assert summary.status_reason == "no_confirmed_bindings"
