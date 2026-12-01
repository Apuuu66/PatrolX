"""KPI v7 CSV 单次解析与三天窗口测试。"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from pathlib import Path

from app.services.kpi_v7 import parser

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
    container: str = "",
    start: str = "2026-09-18 09:00:00",
    period: int = 15,
    reliability: str = "Reliable",
    cause: str = "",
    cpu: object = 50,
) -> list[object]:
    return ["default", pod, container, start, "", period, reliability, cause, cpu, 40.0, 100.0, 0, 1]


def _parse(rows: list[list[object]], *, unit: str = "pod_metric_unit", period: int = 15) -> parser.ParsedTask:
    file = parser.parse_csv_bytes(
        _csv(rows),
        relative_path=f"kpi/{unit}_{period}_0_202609180000.csv",
        measurement_unit_id=unit,
        period_minutes=period,
    )
    return parser.parse_task_files([file])


def test_parses_object_identity_and_non_empty_values() -> None:
    task = _parse(
        [
            _row(pod="pod-a", container=""),
            _row(pod="pod-a", container="container-a"),
        ],
        unit="container_metric_unit",
    )
    assert task.window is not None
    assert [row.object_key for row in task.rows] == ["default/pod-a", "default/pod-a/container-a"]
    assert task.rows[0].value("CPU Max Usage(%)") == "50"
    assert task.rows[0].value("Session Count") == "1"
    assert task.rows[0].value("Failure Count") == "0"
    assert task.rows[0].value("Physical Memory Usage(%)") == "40.0"


def test_window_anchors_on_latest_reliable_empty_cause_valid_start_time() -> None:
    task = _parse(
        [
            _row(start="2026-09-18 09:00:00", cpu=10),
            _row(start="2026-09-17 08:00:00", cpu=20),
            _row(start="2026-09-15 23:00:00", cpu=99),  # 窗口外，应被丢弃
            _row(start="2026-09-18 23:00:00", reliability="Unreliable", cpu=99),  # 更晚但非 Reliable
            _row(start="2026-09-18 22:00:00", cause="SensorFault", cpu=99),  # 更晚但 Cause 非空
            _row(start="not-a-valid-time", cpu=99),  # 非法时间保留用于数据质量
        ]
    )
    assert task.window is not None
    assert task.window.anchor_at == datetime(2026, 9, 18, 9, 0, tzinfo=parser.WINDOW_TIMEZONE)
    assert task.window.anchor_date.isoformat() == "2026-09-18"
    assert task.window.start_date.isoformat() == "2026-09-16"
    assert task.window.end_date.isoformat() == "2026-09-18"
    assert task.window.start_at_utc == datetime(2026, 9, 15, 16, 0, tzinfo=UTC)
    assert task.window.end_at_utc == datetime(2026, 9, 18, 16, 0, tzinfo=UTC)
    assert len(task.rows) == 5
    assert all(row.start_at is None or row.start_at.date() >= datetime(2026, 9, 16).date() for row in task.rows)


def test_no_valid_start_time_has_no_window() -> None:
    task = _parse(
        [
            _row(start="not-a-valid-time"),
            _row(reliability="Unreliable"),
            _row(cause="SensorFault"),
        ]
    )
    assert task.window is None
    assert task.has_valid_start_time is False
    assert len(task.rows) == 3


def test_invalid_encoding_and_missing_required_column_are_isolated() -> None:
    invalid = parser.parse_csv_bytes(
        b"\xff\xfe\x00",
        relative_path="kpi/pod_metric_unit_15_0_bad.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
    )
    assert invalid.error is not None
    assert invalid.error.reason == "invalid_encoding"

    bad_header = parser.parse_csv_bytes(
        b"Namespace,Pod Name,StarTime,Period(Minute),Cause\n",
        relative_path="kpi/pod_metric_unit_15_0_header.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
    )
    assert bad_header.error is not None
    assert bad_header.error.reason == "file_parse_error"

    good = parser.parse_csv_bytes(
        _csv([_row()]),
        relative_path="kpi/pod_metric_unit_15_0_good.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
    )
    task = parser.parse_task_files([good, bad_header])
    assert task.window is not None
    assert len(task.rows) == 1
    assert [error.relative_path for error in task.source_errors] == ["kpi/pod_metric_unit_15_0_header.csv"]


def test_parses_vendor_pod_metadata_and_column_alias() -> None:
    text = "\n".join(
        [
            '"NE Type:UMF"',
            '"Measurement Unit Name:Pod Metric Unit"',
            '"POD","Reliability","Cause","StarTime","EndTime","Period(Minute)",'
            '"CPU Max Usage(%)","Physical Memory Usage(%)"',
            '"pod-a","Reliable"," ","2026-10-31 17:25:00+00:00","2026-10-31 17:30:00+00:00","5","8.5","20.0"',
        ]
    )
    file = parser.parse_csv_bytes(
        text.encode(),
        relative_path="kpi/ne331_Pod_Metric_Unit_5_0_202610251728.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=5,
    )
    task = parser.parse_task_files([file])
    assert file.error is None
    assert file.columns == (
        "Pod Name",
        "Reliability",
        "Cause",
        "StarTime",
        "EndTime",
        "Period(Minute)",
        "CPU Max Usage(%)",
        "Physical Memory Usage(%)",
    )
    assert task.rows[0].source_row == 4
    assert task.rows[0].namespace == "default"
    assert task.rows[0].pod_name == "pod-a"
    assert task.rows[0].object_key == "default/pod-a"
    assert task.rows[0].value("CPU Max Usage(%)") == "8.5"


def test_parses_vendor_container_metadata_and_object_identity() -> None:
    text = "\n".join(
        [
            '"NE Type:UMF"',
            '"Measurement Unit Name:Container Metric Unit"',
            '"Container Name","Reliability","Cause","StarTime","EndTime","Period(Minute)",'
            '"CPU Max Usage(%)","Physical Memory Usage(%)"',
            '"pod-a_container-a","Reliable"," ","2026-10-31 17:25:00+00:00",'
            '"2026-10-31 17:30:00+00:00","5","8.5","20.0"',
        ]
    )
    file = parser.parse_csv_bytes(
        text.encode(),
        relative_path="kpi/ne331_Container_Metric_Unit_5_0_202610251728.csv",
        measurement_unit_id="container_metric_unit",
        period_minutes=5,
    )
    task = parser.parse_task_files([file])
    assert file.error is None
    assert task.rows[0].namespace == "default"
    assert task.rows[0].pod_name == "pod-a"
    assert task.rows[0].container_name == "container-a"
    assert task.rows[0].object_key == "default/pod-a/container-a"
    assert task.rows[0].value("Physical Memory Usage(%)") == "20.0"


def test_parse_csv_path_reads_each_file_once(tmp_path: Path, monkeypatch) -> None:
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    first.write_bytes(_csv([_row(pod="pod-a")]))
    second.write_bytes(_csv([_row(pod="pod-b")]))
    original = parser._read_bytes
    reads: list[Path] = []

    def _record(path: Path) -> bytes:
        reads.append(path)
        return original(path)

    monkeypatch.setattr(parser, "_read_bytes", _record)
    files = [
        parser.parse_csv_path(
            first,
            relative_path="kpi/first.csv",
            measurement_unit_id="pod_metric_unit",
            period_minutes=15,
        ),
        parser.parse_csv_path(
            second,
            relative_path="kpi/second.csv",
            measurement_unit_id="pod_metric_unit",
            period_minutes=15,
        ),
    ]
    task = parser.parse_task_files(files)
    assert task.window is not None
    assert len(task.rows) == 2
    assert reads == [first, second]


def test_rule_version_is_frozen() -> None:
    assert parser.RULE_VERSION == "7.0.1"
