"""KPI 历史测试助手的日聚合语义测试。"""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.models.db import TaskRecord, session_factory
from app.services import task_db
from tests.baseline_helpers import setup_env
from tests.kpi_history_helpers import write_daily_history


def _seed_task(task_id: str) -> None:
    now = datetime(2026, 9, 10, 12, tzinfo=UTC)
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="local",
                status="completed",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={"device_id": "device-a"},
                package_kind="inspection",
                stats={},
                created_at=now,
                completed_at=now,
            )
        )
        session.commit()


def _record(
    *,
    measured_at: str,
    value: float,
    source_file: str = "daily.csv",
    line_number: int = 1,
) -> dict[str, object]:
    return {
        "task_id": "task-history-helper",
        "network_element_type": "UMF",
        "source_rule_code": "kpi.measurement_units",
        "measurement_unit_id": "MU",
        "metric_resource_id": "ME",
        "object_key": "pod-a",
        "period_minutes": 15,
        "measured_at": measured_at,
        "value": value,
        "source_file": source_file,
        "line_number": line_number,
    }


def test_write_daily_history_aggregates_same_identity_and_utc8_day(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task_id = "task-history-helper"
    _seed_task(task_id)
    write_daily_history(
        task_id,
        [
            _record(measured_at="2026-09-10T16:30:00+00:00", value=10, source_file="b.csv", line_number=2),
            _record(measured_at="2026-09-10T16:45:00+00:00", value=20, source_file="a.csv", line_number=1),
        ],
    )

    rows = task_db.list_kpi_daily_aggregates_v6(task_id, network_element_type="UMF")

    assert len(rows) == 1
    row = rows[0]
    assert row["data_date"] == date(2026, 9, 11)
    assert row["raw_row_count"] == 2
    assert row["point_count"] == 2
    assert row["valid_count"] == 2
    assert row["value_sum"] == 30
    assert row["value_min"] == 10
    assert row["value_max"] == 20
    assert row["value_latest"] == 20
    assert row["first_valid_at"] == datetime(2026, 9, 10, 16, 30, tzinfo=UTC)
    assert row["last_valid_at"] == datetime(2026, 9, 10, 16, 45, tzinfo=UTC)
    assert row["source_files"] == ["a.csv", "b.csv"]
    assert row["primary_source_file"] == "a.csv"


def test_write_daily_history_uses_utc8_calendar_boundary(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task_id = "task-history-helper"
    _seed_task(task_id)
    write_daily_history(
        task_id,
        [
            _record(measured_at="2026-09-10T15:59:59+00:00", value=1),
            _record(measured_at="2026-09-10T16:00:00+00:00", value=2),
        ],
    )

    rows = task_db.list_kpi_daily_aggregates_v6(task_id, network_element_type="UMF")

    assert [row["data_date"] for row in rows] == [date(2026, 9, 10), date(2026, 9, 11)]
    assert [row["valid_count"] for row in rows] == [1, 1]


def test_write_daily_history_uses_stable_latest_order(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task_id = "task-history-helper"
    _seed_task(task_id)
    write_daily_history(
        task_id,
        [
            _record(measured_at="2026-09-10T10:00:00+00:00", value=12, source_file="b.csv", line_number=2),
            _record(measured_at="2026-09-10T10:00:00+00:00", value=11, source_file="a.csv", line_number=9),
        ],
    )

    row = task_db.list_kpi_daily_aggregates_v6(task_id, network_element_type="UMF")[0]

    assert row["value_latest"] == 12
    assert row["primary_source_file"] == "b.csv"
    assert row["latest_point_order"] == "2026-09-10T10:00:00+00:00|b.csv|2|0"


def test_write_daily_history_replaces_all_task_rows(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    task_id = "task-history-helper"
    _seed_task(task_id)
    write_daily_history(
        task_id,
        [
            _record(measured_at="2026-09-09T10:00:00+00:00", value=9),
            _record(measured_at="2026-09-10T10:00:00+00:00", value=10),
        ],
    )
    write_daily_history(
        task_id,
        [_record(measured_at="2026-09-11T10:00:00+00:00", value=11)],
    )

    rows = task_db.list_kpi_daily_aggregates_v6(task_id, network_element_type="UMF")

    assert [row["data_date"] for row in rows] == [date(2026, 9, 11)]
    assert [row["value_latest"] for row in rows] == [11]
