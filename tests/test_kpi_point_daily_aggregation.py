"""KPI Parquet 原始点到 SQLite 日聚合的确定性投影测试。"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

from app.services.task_db import KpiScopeItemData

_TASK_ID = "task-daily-aggregate"
_NETWORK = "UMF"
_RULE = "kpi.measurement_units"


def _scope(
    metric_id: str,
    *,
    role: str = "base",
    numerator_metric_id: str | None = None,
    denominator_metric_id: str | None = None,
) -> KpiScopeItemData:
    config: dict[str, object] = {"role": role, "name_zh": metric_id}
    if numerator_metric_id is not None:
        config["numerator_metric_id"] = numerator_metric_id
    if denominator_metric_id is not None:
        config["denominator_metric_id"] = denominator_metric_id
    return KpiScopeItemData(
        measurement_unit_id="MU-1",
        metric_resource_id=metric_id,
        metric_kind=role,
        config_snapshot=config,
        scope_status="included",
    )


def _point(
    metric_id: str,
    *,
    measured_at: datetime | None,
    data_date: date,
    value: float | None,
    value_status: str = "valid",
    time_status: str = "valid",
    object_key: str = "pod-a",
    period_minutes: int | None = 5,
    source_file: str = "metric.csv",
    line_number: int = 1,
    column_index: int = 0,
    raw_value: float | None = None,
) -> dict[str, object]:
    return {
        "task_id": _TASK_ID,
        "network_element_type": _NETWORK,
        "source_rule_code": _RULE,
        "rule_version": "3.4.0",
        "measurement_unit_id": "MU-1",
        "metric_resource_id": metric_id,
        "object_key": object_key,
        "period_minutes": period_minutes,
        "data_date": data_date,
        "measured_at": measured_at,
        "measured_at_raw": measured_at.isoformat() if measured_at else "",
        "time_status": time_status,
        "value": value,
        "value_raw": "" if raw_value is None else str(raw_value),
        "value_status": value_status,
        "value_is_finite": value_status == "valid",
        "source_file": source_file,
        "line_number": line_number,
        "column_index": column_index,
        "source_rows": [],
        "denominator_evidence": None,
        "fingerprint": f"fp-{metric_id}-{source_file}-{line_number}",
    }


def test_base_daily_aggregation_deduplicates_values_and_preserves_all_sources() -> None:
    from app.services.kpi_point_daily_aggregate import build_kpi_daily_aggregates

    day = date(2026, 11, 5)
    points = [
        _point(
            "ME-BASE",
            measured_at=datetime(2026, 11, 5, 0, 0, tzinfo=UTC),
            data_date=day,
            value=10.0,
            source_file="z.csv",
            line_number=1,
        ),
        _point(
            "ME-BASE",
            measured_at=datetime(2026, 11, 5, 0, 0, tzinfo=UTC),
            data_date=day,
            value=20.0,
            source_file="a.csv",
            line_number=2,
        ),
        _point(
            "ME-BASE",
            measured_at=datetime(2026, 11, 5, 0, 5, tzinfo=UTC),
            data_date=day,
            value=0.0,
            source_file="b.csv",
            line_number=3,
        ),
        _point(
            "ME-BASE",
            measured_at=datetime(2026, 11, 5, 0, 10, tzinfo=UTC),
            data_date=day,
            value=None,
            value_status="empty",
            source_file="c.csv",
            line_number=4,
        ),
    ]

    rows = build_kpi_daily_aggregates(
        points,
        task_id=_TASK_ID,
        network_element_type=_NETWORK,
        source_rule_code=_RULE,
        scope_items=[_scope("ME-BASE")],
        created_at=datetime(2026, 11, 18, tzinfo=UTC),
    )

    assert len(rows) == 1
    row = rows[0]
    assert row.data_date == day
    assert row.raw_row_count == 4
    assert row.point_count == 3
    assert row.valid_count == 2
    assert row.zero_value_count == 1
    assert row.empty_count == 1
    assert row.unreadable_count == 1
    assert row.has_unreadable is True
    assert row.value_sum == 15.0
    assert row.value_min == 0.0
    assert row.value_max == 15.0
    assert row.value_latest == 0.0
    assert row.first_valid_at == datetime(2026, 11, 5, 0, 0, tzinfo=UTC)
    assert row.last_valid_at == datetime(2026, 11, 5, 0, 5, tzinfo=UTC)
    assert row.source_files == ("a.csv", "b.csv", "c.csv", "z.csv")
    assert row.primary_source_file == "a.csv"
    assert json.loads(row.latest_point_order or "{}") == {
        "column_index": 0,
        "data_date": "2026-11-05",
        "line_number": 3,
        "measured_at": "2026-11-05T00:05:00+00:00",
        "object_key": "pod-a",
        "period_minutes": 5,
        "source_file": "b.csv",
    }


def test_invalid_or_empty_measurement_time_never_creates_sentinel_aggregate() -> None:
    from app.services.kpi_point_daily_aggregate import build_kpi_daily_aggregates

    rows = build_kpi_daily_aggregates(
        [
            _point(
                "ME-BASE",
                measured_at=None,
                data_date=date(1970, 1, 1),
                value=None,
                value_status="empty",
                time_status="empty",
            ),
            _point(
                "ME-BASE",
                measured_at=None,
                data_date=date(1970, 1, 1),
                value=12.0,
                value_status="invalid_time",
                time_status="invalid",
            ),
        ],
        task_id=_TASK_ID,
        network_element_type=_NETWORK,
        source_rule_code=_RULE,
        scope_items=[_scope("ME-BASE")],
        created_at=datetime(2026, 11, 18, tzinfo=UTC),
    )

    assert rows == []


def test_derived_daily_aggregation_requires_exact_pair_and_records_zero_denominator() -> None:
    from app.services.kpi_point_daily_aggregate import build_kpi_daily_aggregates

    day = date(2026, 11, 5)
    points = [
        _point(
            "ME-NUM",
            measured_at=datetime(2026, 11, 5, 0, 0, tzinfo=UTC),
            data_date=day,
            value=10.0,
            source_file="num.csv",
            line_number=1,
            raw_value=9.0,
        ),
        _point(
            "ME-NUM",
            measured_at=datetime(2026, 11, 5, 0, 0, tzinfo=UTC),
            data_date=day,
            value=20.0,
            source_file="num.csv",
            line_number=2,
            raw_value=11.0,
        ),
        _point(
            "ME-DEN",
            measured_at=datetime(2026, 11, 5, 0, 0, tzinfo=UTC),
            data_date=day,
            value=100.0,
            source_file="den.csv",
            line_number=1,
        ),
        _point(
            "ME-DEN",
            measured_at=datetime(2026, 11, 5, 0, 0, tzinfo=UTC),
            data_date=day,
            value=200.0,
            source_file="den.csv",
            line_number=2,
        ),
        _point(
            "ME-NUM",
            measured_at=datetime(2026, 11, 5, 0, 5, tzinfo=UTC),
            data_date=day,
            value=0.0,
            source_file="num.csv",
            line_number=3,
        ),
        _point(
            "ME-DEN",
            measured_at=datetime(2026, 11, 5, 0, 5, tzinfo=UTC),
            data_date=day,
            value=0.0,
            source_file="den.csv",
            line_number=3,
        ),
        _point(
            "ME-NUM",
            measured_at=datetime(2026, 11, 5, 0, 10, tzinfo=UTC),
            data_date=day,
            value=20.0,
            source_file="num.csv",
            line_number=4,
        ),
    ]

    rows = build_kpi_daily_aggregates(
        points,
        task_id=_TASK_ID,
        network_element_type=_NETWORK,
        source_rule_code=_RULE,
        scope_items=[
            _scope("ME-NUM"),
            _scope("ME-DEN"),
            _scope(
                "ME-RATE",
                role="derived",
                numerator_metric_id="ME-NUM",
                denominator_metric_id="ME-DEN",
            ),
        ],
        created_at=datetime(2026, 11, 18, tzinfo=UTC),
    )

    derived = next(row for row in rows if row.metric_resource_id == "ME-RATE")
    assert derived.data_date == day
    assert derived.raw_row_count == 6
    assert derived.point_count == 2
    assert derived.valid_count == 1
    assert derived.paired_count == 2
    assert derived.numerator_count == 2
    assert derived.denominator_count == 2
    assert derived.numerator_sum == 15.0
    assert derived.denominator_sum == 150.0
    assert derived.zero_denominator_count == 1
    assert derived.both_zero_count == 1
    assert derived.value_sum == 10.0
    assert derived.value_latest == 10.0
    assert derived.raw_pair_count == 1
    assert derived.raw_value_sum == 1500.0
    assert derived.raw_value_weight_sum == 150.0
    assert derived.source_files == ("den.csv", "num.csv")
