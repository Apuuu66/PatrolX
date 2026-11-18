"""KPI 点文件存储的公共契约测试。"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from app.services.kpi_point_store import (
    KPI_POINT_SCHEMA,
    KpiPointStoreError,
    build_manifest_digest,
    build_point_fingerprint,
    normalize_kpi_point,
    resolve_task_relative_path,
    validate_kpi_manifest,
)


def _field(name: str, data_type: pa.DataType, *, nullable: bool = False) -> pa.Field:
    return pa.field(name, data_type, nullable=nullable)


def _expected_kpi_point_schema() -> pa.Schema:
    source_row = pa.struct(
        [
            _field("source_file", pa.string()),
            _field("line_number", pa.int64()),
            _field("column_index", pa.int32()),
            _field("column_name", pa.string()),
            _field("raw_value", pa.string()),
            _field("parsed_value", pa.float64(), nullable=True),
            _field("value_status", pa.string()),
            _field("time_status", pa.string()),
        ]
    )
    denominator_evidence = pa.struct(
        [
            _field("source_file", pa.string()),
            _field("line_number", pa.int64()),
            _field("column_index", pa.int32()),
            _field("column_name", pa.string()),
            _field("raw_value", pa.string()),
            _field("parsed_value", pa.float64(), nullable=True),
            _field("parse_status", pa.string()),
        ]
    )
    return pa.schema(
        [
            _field("task_id", pa.string()),
            _field("network_element_type", pa.string()),
            _field("source_rule_code", pa.string()),
            _field("rule_version", pa.string()),
            _field("measurement_unit_id", pa.string()),
            _field("metric_resource_id", pa.string()),
            _field("object_key", pa.string()),
            _field("period_minutes", pa.int32(), nullable=True),
            _field("data_date", pa.date32()),
            _field("measured_at", pa.timestamp("us", tz="UTC"), nullable=True),
            _field("measured_at_raw", pa.string()),
            _field("time_status", pa.string()),
            _field("value", pa.float64(), nullable=True),
            _field("value_raw", pa.string()),
            _field("value_status", pa.string()),
            _field("value_is_finite", pa.bool_()),
            _field("source_file", pa.string()),
            _field("line_number", pa.int64()),
            _field("column_index", pa.int32()),
            _field("source_rows", pa.list_(source_row)),
            _field("denominator_evidence", denominator_evidence, nullable=True),
            _field("fingerprint", pa.string()),
        ]
    )


def _point(**overrides: Any) -> dict[str, Any]:
    point: dict[str, Any] = {
        "task_id": "task-contract",
        "network_element_type": "CSP",
        "source_rule_code": "kpi.measurement_units",
        "rule_version": "1.4.0",
        "measurement_unit_id": "MU_CALL",
        "metric_resource_id": "ME_SUCCESS_RATE",
        "object_key": "device-001",
        "period_minutes": 15,
        "data_date": date(2000, 1, 1),
        "measured_at": datetime(2026, 11, 17, 8, 0, tzinfo=UTC),
        "measured_at_raw": "2026-11-17 16:00:00",
        "time_status": "valid",
        "value": 98.5,
        "value_raw": "98.5",
        "value_status": "valid",
        "value_is_finite": True,
        "source_file": "data/metrics.csv",
        "line_number": 12,
        "column_index": 4,
        "source_rows": [
            {
                "source_file": "data/metrics.csv",
                "line_number": 12,
                "column_index": 4,
                "column_name": "成功率A",
                "raw_value": "98.5",
                "parsed_value": 98.5,
                "value_status": "valid",
                "time_status": "valid",
            },
            {
                "source_file": "data/metrics.csv",
                "line_number": 12,
                "column_index": 5,
                "column_name": "成功率B",
                "raw_value": "98.5",
                "parsed_value": 98.5,
                "value_status": "valid",
                "time_status": "valid",
            },
        ],
        "denominator_evidence": None,
    }
    point.update(overrides)
    return point


def _manifest_file(
    *,
    data_date: str,
    min_measured_at: str,
    max_measured_at: str,
    sha256: str,
    row_count: int,
) -> dict[str, Any]:
    return {
        "file_id": f"file-{data_date}",
        "relative_path": (f"kpi/points/gen-a/file-{data_date}/data_date={data_date}/part-00000.parquet"),
        "partition": {
            "measurement_unit_id": "MU_CALL",
            "metric_resource_id": "ME_SUCCESS_RATE",
            "data_date": data_date,
        },
        "sha256": sha256,
        "byte_count": 128,
        "row_count": row_count,
        "row_group_count": 1,
        "min_measured_at": min_measured_at,
        "max_measured_at": max_measured_at,
        "min_object_key": "device-001",
        "max_object_key": "device-001",
    }


def _manifest() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "generation_id": "gen-a",
        "task_id": "task-contract",
        "network_element_type": "CSP",
        "source_rule_code": "kpi.measurement_units",
        "rule_version": "1.4.0",
        "created_at": "2026-11-17T00:00:00+00:00",
        "files": [
            _manifest_file(
                data_date="2026-11-17",
                min_measured_at="2026-11-17T00:00:00+00:00",
                max_measured_at="2026-11-17T23:55:00+00:00",
                sha256="a" * 64,
                row_count=1,
            ),
            _manifest_file(
                data_date="2026-11-18",
                min_measured_at="2026-11-18T00:00:00+00:00",
                max_measured_at="2026-11-18T23:55:00+00:00",
                sha256="b" * 64,
                row_count=2,
            ),
        ],
        "point_count": 3,
        "byte_count": 256,
        "min_measured_at": "2026-11-17T00:00:00+00:00",
        "max_measured_at": "2026-11-18T23:55:00+00:00",
    }


def _drop_path(payload: Any, path: tuple[str | int, ...]) -> None:
    current = payload
    for part in path[:-1]:
        current = current[part]
    del current[path[-1]]


def _reverse_mapping_keys(value: object) -> object:
    if isinstance(value, dict):
        return {key: _reverse_mapping_keys(item) for key, item in reversed(tuple(value.items()))}
    if isinstance(value, list):
        return [_reverse_mapping_keys(item) for item in value]
    return value


def test_kpi_point_schema_is_fixed_and_complete() -> None:
    assert KPI_POINT_SCHEMA.equals(_expected_kpi_point_schema(), check_metadata=False)


@pytest.mark.parametrize(
    ("measured_at", "time_status", "measured_at_raw", "expected_date", "expected_value_status"),
    [
        (
            datetime(2026, 11, 17, 15, 59, 59, 999999, tzinfo=UTC),
            "valid",
            "2026-11-17 23:59:59.999999",
            date(2026, 11, 17),
            "valid",
        ),
        (
            datetime(2026, 11, 17, 16, 0, tzinfo=UTC),
            "valid",
            "2026-11-18 00:00:00",
            date(2026, 11, 18),
            "valid",
        ),
        (None, "empty", "", date(1970, 1, 1), "invalid_time"),
        (None, "invalid", "not-a-timestamp", date(1970, 1, 1), "invalid_time"),
    ],
    ids=["utc8-day-end", "utc8-next-day", "empty-time-sentinel", "invalid-time-sentinel"],
)
def test_normalize_kpi_point_uses_utc8_date_and_time_status(
    measured_at: datetime | None,
    time_status: str,
    measured_at_raw: str,
    expected_date: date,
    expected_value_status: str,
) -> None:
    normalized = normalize_kpi_point(
        _point(
            measured_at=measured_at,
            measured_at_raw=measured_at_raw,
            time_status=time_status,
            value_status="valid",
        )
    )

    assert normalized["data_date"] == expected_date
    assert normalized["time_status"] == time_status
    assert normalized["value_status"] == expected_value_status
    if measured_at is None:
        assert normalized["measured_at"] is None


def test_manifest_contract_accepts_complete_payload() -> None:
    validate_kpi_manifest(_manifest())


@pytest.mark.parametrize(
    "missing_path",
    [
        ("schema_version",),
        ("generation_id",),
        ("task_id",),
        ("network_element_type",),
        ("source_rule_code",),
        ("rule_version",),
        ("created_at",),
        ("files",),
        ("point_count",),
        ("byte_count",),
        ("min_measured_at",),
        ("max_measured_at",),
        ("files", 0, "file_id"),
        ("files", 0, "relative_path"),
        ("files", 0, "partition"),
        ("files", 0, "partition", "measurement_unit_id"),
        ("files", 0, "partition", "metric_resource_id"),
        ("files", 0, "partition", "data_date"),
        ("files", 0, "sha256"),
        ("files", 0, "byte_count"),
        ("files", 0, "row_count"),
        ("files", 0, "row_group_count"),
        ("files", 0, "min_measured_at"),
        ("files", 0, "max_measured_at"),
        ("files", 0, "min_object_key"),
        ("files", 0, "max_object_key"),
    ],
    ids=lambda path: ".".join(str(part) for part in path),
)
def test_manifest_contract_requires_every_published_field(
    missing_path: tuple[str | int, ...],
) -> None:
    manifest = _manifest()
    _drop_path(manifest, missing_path)

    with pytest.raises(KpiPointStoreError) as caught:
        validate_kpi_manifest(manifest)

    assert caught.value.reason == "file_corrupt"


def test_manifest_digest_is_stable_for_reordered_and_relocated_logical_input() -> None:
    manifest = _manifest()
    relocated = _manifest()
    relocated["generation_id"] = "gen-b"
    relocated["created_at"] = "2026-11-18T12:34:56+00:00"
    for item in relocated["files"]:
        item["relative_path"] = item["relative_path"].replace("kpi/points/gen-a/", "kpi/points/gen-b/")
    relocated["files"].reverse()
    relocated = _reverse_mapping_keys(relocated)

    digest = build_manifest_digest(manifest)

    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert build_manifest_digest(relocated) == digest


@pytest.mark.parametrize(
    ("changed_path", "changed_value"),
    [
        (("schema_version",), 2),
        (("rule_version",), "2.0.0"),
        (("files", 0, "sha256"), "c" * 64),
        (("files", 0, "byte_count"), 129),
        (("files", 0, "row_count"), 2),
        (("files", 0, "partition", "data_date"), "2026-11-19"),
    ],
    ids=["schema-version", "rule-version", "file-hash", "file-size", "row-count", "partition"],
)
def test_manifest_digest_changes_for_logical_or_file_summary_changes(
    changed_path: tuple[str | int, ...],
    changed_value: object,
) -> None:
    manifest = _manifest()
    changed = _manifest()
    current: Any = changed
    for part in changed_path[:-1]:
        current = current[part]
    current[changed_path[-1]] = changed_value

    assert build_manifest_digest(changed) != build_manifest_digest(manifest)


def test_task_relative_path_resolves_valid_path(tmp_path: Path) -> None:
    task_root = tmp_path / "output" / "task-contract"
    relative_path = "kpi/points/gen-a/file-a/data_date=2026-11-17/part-00000.parquet"
    expected = task_root / relative_path
    expected.parent.mkdir(parents=True)
    expected.write_bytes(b"synthetic")

    resolved = resolve_task_relative_path(task_root, relative_path)

    assert resolved == expected.resolve()
    assert resolved.is_relative_to(task_root.resolve())


@pytest.mark.parametrize(
    "relative_path",
    [
        "../escape.parquet",
        "kpi/points/gen-a/../../escape.parquet",
        "/tmp/escape.parquet",
        "kpi/points/gen-a/part\x00-00000.parquet",
    ],
    ids=["parent", "nested-parent", "absolute", "nul"],
)
def test_task_relative_path_rejects_unsafe_paths(tmp_path: Path, relative_path: str) -> None:
    task_root = tmp_path / "output" / "task-contract"
    task_root.mkdir(parents=True)

    with pytest.raises(KpiPointStoreError) as caught:
        resolve_task_relative_path(task_root, relative_path)

    assert caught.value.reason == "file_corrupt"


def test_task_relative_path_rejects_symlink_escape(tmp_path: Path) -> None:
    task_root = tmp_path / "output" / "task-contract"
    outside = tmp_path / "outside"
    task_root.mkdir(parents=True)
    outside.mkdir()
    (outside / "part-00000.parquet").write_bytes(b"synthetic")
    (task_root / "kpi").symlink_to(outside, target_is_directory=True)

    with pytest.raises(KpiPointStoreError) as caught:
        resolve_task_relative_path(task_root, "kpi/part-00000.parquet")

    assert caught.value.reason == "file_corrupt"


def test_point_fingerprint_is_canonical_but_preserves_ordered_source_evidence() -> None:
    point = _point()
    fingerprint = build_point_fingerprint(point)

    assert re.fullmatch(r"[0-9a-f]{64}", fingerprint)
    assert build_point_fingerprint(_reverse_mapping_keys(point)) == fingerprint

    reordered_evidence = _point()
    reordered_evidence["source_rows"] = list(reversed(reordered_evidence["source_rows"]))
    assert build_point_fingerprint(reordered_evidence) != fingerprint
