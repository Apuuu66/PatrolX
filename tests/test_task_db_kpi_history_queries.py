"""KPI 历史批量查询边界测试。"""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.models.db import TaskRecord, session_factory
from app.services import task_db
from tests.baseline_helpers import setup_env
from tests.kpi_history_helpers import write_daily_history


def _seed_task(
    task_id: str,
    *,
    device_id: str | None,
    completed_at: datetime | None,
    product: str | None = None,
    rule_network_element_type: str | None = None,
) -> None:
    now = completed_at or datetime(2026, 9, 10, 12, tzinfo=UTC)
    customer = {"device_id": device_id, "product": product} if device_id is not None else {"product": product}
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="local",
                status="completed" if completed_at is not None else "running",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer=customer,
                package_kind="inspection",
                rule_network_element_type=rule_network_element_type,
                stats={},
                created_at=now,
                completed_at=completed_at,
            )
        )
        session.commit()


def _record(task_id: str, measured_at: str, value: float) -> dict[str, object]:
    return {
        "task_id": task_id,
        "network_element_type": "UMF",
        "source_rule_code": "kpi.measurement_units",
        "measurement_unit_id": "MU",
        "metric_resource_id": "ME",
        "object_key": "pod-a",
        "period_minutes": 15,
        "measured_at": measured_at,
        "value": value,
        "source_file": "data.csv",
        "line_number": 1,
    }


def test_list_task_records_for_device_filters_before_python(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    completed = datetime(2026, 9, 10, 12, tzinfo=UTC)
    _seed_task(
        "task-a",
        device_id="device-a",
        completed_at=completed,
        product="UMF",
        rule_network_element_type="umf",
    )
    _seed_task("task-b", device_id="device-b", completed_at=completed)
    _seed_task("task-none", device_id=None, completed_at=completed)

    records = task_db.list_task_records_for_device("device-a")

    assert [record.task_id for record in records] == ["task-a"]
    assert records[0].device_id == "device-a"
    assert records[0].product == "UMF"
    assert records[0].rule_network_element_type == "UMF"


def test_list_daily_aggregate_task_ids_distinguishes_missing_task_data(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    completed = datetime(2026, 9, 10, 12, tzinfo=UTC)
    for task_id in ("task-a", "task-empty"):
        _seed_task(task_id, device_id="device-a", completed_at=completed)
    write_daily_history("task-a", [_record("task-a", "2026-09-10T10:00:00+00:00", 10)])

    task_ids = task_db.list_kpi_daily_aggregate_task_ids_v6(
        {"task-a", "task-empty"},
        network_element_type="UMF",
        source_rule_code="kpi.measurement_units",
    )

    assert task_ids == {"task-a"}


def test_batch_daily_aggregate_query_groups_tasks_and_applies_date_window(tmp_path, monkeypatch) -> None:
    setup_env(tmp_path, monkeypatch)
    completed = datetime(2026, 9, 10, 12, tzinfo=UTC)
    for task_id in ("task-a", "task-b", "task-c"):
        _seed_task(task_id, device_id="device-a", completed_at=completed)
    write_daily_history(
        "task-a",
        [
            _record("task-a", "2026-09-09T10:00:00+00:00", 10),
            _record("task-a", "2026-09-10T10:00:00+00:00", 11),
        ],
    )
    write_daily_history("task-b", [_record("task-b", "2026-09-10T10:00:00+00:00", 20)])
    write_daily_history("task-c", [_record("task-c", "2026-09-01T10:00:00+00:00", 30)])

    grouped = task_db.list_kpi_daily_aggregates_v6_for_tasks(
        {"task-a", "task-b", "task-c"},
        network_element_type="UMF",
        source_rule_code="kpi.measurement_units",
        measurement_unit_id="MU",
        metric_resource_id="ME",
        object_key="pod-a",
        period_minutes=15,
        start_date=date(2026, 9, 9),
        end_date=date(2026, 9, 10),
    )

    assert set(grouped) == {"task-a", "task-b"}
    assert [row["data_date"] for row in grouped["task-a"]] == [date(2026, 9, 9), date(2026, 9, 10)]
    assert [row["value_latest"] for row in grouped["task-b"]] == [20]
