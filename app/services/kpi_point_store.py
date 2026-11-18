"""KPI 原始点的任务级 Parquet 存储、读取与 CSV 流式构建。"""

from __future__ import annotations

import csv
import hashlib
import heapq
import json
import math
import os
import re
import shutil
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

UTC_PLUS_8 = timezone(timedelta(hours=8), name="UTC+08:00")
KPI_POINT_SENTINEL_DATE = date(1970, 1, 1)
KPI_POINT_SCHEMA_VERSION = 1
KPI_POINT_ROW_GROUP_SIZE = 32_768
KPI_POINT_WRITE_BATCH_SIZE = 4_096
KPI_POINT_READ_BATCH_SIZE = 1_024
KPI_POINT_SCAN_BUDGET_NUMERATOR = 11
KPI_POINT_SCAN_BUDGET_DENOMINATOR = 10
KPI_POINT_SORT_COLUMNS = (
    "data_date",
    "object_key",
    "period_minutes",
    "measured_at",
    "source_file",
    "line_number",
    "column_index",
)
_ALLOWED_TIME_STATUSES = frozenset({"valid", "empty", "invalid"})
_ALLOWED_VALUE_STATUSES = frozenset({"valid", "empty", "zero_denominator", "parse_error", "non_finite", "invalid_time"})
_MANIFEST_REQUIRED_KEYS = (
    "schema_version",
    "generation_id",
    "task_id",
    "network_element_type",
    "source_rule_code",
    "rule_version",
    "created_at",
    "files",
    "point_count",
    "byte_count",
    "min_measured_at",
    "max_measured_at",
)
_MANIFEST_FILE_REQUIRED_KEYS = (
    "file_id",
    "relative_path",
    "partition",
    "sha256",
    "byte_count",
    "row_count",
    "row_group_count",
    "min_measured_at",
    "max_measured_at",
    "min_object_key",
    "max_object_key",
)
_MANIFEST_PARTITION_REQUIRED_KEYS = (
    "measurement_unit_id",
    "metric_resource_id",
    "data_date",
)
_MISSING = object()


def _field(name: str, data_type: pa.DataType, *, nullable: bool = False) -> pa.Field:
    return pa.field(name, data_type, nullable=nullable)


_SOURCE_ROW_SCHEMA = pa.struct(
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
_DENOMINATOR_EVIDENCE_SCHEMA = pa.struct(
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
KPI_POINT_SCHEMA = pa.schema(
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
        _field("source_rows", pa.list_(_SOURCE_ROW_SCHEMA)),
        _field("denominator_evidence", _DENOMINATOR_EVIDENCE_SCHEMA, nullable=True),
        _field("fingerprint", pa.string()),
    ]
)


class KpiPointStoreError(Exception):
    """KPI 点存储的可分类错误。"""

    def __init__(
        self,
        reason: str,
        message: str,
        *,
        detail: Mapping[str, object] | None = None,
        retryable: bool | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.detail = dict(detail or {})
        self.retryable = (reason == "read_failed") if retryable is None else retryable
        self.code = code or f"kpi_point_{reason}"


@dataclass(frozen=True, slots=True)
class SourceError:
    """单文件或单行解析失败的隔离记录。"""

    source_file: str
    reason: str
    detail: str
    line_number: int | None = None


@dataclass(frozen=True, slots=True)
class PointSource:
    """一个 CSV 来源文件及其所属测量单元。"""

    source_file: str
    path: str | Path
    measurement_unit_id: str
    measurement_unit_name: str
    alias_groups: Mapping[str, Sequence[str]] | None = None


@dataclass(frozen=True, slots=True)
class PointFile:
    """generation 中一个已发布 Parquet 文件的清单项。"""

    file_id: str
    relative_path: str
    partition: dict[str, str]
    sha256: str
    byte_count: int
    row_count: int
    row_group_count: int
    min_measured_at: str | None
    max_measured_at: str | None
    min_object_key: str | None
    max_object_key: str | None

    @classmethod
    def from_manifest(cls, payload: Mapping[str, object]) -> PointFile:
        partition = payload["partition"]
        if not isinstance(partition, Mapping):
            raise KpiPointStoreError("file_corrupt", "manifest 文件分区格式非法")
        return cls(
            file_id=str(payload["file_id"]),
            relative_path=str(payload["relative_path"]),
            partition={str(key): str(value) for key, value in partition.items()},
            sha256=str(payload["sha256"]),
            byte_count=int(payload["byte_count"]),
            row_count=int(payload["row_count"]),
            row_group_count=int(payload["row_group_count"]),
            min_measured_at=(None if payload["min_measured_at"] is None else str(payload["min_measured_at"])),
            max_measured_at=(None if payload["max_measured_at"] is None else str(payload["max_measured_at"])),
            min_object_key=(None if payload["min_object_key"] is None else str(payload["min_object_key"])),
            max_object_key=(None if payload["max_object_key"] is None else str(payload["max_object_key"])),
        )

    def to_manifest(self) -> dict[str, object]:
        return {
            "file_id": self.file_id,
            "relative_path": self.relative_path,
            "partition": dict(self.partition),
            "sha256": self.sha256,
            "byte_count": self.byte_count,
            "row_count": self.row_count,
            "row_group_count": self.row_group_count,
            "min_measured_at": self.min_measured_at,
            "max_measured_at": self.max_measured_at,
            "min_object_key": self.min_object_key,
            "max_object_key": self.max_object_key,
        }


@dataclass(frozen=True, slots=True)
class PointGeneration:
    """一次不可变 KPI 点 generation 的清单和提交元数据。"""

    generation_id: str
    manifest_path: str
    manifest_digest: str
    point_count: int
    file_count: int
    byte_count: int
    files: tuple[PointFile, ...]
    schema_version: int
    task_id: str
    network_element_type: str
    source_rule_code: str
    rule_version: str
    created_at: str
    min_measured_at: str | None
    max_measured_at: str | None
    errors: tuple[SourceError, ...] = ()


@dataclass(frozen=True, slots=True)
class ParquetWriteResult:
    """PointParquetWriter 关闭后重新校验得到的物理文件摘要。"""

    path: Path
    sha256: str
    byte_count: int
    row_count: int
    row_group_count: int
    min_measured_at: datetime | None
    max_measured_at: datetime | None
    min_object_key: str | None
    max_object_key: str | None


@dataclass(frozen=True, slots=True)
class EvidenceReadStats:
    """证据读取的文件、行组和扫描预算统计。"""

    selected_files: int
    selected_row_groups: int
    scanned_rows: int
    required_rows: int

    @property
    def scan_ratio(self) -> float:
        if self.required_rows == 0:
            return 0.0 if self.scanned_rows == 0 else math.inf
        return self.scanned_rows / self.required_rows

    @property
    def within_budget(self) -> bool:
        return (
            self.scanned_rows * KPI_POINT_SCAN_BUDGET_DENOMINATOR
            <= self.required_rows * KPI_POINT_SCAN_BUDGET_NUMERATOR
        )


@dataclass(frozen=True, slots=True)
class EvidenceReadResult:
    """按需读取的证据行及其读取预算。"""

    points: tuple[dict[str, Any], ...]
    stats: EvidenceReadStats
    selected_paths: tuple[str, ...] = ()

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.points)


def _json_default(value: object) -> object:
    """把点与清单中的稳定类型交给 JSON 编码器，避免递归复制整个载荷。"""
    if isinstance(value, datetime):
        normalized = value if value.tzinfo is not None else value.replace(tzinfo=UTC_PLUS_8)
        return normalized.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    raise TypeError(f"不支持 canonical JSON 类型: {type(value).__name__}")


def _canonical_json_bytes(payload: object) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=True,
        default=_json_default,
    ).encode("utf-8")


def _canonical_sha256(payload: object) -> str:
    return hashlib.sha256(_canonical_json_bytes(payload)).hexdigest()


def build_point_fingerprint(point: Mapping[str, object]) -> str:
    """按完整逻辑事实生成稳定 SHA-256；有序 source_rows 参与指纹。"""
    payload = {key: value for key, value in point.items() if key != "fingerprint"}
    return _canonical_sha256(payload)


def _parse_datetime_value(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC_PLUS_8)
    text = str(value).strip()
    if not text:
        return None
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC_PLUS_8)


def _utc_datetime(value: object) -> datetime | None:
    parsed = _parse_datetime_value(value)
    return None if parsed is None else parsed.astimezone(UTC)


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    return date.fromisoformat(text)


def _utc8_date(measured_at: datetime) -> date:
    return measured_at.astimezone(UTC_PLUS_8).date()


def _normalize_source_row(row: Mapping[str, object], *, default_time_status: str) -> dict[str, object]:
    parsed_value = row.get("parsed_value")
    parsed_number = float(parsed_value) if parsed_value is not None else None
    value_status = str(row.get("value_status") or ("valid" if parsed_number is not None else "empty"))
    time_status = str(row.get("time_status") or default_time_status)
    if time_status not in _ALLOWED_TIME_STATUSES:
        time_status = default_time_status
    return {
        "source_file": str(row.get("source_file") or ""),
        "line_number": int(row.get("line_number") or 0),
        "column_index": int(row.get("column_index") or 0),
        "column_name": str(row.get("column_name") or ""),
        "raw_value": str(row.get("raw_value") or ""),
        "parsed_value": parsed_number,
        "value_status": value_status,
        "time_status": time_status,
    }


def _normalize_denominator_evidence(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise KpiPointStoreError("file_corrupt", "分母证据必须是对象")
    parsed_value = value.get("parsed_value")
    return {
        "source_file": str(value.get("source_file") or ""),
        "line_number": int(value.get("line_number") or 0),
        "column_index": int(value.get("column_index") or 0),
        "column_name": str(value.get("column_name") or ""),
        "raw_value": str(value.get("raw_value") or ""),
        "parsed_value": float(parsed_value) if parsed_value is not None else None,
        "parse_status": str(value.get("parse_status") or "empty"),
    }


def normalize_kpi_point(point: Mapping[str, object]) -> dict[str, object]:
    """补齐派生时间字段并规范为固定 Arrow Schema 可写入的 UTC 点。"""
    required = (
        "task_id",
        "network_element_type",
        "source_rule_code",
        "rule_version",
        "measurement_unit_id",
        "metric_resource_id",
        "object_key",
        "measured_at_raw",
        "value_raw",
        "source_file",
        "line_number",
        "column_index",
    )
    missing = [name for name in required if name not in point]
    if missing:
        raise KpiPointStoreError("file_corrupt", f"KPI 点缺少字段: {', '.join(missing)}")

    measured_at = _utc_datetime(point.get("measured_at"))
    measured_at_raw = str(point.get("measured_at_raw") or "")
    time_status = str(point.get("time_status") or "")
    if measured_at is not None:
        time_status = "valid"
    elif time_status not in {"empty", "invalid"}:
        time_status = "empty" if not measured_at_raw.strip() else "invalid"
    if time_status == "valid" and measured_at is None:
        time_status = "empty" if not measured_at_raw.strip() else "invalid"

    value = point.get("value")
    numeric_value = float(value) if value is not None else None
    value_status = str(point.get("value_status") or "")
    if value_status not in _ALLOWED_VALUE_STATUSES:
        if numeric_value is None:
            value_status = "empty"
        elif math.isfinite(numeric_value):
            value_status = "valid"
        else:
            value_status = "non_finite"
    if time_status != "valid" and numeric_value is not None and value_status == "valid":
        value_status = "invalid_time"

    period_value = point.get("period_minutes")
    period_minutes = None if period_value is None else int(period_value)
    source_rows_value = point.get("source_rows") or []
    if not isinstance(source_rows_value, Sequence) or isinstance(source_rows_value, (str, bytes)):
        raise KpiPointStoreError("file_corrupt", "source_rows 必须是数组")
    source_rows = [
        _normalize_source_row(row, default_time_status=time_status)
        for row in source_rows_value
        if isinstance(row, Mapping)
    ]

    normalized: dict[str, object] = {
        "task_id": str(point["task_id"]),
        "network_element_type": str(point["network_element_type"]),
        "source_rule_code": str(point["source_rule_code"]),
        "rule_version": str(point["rule_version"]),
        "measurement_unit_id": str(point["measurement_unit_id"]),
        "metric_resource_id": str(point["metric_resource_id"]),
        "object_key": str(point["object_key"]),
        "period_minutes": period_minutes,
        "data_date": (
            _utc8_date(measured_at) if measured_at is not None and time_status == "valid" else KPI_POINT_SENTINEL_DATE
        ),
        "measured_at": measured_at if time_status == "valid" else None,
        "measured_at_raw": measured_at_raw,
        "time_status": time_status,
        "value": numeric_value,
        "value_raw": str(point.get("value_raw") or ""),
        "value_status": value_status,
        "value_is_finite": bool(numeric_value is not None and math.isfinite(numeric_value)),
        "source_file": str(point["source_file"]),
        "line_number": int(point["line_number"]),
        "column_index": int(point["column_index"]),
        "source_rows": source_rows,
        "denominator_evidence": _normalize_denominator_evidence(point.get("denominator_evidence")),
    }
    normalized["fingerprint"] = build_point_fingerprint(normalized)
    return normalized


def _require_mapping_keys(payload: Mapping[str, object], keys: Sequence[str], context: str) -> None:
    missing = [key for key in keys if key not in payload]
    if missing:
        raise KpiPointStoreError("file_corrupt", f"{context} 缺少字段: {', '.join(missing)}")


def _require_int(value: object, context: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise KpiPointStoreError("file_corrupt", f"{context} 必须是非负整数")
    return value


def _validate_manifest_file_path(relative_path: object, *, generation_id: str, file_id: str, data_date: str) -> None:
    text = str(relative_path)
    if "\x00" in text or "\\" in text:
        raise KpiPointStoreError("file_corrupt", "manifest 文件路径非法")
    path = PurePosixPath(text)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise KpiPointStoreError("file_corrupt", "manifest 文件路径非法")
    expected = (
        len(path.parts) == 6
        and path.parts[0] == "kpi"
        and path.parts[1] == "points"
        and path.parts[2] == generation_id
        and path.parts[3] == file_id
        and path.parts[4] == f"data_date={data_date}"
        and path.parts[5] == "part-00000.parquet"
    )
    if not expected:
        raise KpiPointStoreError("file_corrupt", "manifest 文件路径不符合固定布局")


def _validate_timestamp_field(value: object, context: str) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = _utc_datetime(value)
    except (TypeError, ValueError) as exc:
        raise KpiPointStoreError("file_corrupt", f"{context} 时间格式非法") from exc
    if parsed is None:
        raise KpiPointStoreError("file_corrupt", f"{context} 时间格式非法")
    return parsed


def validate_kpi_manifest(
    manifest: Mapping[str, object],
    expected_files: Iterable[Mapping[str, object] | object] | None = None,
    *,
    sqlite_files: Iterable[Mapping[str, object] | object] | None = None,
    expected_point_count: int | None = None,
) -> None:
    """校验 manifest 结构、聚合值和可选 SQLite 文件清单一致性。"""
    if not isinstance(manifest, Mapping):
        raise KpiPointStoreError("file_corrupt", "manifest 必须是对象")
    _require_mapping_keys(manifest, _MANIFEST_REQUIRED_KEYS, "manifest")
    if manifest["schema_version"] != KPI_POINT_SCHEMA_VERSION:
        raise KpiPointStoreError("file_corrupt", "manifest schema_version 非法")
    generation_id = str(manifest["generation_id"])
    _validate_safe_component(generation_id, "generation_id")
    for key in ("task_id", "network_element_type", "source_rule_code", "rule_version"):
        if not str(manifest[key]).strip():
            raise KpiPointStoreError("file_corrupt", f"manifest {key} 不能为空")
    _validate_timestamp_field(manifest["created_at"], "manifest.created_at")

    files_value = manifest["files"]
    if not isinstance(files_value, list):
        raise KpiPointStoreError("file_corrupt", "manifest files 必须是数组")
    point_count = _require_int(manifest["point_count"], "manifest.point_count")
    byte_count = _require_int(manifest["byte_count"], "manifest.byte_count")
    if expected_point_count is not None and point_count != expected_point_count:
        raise KpiPointStoreError("file_corrupt", "manifest point_count 与预期不一致")

    total_rows = 0
    total_bytes = 0
    measured_times: list[datetime] = []
    normalized_files: list[dict[str, object]] = []
    seen_paths: set[str] = set()
    for index, raw_file in enumerate(files_value):
        if not isinstance(raw_file, Mapping):
            raise KpiPointStoreError("file_corrupt", f"manifest files[{index}] 必须是对象")
        _require_mapping_keys(raw_file, _MANIFEST_FILE_REQUIRED_KEYS, f"manifest files[{index}]")
        file_id = str(raw_file["file_id"])
        _validate_safe_component(file_id, f"files[{index}].file_id")
        partition = raw_file["partition"]
        if not isinstance(partition, Mapping):
            raise KpiPointStoreError("file_corrupt", f"manifest files[{index}].partition 必须是对象")
        _require_mapping_keys(
            partition,
            _MANIFEST_PARTITION_REQUIRED_KEYS,
            f"manifest files[{index}].partition",
        )
        for key in ("measurement_unit_id", "metric_resource_id"):
            if not str(partition[key]).strip():
                raise KpiPointStoreError("file_corrupt", f"manifest files[{index}].partition.{key} 不能为空")
        if "measurement_unit_name" in partition and not str(partition["measurement_unit_name"]).strip():
            raise KpiPointStoreError(
                "file_corrupt",
                f"manifest files[{index}].partition.measurement_unit_name 不能为空",
            )
        data_date_text = str(partition["data_date"])
        try:
            parsed_date = date.fromisoformat(data_date_text)
        except ValueError as exc:
            raise KpiPointStoreError("file_corrupt", "manifest 分区日期非法") from exc
        relative_path = str(raw_file["relative_path"])
        if relative_path in seen_paths:
            raise KpiPointStoreError("file_corrupt", "manifest 文件路径重复")
        seen_paths.add(relative_path)
        _validate_manifest_file_path(
            relative_path,
            generation_id=generation_id,
            file_id=file_id,
            data_date=data_date_text,
        )
        sha256 = str(raw_file["sha256"])
        if re.fullmatch(r"[0-9a-fA-F]{64}", sha256) is None:
            raise KpiPointStoreError("file_corrupt", "manifest 文件 sha256 非法")
        row_count = _require_int(raw_file["row_count"], f"manifest files[{index}].row_count", minimum=1)
        row_group_count = _require_int(
            raw_file["row_group_count"],
            f"manifest files[{index}].row_group_count",
            minimum=1,
        )
        file_bytes = _require_int(raw_file["byte_count"], f"manifest files[{index}].byte_count", minimum=1)
        file_min_at = _validate_timestamp_field(raw_file["min_measured_at"], f"manifest files[{index}].min_measured_at")
        file_max_at = _validate_timestamp_field(raw_file["max_measured_at"], f"manifest files[{index}].max_measured_at")
        if (file_min_at is None) != (file_max_at is None):
            raise KpiPointStoreError("file_corrupt", "manifest 文件测量时间范围不完整")
        if file_min_at is not None and file_max_at is not None and file_min_at > file_max_at:
            raise KpiPointStoreError("file_corrupt", "manifest 文件测量时间范围倒置")
        if file_min_at is not None:
            measured_times.extend((file_min_at, file_max_at))
        min_object = raw_file["min_object_key"]
        max_object = raw_file["max_object_key"]
        if (min_object is None) != (max_object is None):
            raise KpiPointStoreError("file_corrupt", "manifest 文件对象范围不完整")
        normalized_files.append(
            {
                "file_id": file_id,
                "relative_path": relative_path,
                "partition": {str(key): str(value) for key, value in partition.items()},
                "sha256": sha256.lower(),
                "byte_count": file_bytes,
                "row_count": row_count,
                "row_group_count": row_group_count,
                "min_measured_at": None if file_min_at is None else file_min_at.isoformat(),
                "max_measured_at": None if file_max_at is None else file_max_at.isoformat(),
                "min_object_key": None if min_object is None else str(min_object),
                "max_object_key": None if max_object is None else str(max_object),
            }
        )
        total_rows += row_count
        total_bytes += file_bytes
        if parsed_date == KPI_POINT_SENTINEL_DATE and file_min_at is not None:
            # 哨兵分区只装载空/非法时间；同一文件仍可包含其他非法时间，但不允许合法时间。
            raise KpiPointStoreError("file_corrupt", "1970-01-01 哨兵分区不能包含有效测量时间")

    if not files_value:
        if point_count != 0 or byte_count != 0:
            raise KpiPointStoreError("file_corrupt", "空 generation 的点数和字节数必须为 0")
        if manifest["min_measured_at"] is not None or manifest["max_measured_at"] is not None:
            raise KpiPointStoreError("file_corrupt", "空 generation 不得包含测量时间范围")
    else:
        if total_rows != point_count:
            raise KpiPointStoreError("file_corrupt", "manifest point_count 与文件行数不一致")
        if total_bytes != byte_count:
            raise KpiPointStoreError("file_corrupt", "manifest byte_count 与文件字节数不一致")
        top_min = _validate_timestamp_field(manifest["min_measured_at"], "manifest.min_measured_at")
        top_max = _validate_timestamp_field(manifest["max_measured_at"], "manifest.max_measured_at")
        if measured_times:
            if top_min != min(measured_times) or top_max != max(measured_times):
                raise KpiPointStoreError("file_corrupt", "manifest 顶层时间范围与文件不一致")
        elif top_min is not None or top_max is not None:
            raise KpiPointStoreError("file_corrupt", "manifest 顶层时间范围应为空")

    supplied_files = sqlite_files if sqlite_files is not None else expected_files
    if supplied_files is not None:
        expected_payloads: list[dict[str, object]] = []
        for item in supplied_files:
            expected_payloads.append(_file_mapping(item))
        if len(expected_payloads) != len(normalized_files):
            raise KpiPointStoreError("file_corrupt", "manifest 文件数与 SQLite 清单不一致")
        actual_by_path = {str(item["relative_path"]): item for item in normalized_files}
        for expected in expected_payloads:
            path = str(expected.get("relative_path") or "")
            actual = actual_by_path.get(path)
            if actual is None:
                raise KpiPointStoreError("file_corrupt", "manifest 文件与 SQLite 清单不一致")
            for key in _MANIFEST_FILE_REQUIRED_KEYS:
                if key == "partition":
                    expected_partition = expected.get("partition")
                    if not isinstance(expected_partition, Mapping):
                        raise KpiPointStoreError("file_corrupt", "SQLite 文件分区格式非法")
                    expected_partition_payload = {str(name): str(value) for name, value in expected_partition.items()}
                    actual_partition_payload = actual["partition"]
                    if any(
                        expected_partition_payload.get(name) != actual_partition_payload.get(name)
                        for name in _MANIFEST_PARTITION_REQUIRED_KEYS
                    ):
                        raise KpiPointStoreError("file_corrupt", "manifest 分区与 SQLite 清单不一致")
                    if "measurement_unit_name" in expected_partition_payload and expected_partition_payload[
                        "measurement_unit_name"
                    ] != actual_partition_payload.get("measurement_unit_name"):
                        raise KpiPointStoreError("file_corrupt", "manifest 分区与 SQLite 清单不一致")
                    continue
                actual_value = actual[key]
                expected_value = _canonical_value(expected.get(key))
                if _canonical_value(actual_value) != expected_value:
                    raise KpiPointStoreError("file_corrupt", f"manifest 字段 {key} 与 SQLite 清单不一致")


def _canonical_value(value: object) -> object:
    if isinstance(value, datetime):
        normalized = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return normalized.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _canonical_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    return value


def _file_mapping(value: Mapping[str, object] | object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    names = (*_MANIFEST_FILE_REQUIRED_KEYS,)
    result: dict[str, object] = {}
    for name in names:
        if not hasattr(value, name):
            raise KpiPointStoreError("file_corrupt", f"SQLite 文件记录缺少字段: {name}")
        result[name] = getattr(value, name)
    return result


def build_manifest_digest(manifest: Mapping[str, object]) -> str:
    """生成与目录、generation id、文件顺序和创建时间无关的清单摘要。"""
    files_value = manifest.get("files") or []
    files: list[dict[str, object]] = []
    if isinstance(files_value, Iterable) and not isinstance(files_value, (str, bytes, Mapping)):
        for raw_file in files_value:
            if not isinstance(raw_file, Mapping):
                continue
            partition = raw_file.get("partition")
            files.append(
                {
                    "partition": dict(partition) if isinstance(partition, Mapping) else partition,
                    "sha256": str(raw_file.get("sha256") or "").lower(),
                    "byte_count": raw_file.get("byte_count"),
                    "row_count": raw_file.get("row_count"),
                    "row_group_count": raw_file.get("row_group_count"),
                    "min_measured_at": _canonical_value(raw_file.get("min_measured_at")),
                    "max_measured_at": _canonical_value(raw_file.get("max_measured_at")),
                    "min_object_key": raw_file.get("min_object_key"),
                    "max_object_key": raw_file.get("max_object_key"),
                }
            )
    files.sort(key=lambda item: _canonical_json_bytes(item))
    payload = {
        "schema_version": manifest.get("schema_version"),
        "task_id": manifest.get("task_id"),
        "network_element_type": manifest.get("network_element_type"),
        "source_rule_code": manifest.get("source_rule_code"),
        "rule_version": manifest.get("rule_version"),
        "measurement_unit_id": manifest.get("measurement_unit_id"),
        "files": files,
        "point_count": manifest.get("point_count"),
        "byte_count": manifest.get("byte_count"),
        "min_measured_at": _canonical_value(manifest.get("min_measured_at")),
        "max_measured_at": _canonical_value(manifest.get("max_measured_at")),
    }
    measurement_unit_ids = manifest.get("measurement_unit_ids")
    if measurement_unit_ids is not None:
        payload["measurement_unit_ids"] = sorted(str(item) for item in measurement_unit_ids)
    return _canonical_sha256(payload)


def _validate_safe_component(value: str, field_name: str) -> None:
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value or value.startswith("."):
        raise KpiPointStoreError("file_corrupt", f"{field_name} 不是安全的单路径段")


def resolve_task_relative_path(task_root: str | Path, relative_path: str | Path) -> Path:
    """解析任务根下相对路径，拒绝绝对路径、父目录和任何 symlink 组件。"""
    text = str(relative_path)
    if not text or "\x00" in text or "\\" in text:
        raise KpiPointStoreError("file_corrupt", "任务相对路径非法")
    pure = PurePosixPath(text)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise KpiPointStoreError("file_corrupt", "任务相对路径非法")

    root = Path(task_root)
    if root.is_symlink():
        raise KpiPointStoreError("file_corrupt", "任务根路径不得是 symlink")
    try:
        resolved_root = root.resolve(strict=False)
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "任务根路径解析失败", retryable=True) from exc
    if resolved_root.exists() and not resolved_root.is_dir():
        raise KpiPointStoreError("file_corrupt", "任务根路径不是目录")

    candidate = resolved_root
    for part in pure.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise KpiPointStoreError("file_corrupt", "任务相对路径经过 symlink")
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "任务相对路径解析失败", retryable=True) from exc
    if not resolved.is_relative_to(resolved_root):
        raise KpiPointStoreError("file_corrupt", "任务相对路径逃逸任务根")
    return resolved


def validate_task_relative_path(task_root: str | Path, relative_path: str | Path) -> Path:
    """`resolve_task_relative_path` 的兼容公共别名。"""
    return resolve_task_relative_path(task_root, relative_path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
    except FileNotFoundError as exc:
        raise KpiPointStoreError("file_missing", "KPI 点文件不存在", detail={"file": path.name}) from exc
    except OSError as exc:
        raise KpiPointStoreError(
            "read_failed",
            "KPI 点文件读取失败",
            detail={"file": path.name},
            retryable=True,
        ) from exc
    return digest.hexdigest()


def _fsync_file(path: Path) -> None:
    try:
        with path.open("rb+") as handle:
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "KPI 点文件 fsync 失败", retryable=True) from exc


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "目录打开失败", retryable=True) from exc
    try:
        os.fsync(descriptor)
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "目录 fsync 失败", retryable=True) from exc
    finally:
        os.close(descriptor)


class PointParquetWriter:
    """有界缓冲、固定 Schema 的 zstd Parquet 写入器。"""

    def __init__(
        self,
        path: str | Path,
        *,
        schema: pa.Schema = KPI_POINT_SCHEMA,
        compression: str = "zstd",
        row_group_size: int = KPI_POINT_ROW_GROUP_SIZE,
    ) -> None:
        if compression != "zstd":
            raise ValueError("KPI 点文件必须使用 zstd 压缩")
        if not schema.equals(KPI_POINT_SCHEMA, check_metadata=False):
            raise ValueError("KPI 点文件必须使用固定 Arrow Schema")
        if not isinstance(row_group_size, int) or row_group_size < 1 or row_group_size > KPI_POINT_ROW_GROUP_SIZE:
            raise ValueError(f"row_group_size 必须在 1..{KPI_POINT_ROW_GROUP_SIZE} 之间")
        self.path = Path(path)
        self.schema = schema
        self.compression = compression
        self.row_group_size = row_group_size
        self._rows: list[dict[str, object]] = []
        self._writer: pq.ParquetWriter | None = None
        self._row_count = 0
        self._row_group_count = 0
        self._min_measured_at: datetime | None = None
        self._max_measured_at: datetime | None = None
        self._min_object_key: str | None = None
        self._max_object_key: str | None = None
        self._closed = False
        self._result: ParquetWriteResult | None = None

    def __enter__(self) -> PointParquetWriter:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if exc_type is None:
            self.close()
        else:
            self.abort()

    def _ensure_writer(self) -> pq.ParquetWriter:
        if self._writer is not None:
            return self._writer
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() or self.path.is_symlink():
            raise KpiPointStoreError("file_corrupt", "Parquet 目标文件已存在")
        try:
            self._writer = pq.ParquetWriter(
                self.path,
                self.schema,
                compression=self.compression,
                use_dictionary=True,
                write_statistics=True,
            )
        except OSError as exc:
            raise KpiPointStoreError("read_failed", "Parquet writer 创建失败", retryable=True) from exc
        return self._writer

    def write(self, point: Mapping[str, object]) -> None:
        if self._closed:
            raise RuntimeError("PointParquetWriter 已关闭")
        normalized = normalize_kpi_point(point)
        self._write_normalized(normalized)

    def _write_normalized(self, normalized: Mapping[str, object]) -> None:
        """写入本模块已规范化的点，供分片与最终合并阶段复用结果。"""
        if self._closed:
            raise RuntimeError("PointParquetWriter 已关闭")
        self._rows.append(normalized)
        self._observe_point(normalized)
        if len(self._rows) >= self.row_group_size:
            self._flush_rows()

    def write_batch(self, points: Iterable[Mapping[str, object]]) -> None:
        for point in points:
            self.write(point)

    def _write_normalized_batch(self, points: Iterable[Mapping[str, object]]) -> None:
        for point in points:
            self._write_normalized(point)

    def _observe_point(self, point: Mapping[str, object]) -> None:
        measured_at = point.get("measured_at")
        if isinstance(measured_at, datetime):
            normalized = measured_at.astimezone(UTC)
            self._min_measured_at = (
                normalized if self._min_measured_at is None else min(self._min_measured_at, normalized)
            )
            self._max_measured_at = (
                normalized if self._max_measured_at is None else max(self._max_measured_at, normalized)
            )
        object_key = str(point.get("object_key") or "")
        self._min_object_key = object_key if self._min_object_key is None else min(self._min_object_key, object_key)
        self._max_object_key = object_key if self._max_object_key is None else max(self._max_object_key, object_key)

    def _flush_rows(self) -> None:
        if not self._rows:
            return
        table = pa.Table.from_pylist(self._rows, schema=self.schema)
        try:
            self._ensure_writer().write_table(table, row_group_size=len(self._rows))
        except (pa.ArrowException, OSError) as exc:
            raise KpiPointStoreError("read_failed", "Parquet 行组写入失败", retryable=True) from exc
        self._row_count += len(self._rows)
        self._row_group_count += 1
        self._rows.clear()

    def close(
        self,
        *,
        expected_sha256: str | None = None,
        expected_byte_count: int | None = None,
        expected_row_count: int | None = None,
    ) -> ParquetWriteResult:
        if self._closed:
            if self._result is None:
                raise RuntimeError("PointParquetWriter 关闭状态异常")
            return self._result
        try:
            self._flush_rows()
            if self._writer is None:
                self._ensure_writer()
            self._writer.close()
            self._writer = None
            _fsync_file(self.path)
            byte_count = self.path.stat().st_size
            sha256 = _sha256_file(self.path)
            parquet_file = pq.ParquetFile(self.path)
            try:
                if not parquet_file.schema_arrow.equals(self.schema, check_metadata=False):
                    raise KpiPointStoreError("file_corrupt", "Parquet Schema 校验失败")
                if parquet_file.metadata.num_rows != self._row_count:
                    raise KpiPointStoreError("file_corrupt", "Parquet 行数校验失败")
                if parquet_file.metadata.num_row_groups != self._row_group_count:
                    raise KpiPointStoreError("file_corrupt", "Parquet row group 数校验失败")
            finally:
                parquet_file.close()
            if byte_count <= 0 or byte_count != self.path.stat().st_size:
                raise KpiPointStoreError("file_corrupt", "Parquet 字节数校验失败")
            if expected_sha256 is not None and sha256 != expected_sha256.lower():
                raise KpiPointStoreError("file_corrupt", "Parquet SHA-256 校验失败")
            if expected_byte_count is not None and byte_count != expected_byte_count:
                raise KpiPointStoreError("file_corrupt", "Parquet 字节数校验失败")
            if expected_row_count is not None and self._row_count != expected_row_count:
                raise KpiPointStoreError("file_corrupt", "Parquet 行数校验失败")
            self._result = ParquetWriteResult(
                path=self.path,
                sha256=sha256,
                byte_count=byte_count,
                row_count=self._row_count,
                row_group_count=self._row_group_count,
                min_measured_at=self._min_measured_at,
                max_measured_at=self._max_measured_at,
                min_object_key=self._min_object_key,
                max_object_key=self._max_object_key,
            )
            self._closed = True
            return self._result
        except Exception:
            self._closed = True
            if self._writer is not None:
                self._writer.close()
                self._writer = None
            raise

    def finish(self) -> ParquetWriteResult:
        return self.close()

    def abort(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._rows.clear()
        if self._writer is not None:
            try:
                self._writer.close()
            finally:
                self._writer = None
        self.path.unlink(missing_ok=True)


def _parquet_column_index(parquet_file: pq.ParquetFile, column_name: str) -> int | None:
    for index in range(parquet_file.metadata.num_columns):
        if parquet_file.schema.column(index).path == column_name:
            return index
    return None


def _metadata_column_bounds(
    parquet_file: pq.ParquetFile,
    column_name: str,
) -> tuple[object | None, object | None, bool]:
    column_index = _parquet_column_index(parquet_file, column_name)
    if column_index is None:
        return None, None, True
    minimum: object | None = None
    maximum: object | None = None
    saw_non_null = False
    for row_group_index in range(parquet_file.metadata.num_row_groups):
        column = parquet_file.metadata.row_group(row_group_index).column(column_index)
        statistics = column.statistics
        if statistics is None or not statistics.has_min_max:
            return None, None, False
        if statistics.null_count is not None and statistics.num_values is not None:
            if statistics.null_count < statistics.num_values:
                saw_non_null = True
        try:
            local_min = statistics.min
            local_max = statistics.max
        except (pa.ArrowException, ValueError):
            return None, None, False
        if local_min is not None:
            saw_non_null = True
            minimum = local_min if minimum is None else min(minimum, local_min)
            maximum = local_max if maximum is None else max(maximum, local_max)
    return minimum, maximum, not saw_non_null


def _scan_column_bounds(path: Path, column_name: str) -> tuple[object | None, object | None]:
    parquet_file = pq.ParquetFile(path)
    minimum: object | None = None
    maximum: object | None = None
    try:
        for batch in parquet_file.iter_batches(columns=[column_name], batch_size=KPI_POINT_READ_BATCH_SIZE):
            for value in batch.column(0).to_pylist():
                if value is None:
                    continue
                minimum = value if minimum is None else min(minimum, value)
                maximum = value if maximum is None else max(maximum, value)
    finally:
        parquet_file.close()
    return minimum, maximum


def _file_bounds(path: Path, column_name: str) -> tuple[object | None, object | None, bool]:
    parquet_file = pq.ParquetFile(path)
    try:
        minimum, maximum, all_null = _metadata_column_bounds(parquet_file, column_name)
        if minimum is None and maximum is None and not all_null:
            minimum, maximum = _scan_column_bounds(path, column_name)
            all_null = minimum is None and maximum is None
        return minimum, maximum, all_null
    finally:
        parquet_file.close()


def validate_point_file(task_root: str | Path, point_file: PointFile | Mapping[str, object]) -> PointFile:
    """校验清单项对应文件的存在性、路径、哈希、Schema、行数、分区和时间范围。"""
    file_record = point_file if isinstance(point_file, PointFile) else PointFile.from_manifest(point_file)
    path = resolve_task_relative_path(task_root, file_record.relative_path)
    if not path.exists():
        raise KpiPointStoreError("file_missing", "KPI 点文件不存在", detail={"file": file_record.file_id})
    if path.is_symlink() or not path.is_file():
        raise KpiPointStoreError("file_corrupt", "KPI 点文件不是普通文件")
    try:
        byte_count = path.stat().st_size
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "KPI 点文件状态读取失败", retryable=True) from exc
    if byte_count != file_record.byte_count:
        raise KpiPointStoreError("file_corrupt", "KPI 点文件字节数不匹配")
    if _sha256_file(path) != file_record.sha256.lower():
        raise KpiPointStoreError("file_corrupt", "KPI 点文件哈希不匹配")
    try:
        parquet_file = pq.ParquetFile(path)
    except (OSError, pa.ArrowException) as exc:
        raise KpiPointStoreError("file_corrupt", "KPI 点文件无法解析", retryable=False) from exc
    try:
        if not parquet_file.schema_arrow.equals(KPI_POINT_SCHEMA, check_metadata=False):
            raise KpiPointStoreError("file_corrupt", "KPI 点文件 Schema 不匹配")
        if parquet_file.metadata.num_rows != file_record.row_count:
            raise KpiPointStoreError("file_corrupt", "KPI 点文件行数不匹配")
        if parquet_file.metadata.num_row_groups != file_record.row_group_count:
            raise KpiPointStoreError("file_corrupt", "KPI 点文件 row group 数不匹配")
    finally:
        parquet_file.close()

    partition_date = date.fromisoformat(file_record.partition["data_date"])
    date_min, date_max, date_all_null = _file_bounds(path, "data_date")
    if date_all_null or date_min != partition_date or date_max != partition_date:
        raise KpiPointStoreError("file_corrupt", "KPI 点文件分区值不匹配")

    for column_name, partition_key in (
        ("measurement_unit_id", "measurement_unit_id"),
        ("metric_resource_id", "metric_resource_id"),
    ):
        column_min, column_max, all_null = _file_bounds(path, column_name)
        expected_value = file_record.partition[partition_key]
        if all_null or column_min != expected_value or column_max != expected_value:
            raise KpiPointStoreError("file_corrupt", f"KPI 点文件 {column_name} 分区值不匹配")

    min_measured, max_measured, _ = _file_bounds(path, "measured_at")
    expected_min = _utc_datetime(file_record.min_measured_at)
    expected_max = _utc_datetime(file_record.max_measured_at)
    actual_min = _utc_datetime(min_measured)
    actual_max = _utc_datetime(max_measured)
    if actual_min != expected_min or actual_max != expected_max:
        raise KpiPointStoreError("file_corrupt", "KPI 点文件测量时间范围不匹配")
    min_object, max_object, _ = _file_bounds(path, "object_key")
    actual_min_object = None if min_object is None else str(min_object)
    actual_max_object = None if max_object is None else str(max_object)
    if actual_min_object != file_record.min_object_key or actual_max_object != file_record.max_object_key:
        raise KpiPointStoreError("file_corrupt", "KPI 点文件对象范围不匹配")
    return file_record


def _normalize_source_file_identifier(value: object) -> str:
    text = str(value)
    if not text or "\x00" in text:
        raise KpiPointStoreError("file_corrupt", "来源文件标识非法")
    pure = PurePosixPath(text.replace("\\", "/"))
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise KpiPointStoreError("file_corrupt", "来源文件标识非法")
    return pure.as_posix()


def _normalize_header_name(value: str) -> str:
    return re.sub(r"\s+", "", value.strip().replace("\ufeff", "").casefold())


_HEADER_ALIASES = {
    "container": frozenset({"container", "对象", "网元", "object"}),
    "start": frozenset({"测量开始时间", "startime", "starttime", "start"}),
    "period": frozenset({"周期(分钟)", "周期（分钟）", "period(minute)", "period(minutes)", "period"}),
}
_HEADER_SEARCH_LIMIT = 30


@dataclass(frozen=True, slots=True)
class _HeaderLayout:
    container_index: int
    start_index: int
    period_index: int
    metrics: tuple[tuple[str, tuple[tuple[int, str], ...]], ...]


def _find_header_layout(reader: Iterator[list[str]], alias_groups: Mapping[str, Sequence[str]]) -> _HeaderLayout | None:
    for _ in range(_HEADER_SEARCH_LIMIT):
        try:
            row = next(reader)
        except StopIteration:
            return None
        except csv.Error:
            return None
        normalized = [_normalize_header_name(cell) for cell in row]
        indices: dict[str, int | None] = {}
        for role, aliases in _HEADER_ALIASES.items():
            indices[role] = next((index for index, value in enumerate(normalized) if value in aliases), None)
        if indices["start"] is None or indices["period"] is None:
            continue
        # 真实包通常以“服务名/Service Name”作为首列，未必显式写 container。
        # 核心巡检以首列生成 object_key，点文件必须保持同一语义。
        container_index = indices["container"]
        if container_index is None:
            container_index = 0 if int(indices["start"]) > 0 else -1
        metrics: list[tuple[str, tuple[tuple[int, str], ...]]] = []
        for metric_resource_id, configured_aliases in alias_groups.items():
            if isinstance(configured_aliases, str):
                configured_aliases = [configured_aliases]
            positions: list[tuple[int, str]] = []
            for alias in configured_aliases:
                normalized_alias = _normalize_header_name(str(alias))
                for index, header_name in enumerate(normalized):
                    if header_name == normalized_alias:
                        positions.append((index, row[index]))
                        break
            if positions:
                positions.sort(key=lambda item: item[0])
                metrics.append((str(metric_resource_id), tuple(positions)))
        if not metrics:
            return None
        return _HeaderLayout(
            container_index=int(container_index),
            start_index=int(indices["start"]),
            period_index=int(indices["period"]),
            metrics=tuple(metrics),
        )
    return None


def _detect_csv_encoding(path: Path) -> str:
    with path.open("rb") as handle:
        sample = handle.read(64 * 1024)
    try:
        sample.decode("utf-8-sig")
    except UnicodeDecodeError:
        sample.decode("gb18030")
        return "gb18030"
    return "utf-8-sig"


@contextmanager
def _open_csv_text(path: Path) -> Iterator[Any]:
    encoding = _detect_csv_encoding(path)
    with path.open("r", encoding=encoding, newline="") as handle:
        yield handle


def _cell(row: Sequence[str], index: int, default: str = "") -> str:
    return row[index] if 0 <= index < len(row) else default


def _parse_measurement_time(raw_value: str) -> tuple[datetime | None, str]:
    text = raw_value.strip()
    if not text:
        return None, "empty"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, "invalid"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC_PLUS_8)
    return parsed.astimezone(UTC), "valid"


def _parse_period_minutes(raw_value: str) -> int | None:
    text = raw_value.strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    if not math.isfinite(parsed) or parsed <= 0:
        return None
    return int(parsed)


def _parse_alias_value(raw_value: str) -> tuple[float | None, str]:
    if not raw_value.strip():
        return None, "empty"
    try:
        parsed = float(raw_value)
    except ValueError:
        return None, "parse_error"
    return parsed, ("valid" if math.isfinite(parsed) else "non_finite")


def _iter_csv_points(
    *,
    path: Path,
    source_file: str,
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    rule_version: str,
    measurement_unit_id: str,
    alias_groups: Mapping[str, Sequence[str]],
    errors: list[SourceError],
) -> Iterator[dict[str, object]]:
    try:
        with _open_csv_text(path) as handle:
            reader = csv.reader(handle)
            iterator = iter(reader)
            layout = _find_header_layout(iterator, alias_groups)
            if layout is None:
                errors.append(SourceError(source_file, "header_invalid", "未找到合法 KPI 表头"))
                return
            while True:
                try:
                    row = next(iterator)
                except StopIteration:
                    break
                except csv.Error as exc:
                    errors.append(
                        SourceError(source_file, "csv_read_error", str(exc), line_number=reader.line_num or None)
                    )
                    break
                line_number = reader.line_num
                if not row or all(not cell.strip() for cell in row):
                    continue
                try:
                    object_key = _cell(row, layout.container_index).strip() or "__all__"
                    measured_at_raw = _cell(row, layout.start_index)
                    measured_at, time_status = _parse_measurement_time(measured_at_raw)
                    period_minutes = _parse_period_minutes(_cell(row, layout.period_index))
                except (ValueError, TypeError, IndexError) as exc:
                    errors.append(SourceError(source_file, "row_error", str(exc), line_number=line_number))
                    continue

                for metric_resource_id, aliases in layout.metrics:
                    try:
                        source_rows: list[dict[str, object]] = []
                        parsed_aliases: list[tuple[float | None, str, int, str]] = []
                        for column_index, column_name in aliases:
                            raw_value = _cell(row, column_index)
                            parsed_value, value_status = _parse_alias_value(raw_value)
                            parsed_aliases.append((parsed_value, value_status, column_index, raw_value))
                            source_rows.append(
                                {
                                    "source_file": source_file,
                                    "line_number": line_number,
                                    "column_index": column_index,
                                    "column_name": column_name,
                                    "raw_value": raw_value,
                                    "parsed_value": parsed_value,
                                    "value_status": value_status,
                                    "time_status": time_status,
                                }
                            )
                        selected = next(
                            (item for item in parsed_aliases if item[1] in {"valid", "non_finite"}),
                            None,
                        )
                        if selected is None:
                            selected = parsed_aliases[0]
                            value = None
                            selected_status = (
                                "parse_error" if any(item[1] == "parse_error" for item in parsed_aliases) else "empty"
                            )
                            selected_column_index = selected[2]
                            selected_raw_value = selected[3]
                        else:
                            value = selected[0]
                            selected_status = selected[1]
                            selected_column_index = selected[2]
                            selected_raw_value = selected[3]
                        if time_status != "valid" and value is not None and selected_status == "valid":
                            selected_status = "invalid_time"
                        point = {
                            "task_id": task_id,
                            "network_element_type": network_element_type,
                            "source_rule_code": source_rule_code,
                            "rule_version": rule_version,
                            "measurement_unit_id": measurement_unit_id,
                            "metric_resource_id": metric_resource_id,
                            "object_key": object_key,
                            "period_minutes": period_minutes,
                            "measured_at": measured_at,
                            "measured_at_raw": measured_at_raw,
                            "time_status": time_status,
                            "value": value,
                            "value_raw": selected_raw_value,
                            "value_status": selected_status,
                            "source_file": source_file,
                            "line_number": line_number,
                            "column_index": selected_column_index,
                            "source_rows": source_rows,
                            "denominator_evidence": None,
                        }
                        yield normalize_kpi_point(point)
                    except Exception as exc:
                        errors.append(SourceError(source_file, "row_error", str(exc), line_number=line_number))
    except FileNotFoundError:
        errors.append(SourceError(source_file, "file_missing", "KPI CSV 文件不存在"))
    except PermissionError as exc:
        errors.append(SourceError(source_file, "file_unreadable", str(exc)))
    except (UnicodeError, OSError, csv.Error) as exc:
        errors.append(SourceError(source_file, "file_unreadable", str(exc)))


def _point_sort_key(point: Mapping[str, object]) -> tuple[object, ...]:
    measured_at = point.get("measured_at")
    if isinstance(measured_at, datetime):
        measured = measured_at.astimezone(UTC)
    else:
        measured = datetime.max.replace(tzinfo=UTC)
    period = point.get("period_minutes")
    return (
        _as_date(point["data_date"]),
        str(point.get("object_key") or ""),
        period is None,
        int(period) if period is not None else 0,
        measured,
        str(point.get("source_file") or ""),
        int(point.get("line_number") or 0),
        int(point.get("column_index") or 0),
    )


class _PartitionShard:
    def __init__(self, path: Path, *, row_group_size: int) -> None:
        self.path = path
        self.row_group_size = row_group_size
        self.rows: list[dict[str, object]] = []
        self.writer: PointParquetWriter | None = None

    def append(self, point: dict[str, object]) -> None:
        self.rows.append(point)
        if len(self.rows) >= self.row_group_size:
            self.flush()

    def flush(self) -> None:
        if not self.rows:
            return
        self.rows.sort(key=_point_sort_key)
        if self.writer is None:
            self.writer = PointParquetWriter(self.path, row_group_size=self.row_group_size)
        self.writer._write_normalized_batch(self.rows)
        self.rows.clear()

    def close(self) -> ParquetWriteResult | None:
        self.flush()
        if self.writer is None:
            return None
        return self.writer.close()

    def abort(self) -> None:
        if self.writer is not None:
            self.writer.abort()
            self.writer = None


def _iter_row_group_rows(parquet_file: pq.ParquetFile, row_group_index: int) -> Iterator[dict[str, Any]]:
    for batch in parquet_file.iter_batches(
        row_groups=[row_group_index],
        batch_size=KPI_POINT_READ_BATCH_SIZE,
        use_threads=False,
    ):
        yield from batch.to_pylist()


def _merge_shard_rows(path: Path) -> Iterator[dict[str, Any]]:
    parquet_file = pq.ParquetFile(path)
    heap: list[tuple[tuple[object, ...], int, dict[str, Any], Iterator[dict[str, Any]]]] = []
    serial = 0
    try:
        for row_group_index in range(parquet_file.metadata.num_row_groups):
            iterator = _iter_row_group_rows(parquet_file, row_group_index)
            try:
                row = next(iterator)
            except StopIteration:
                continue
            heapq.heappush(heap, (_point_sort_key(row), serial, row, iterator))
            serial += 1
        while heap:
            _, _, row, iterator = heapq.heappop(heap)
            yield row
            try:
                next_row = next(iterator)
            except StopIteration:
                continue
            heapq.heappush(heap, (_point_sort_key(next_row), serial, next_row, iterator))
            serial += 1
    finally:
        parquet_file.close()


def _metric_file_id(
    *,
    generation_id: str,
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    measurement_unit_id: str,
    metric_resource_id: str,
    data_date: date,
) -> str:
    payload = {
        "generation_id": generation_id,
        "task_id": task_id,
        "network_element_type": network_element_type,
        "source_rule_code": source_rule_code,
        "measurement_unit_id": measurement_unit_id,
        "metric_resource_id": metric_resource_id,
        "data_date": data_date.isoformat(),
    }
    return f"file-{_canonical_sha256(payload)[:24]}"


def _iso_or_none(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _write_manifest(path: Path, manifest: Mapping[str, object]) -> None:
    payload = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    try:
        with path.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise KpiPointStoreError("read_failed", "manifest 写入失败", retryable=True) from exc


def build_point_generation(
    task_root: str | Path,
    *,
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    rule_version: str,
    alias_groups: Mapping[str, Sequence[str]],
    measurement_unit_id: str | None = None,
    measurement_unit_name: str | None = None,
    csv_files: Mapping[str, str | Path] | None = None,
    point_sources: Iterable[PointSource] | None = None,
    generation_id: str | None = None,
    created_at: datetime | None = None,
    row_group_size: int = KPI_POINT_ROW_GROUP_SIZE,
) -> PointGeneration:
    """逐文件、逐行解析单个或多个测量单元的 CSV，并生成同一点 generation。"""
    for name, value in (
        ("task_id", task_id),
        ("network_element_type", network_element_type),
        ("source_rule_code", source_rule_code),
        ("rule_version", rule_version),
    ):
        if not str(value).strip():
            raise ValueError(f"{name} 不能为空")

    normalized_sources: list[tuple[str, Path, str, str, Mapping[str, Sequence[str]]]] = []
    errors: list[SourceError] = []
    unit_names: dict[str, str] = {}
    if point_sources is not None:
        if csv_files:
            raise ValueError("csv_files 与 point_sources 不能同时提供")
        if measurement_unit_id is not None or measurement_unit_name is not None:
            raise ValueError("point_sources 已携带测量单元，不能同时提供顶层测量单元")
        raw_sources = list(point_sources)
        if raw_sources and not alias_groups and any(source.alias_groups is None for source in raw_sources):
            raise ValueError("存在 CSV 来源时 alias_groups 不能为空")
        seen_sources: set[str] = set()
        for source in raw_sources:
            if not isinstance(source, PointSource):
                raise ValueError("point_sources 只能包含 PointSource")
            for name, value in (
                ("source_file", source.source_file),
                ("measurement_unit_id", source.measurement_unit_id),
                ("measurement_unit_name", source.measurement_unit_name),
            ):
                if not str(value).strip():
                    raise ValueError(f"{name} 不能为空")
            existing_name = unit_names.setdefault(source.measurement_unit_id, source.measurement_unit_name)
            if existing_name != source.measurement_unit_name:
                raise ValueError("同一 measurement_unit_id 的名称必须一致")
            try:
                source_file = _normalize_source_file_identifier(source.source_file)
            except KpiPointStoreError as exc:
                errors.append(SourceError(source.source_file, "invalid_source_path", exc.message))
                continue
            if source_file in seen_sources:
                raise ValueError("point_sources 中的 source_file 不能重复")
            seen_sources.add(source_file)
            source_alias_groups = alias_groups if source.alias_groups is None else source.alias_groups
            normalized_sources.append(
                (
                    source_file,
                    Path(source.path),
                    source.measurement_unit_id,
                    source.measurement_unit_name,
                    source_alias_groups,
                )
            )
    else:
        if not alias_groups:
            raise ValueError("csv_files 模式下 alias_groups 不能为空")
        if csv_files is None:
            csv_files = {}
        for name, value in (
            ("measurement_unit_id", measurement_unit_id),
            ("measurement_unit_name", measurement_unit_name),
        ):
            if not str(value or "").strip():
                raise ValueError(f"{name} 不能为空")
        assert measurement_unit_id is not None
        assert measurement_unit_name is not None
        unit_names[measurement_unit_id] = measurement_unit_name
        for raw_source_file, raw_path in csv_files.items():
            try:
                source_file = _normalize_source_file_identifier(raw_source_file)
            except KpiPointStoreError as exc:
                errors.append(SourceError(str(raw_source_file), "invalid_source_path", exc.message))
                continue
            normalized_sources.append(
                (
                    source_file,
                    Path(raw_path),
                    measurement_unit_id,
                    measurement_unit_name,
                    alias_groups,
                )
            )

    explicit_generation_id = generation_id
    working_generation_id = generation_id or f"gen-build-{uuid.uuid4().hex}"
    _validate_safe_component(working_generation_id, "generation_id")

    root = Path(task_root)
    if root.exists() and root.is_symlink():
        raise KpiPointStoreError("file_corrupt", "任务根路径不得是 symlink")
    root.mkdir(parents=True, exist_ok=True)
    points_root = root / "kpi" / "points"
    points_root.mkdir(parents=True, exist_ok=True)
    if points_root.is_symlink():
        raise KpiPointStoreError("file_corrupt", "KPI 点目录不得是 symlink")
    staging = points_root / f".tmp-{uuid.uuid4().hex}"
    if explicit_generation_id is not None:
        final_directory = points_root / explicit_generation_id
        if final_directory.exists() or final_directory.is_symlink():
            raise KpiPointStoreError("file_corrupt", "generation 目录已存在")
    staging.mkdir()
    shards_root = staging / ".shards"
    shards_root.mkdir()
    shards: dict[tuple[str, str, date], _PartitionShard] = {}
    renamed = False
    try:
        for source_file, csv_path, source_measurement_unit_id, _, source_alias_groups in normalized_sources:
            for point in _iter_csv_points(
                path=csv_path,
                source_file=source_file,
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code=source_rule_code,
                rule_version=rule_version,
                measurement_unit_id=source_measurement_unit_id,
                alias_groups=source_alias_groups,
                errors=errors,
            ):
                partition_key = (
                    str(point["measurement_unit_id"]),
                    str(point["metric_resource_id"]),
                    _as_date(point["data_date"]),
                )
                shard = shards.get(partition_key)
                if shard is None:
                    metric_file_id = _metric_file_id(
                        generation_id=working_generation_id,
                        task_id=task_id,
                        network_element_type=network_element_type,
                        source_rule_code=source_rule_code,
                        measurement_unit_id=partition_key[0],
                        metric_resource_id=partition_key[1],
                        data_date=partition_key[2],
                    )
                    shard_path = shards_root / f"{metric_file_id}-{partition_key[2].isoformat()}.parquet"
                    shard = _PartitionShard(shard_path, row_group_size=row_group_size)
                    shards[partition_key] = shard
                shard.append(point)

        shard_results: dict[tuple[str, str, date], ParquetWriteResult | None] = {}
        for partition_key, shard in shards.items():
            shard_results[partition_key] = shard.close()

        point_files: list[PointFile] = []
        for partition_key in sorted(shards, key=lambda item: (item[2], item[0], item[1])):
            shard = shards[partition_key]
            shard_result = shard_results[partition_key]
            if shard_result is None:
                continue
            file_measurement_unit_id, metric_resource_id, data_date = partition_key
            metric_file_id = _metric_file_id(
                generation_id=working_generation_id,
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code=source_rule_code,
                measurement_unit_id=file_measurement_unit_id,
                metric_resource_id=metric_resource_id,
                data_date=data_date,
            )
            relative_path = (
                f"kpi/points/{working_generation_id}/{metric_file_id}/"
                f"data_date={data_date.isoformat()}/part-00000.parquet"
            )
            final_path = staging / relative_path.removeprefix(f"kpi/points/{working_generation_id}/")
            final_path.parent.mkdir(parents=True, exist_ok=True)
            final_writer = PointParquetWriter(final_path, row_group_size=row_group_size)
            batch: list[dict[str, Any]] = []
            try:
                for row in _merge_shard_rows(shard.path):
                    batch.append(row)
                    if len(batch) >= KPI_POINT_WRITE_BATCH_SIZE:
                        final_writer._write_normalized_batch(batch)
                        batch.clear()
                if batch:
                    final_writer._write_normalized_batch(batch)
                result = final_writer.close()
            except Exception:
                final_writer.abort()
                raise
            point_files.append(
                PointFile(
                    file_id=metric_file_id,
                    relative_path=relative_path,
                    partition={
                        "measurement_unit_id": file_measurement_unit_id,
                        "measurement_unit_name": unit_names[file_measurement_unit_id],
                        "metric_resource_id": metric_resource_id,
                        "data_date": data_date.isoformat(),
                    },
                    sha256=result.sha256,
                    byte_count=result.byte_count,
                    row_count=result.row_count,
                    row_group_count=result.row_group_count,
                    min_measured_at=_iso_or_none(result.min_measured_at),
                    max_measured_at=_iso_or_none(result.max_measured_at),
                    min_object_key=result.min_object_key,
                    max_object_key=result.max_object_key,
                )
            )
        shutil.rmtree(shards_root)

        point_files.sort(key=lambda item: item.relative_path)
        point_count = sum(item.row_count for item in point_files)
        byte_count = sum(item.byte_count for item in point_files)
        measured_min_values = [
            datetime.fromisoformat(item.min_measured_at) for item in point_files if item.min_measured_at is not None
        ]
        measured_max_values = [
            datetime.fromisoformat(item.max_measured_at) for item in point_files if item.max_measured_at is not None
        ]
        min_measured_at = _iso_or_none(min(measured_min_values)) if measured_min_values else None
        max_measured_at = _iso_or_none(max(measured_max_values)) if measured_max_values else None
        generation_created_at = (created_at or datetime.now(UTC)).astimezone(UTC)
        measurement_unit_ids = sorted(unit_names)
        manifest: dict[str, object] = {
            "schema_version": KPI_POINT_SCHEMA_VERSION,
            "generation_id": working_generation_id,
            "task_id": task_id,
            "network_element_type": network_element_type,
            "source_rule_code": source_rule_code,
            "rule_version": rule_version,
            "created_at": generation_created_at.isoformat(),
            "files": [item.to_manifest() for item in point_files],
            "point_count": point_count,
            "byte_count": byte_count,
            "min_measured_at": min_measured_at,
            "max_measured_at": max_measured_at,
        }
        if len(measurement_unit_ids) == 1:
            manifest["measurement_unit_id"] = measurement_unit_ids[0]
        elif measurement_unit_ids:
            manifest["measurement_unit_ids"] = measurement_unit_ids
        manifest_digest = build_manifest_digest(manifest)
        selected_generation_id = explicit_generation_id or f"gen-{manifest_digest[:32]}"
        _validate_safe_component(selected_generation_id, "generation_id")
        final_directory = points_root / selected_generation_id

        if final_directory.exists() or final_directory.is_symlink():
            existing = load_point_generation(root, selected_generation_id)
            if (
                existing.manifest_digest != manifest_digest
                or existing.task_id != task_id
                or existing.network_element_type != network_element_type
                or existing.source_rule_code != source_rule_code
                or existing.rule_version != rule_version
            ):
                raise KpiPointStoreError("file_corrupt", "generation ID 与现有目录冲突")
            shutil.rmtree(staging)
            renamed = True
            return existing

        if explicit_generation_id is None:
            rekeyed_files: list[PointFile] = []
            for item in point_files:
                file_id = _metric_file_id(
                    generation_id=selected_generation_id,
                    task_id=task_id,
                    network_element_type=network_element_type,
                    source_rule_code=source_rule_code,
                    measurement_unit_id=item.partition["measurement_unit_id"],
                    metric_resource_id=item.partition["metric_resource_id"],
                    data_date=date.fromisoformat(item.partition["data_date"]),
                )
                old_directory = staging / item.file_id
                new_directory = staging / file_id
                if new_directory.exists():
                    raise KpiPointStoreError("file_corrupt", "KPI 点文件标识冲突")
                os.replace(old_directory, new_directory)
                rekeyed_files.append(
                    PointFile(
                        file_id=file_id,
                        relative_path=(
                            f"kpi/points/{selected_generation_id}/{file_id}/"
                            f"data_date={item.partition['data_date']}/part-00000.parquet"
                        ),
                        partition=item.partition,
                        sha256=item.sha256,
                        byte_count=item.byte_count,
                        row_count=item.row_count,
                        row_group_count=item.row_group_count,
                        min_measured_at=item.min_measured_at,
                        max_measured_at=item.max_measured_at,
                        min_object_key=item.min_object_key,
                        max_object_key=item.max_object_key,
                    )
                )
            point_files = sorted(rekeyed_files, key=lambda item: item.relative_path)

        manifest["generation_id"] = selected_generation_id
        manifest["files"] = [item.to_manifest() for item in point_files]
        if build_manifest_digest(manifest) != manifest_digest:
            raise KpiPointStoreError("file_corrupt", "KPI generation 摘要不稳定")
        manifest["manifest_digest"] = manifest_digest
        manifest_path = staging / "manifest.json"
        _write_manifest(manifest_path, manifest)
        _fsync_directory(staging)
        try:
            os.replace(staging, final_directory)
        except OSError as exc:
            if explicit_generation_id is not None or not final_directory.exists():
                raise
            existing = load_point_generation(root, selected_generation_id)
            if existing.manifest_digest != manifest_digest:
                raise KpiPointStoreError("file_corrupt", "并发生成 generation 摘要冲突") from exc
            shutil.rmtree(staging, ignore_errors=True)
            renamed = True
            return existing
        renamed = True
        _fsync_directory(points_root)
        relative_manifest_path = f"kpi/points/{selected_generation_id}/manifest.json"
        return PointGeneration(
            generation_id=selected_generation_id,
            manifest_path=relative_manifest_path,
            manifest_digest=manifest_digest,
            point_count=point_count,
            file_count=len(point_files),
            byte_count=byte_count,
            files=tuple(point_files),
            schema_version=KPI_POINT_SCHEMA_VERSION,
            task_id=task_id,
            network_element_type=network_element_type,
            source_rule_code=source_rule_code,
            rule_version=rule_version,
            created_at=generation_created_at.isoformat(),
            min_measured_at=min_measured_at,
            max_measured_at=max_measured_at,
            errors=tuple(errors),
        )
    finally:
        if not renamed and staging.exists():
            for shard in shards.values():
                shard.abort()
            shutil.rmtree(staging, ignore_errors=True)


def _load_generation_manifest(task_root: str | Path, generation_id: str) -> dict[str, object]:
    _validate_safe_component(generation_id, "generation_id")
    manifest_path = resolve_task_relative_path(task_root, f"kpi/points/{generation_id}/manifest.json")
    if not manifest_path.exists():
        raise KpiPointStoreError("file_missing", "KPI generation manifest 不存在")
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise KpiPointStoreError("file_corrupt", "KPI generation manifest 不是普通文件")
    try:
        if manifest_path.stat().st_size > 32 * 1024 * 1024:
            raise KpiPointStoreError("file_corrupt", "KPI generation manifest 过大")
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KpiPointStoreError("file_missing", "KPI generation manifest 不存在") from exc
    except PermissionError as exc:
        raise KpiPointStoreError("read_failed", "KPI generation manifest 读取失败", retryable=True) from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise KpiPointStoreError("file_corrupt", "KPI generation manifest 非法", retryable=False) from exc
    if not isinstance(payload, Mapping):
        raise KpiPointStoreError("file_corrupt", "KPI generation manifest 必须是对象")
    validate_kpi_manifest(payload)
    if str(payload["generation_id"]) != generation_id:
        raise KpiPointStoreError("file_corrupt", "manifest generation_id 不匹配")
    recorded_digest = payload.get("manifest_digest")
    calculated_digest = build_manifest_digest(payload)
    if recorded_digest is not None and str(recorded_digest) != calculated_digest:
        raise KpiPointStoreError("file_corrupt", "manifest 摘要不匹配")
    return {str(key): value for key, value in payload.items()}


def load_point_generation(task_root: str | Path, generation_id: str) -> PointGeneration:
    """从磁盘 manifest 重建并验证完整 generation，供终态发布与诊断复用。"""
    manifest = _load_generation_manifest(task_root, generation_id)
    raw_files = manifest["files"]
    assert isinstance(raw_files, list)
    files = tuple(validate_point_file(task_root, PointFile.from_manifest(item)) for item in raw_files)
    return PointGeneration(
        generation_id=generation_id,
        manifest_path=f"kpi/points/{generation_id}/manifest.json",
        manifest_digest=str(manifest["manifest_digest"]),
        point_count=int(manifest["point_count"]),
        file_count=len(files),
        byte_count=int(manifest["byte_count"]),
        files=files,
        schema_version=int(manifest["schema_version"]),
        task_id=str(manifest["task_id"]),
        network_element_type=str(manifest["network_element_type"]),
        source_rule_code=str(manifest["source_rule_code"]),
        rule_version=str(manifest["rule_version"]),
        created_at=str(manifest["created_at"]),
        min_measured_at=(None if manifest["min_measured_at"] is None else str(manifest["min_measured_at"])),
        max_measured_at=None if manifest["max_measured_at"] is None else str(manifest["max_measured_at"]),
    )


def _normalize_string_filter(value: str | Sequence[str] | None) -> frozenset[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return frozenset({value})
    return frozenset(str(item) for item in value)


def _manifest_point_files(
    manifest: Mapping[str, object],
    *,
    measurement_unit_id: str | Sequence[str] | None = None,
    metric_resource_id: str | Sequence[str] | None = None,
    data_date: date | str | None = None,
) -> tuple[PointFile, ...]:
    measurement_units = _normalize_string_filter(measurement_unit_id)
    metrics = _normalize_string_filter(metric_resource_id)
    expected_date = None if data_date is None else _as_date(data_date)
    selected: list[PointFile] = []
    files_value = manifest["files"]
    if not isinstance(files_value, list):
        raise KpiPointStoreError("file_corrupt", "manifest files 非法")
    for raw_file in files_value:
        if not isinstance(raw_file, Mapping):
            raise KpiPointStoreError("file_corrupt", "manifest 文件项非法")
        point_file = PointFile.from_manifest(raw_file)
        if measurement_units is not None and point_file.partition["measurement_unit_id"] not in measurement_units:
            continue
        if metrics is not None and point_file.partition["metric_resource_id"] not in metrics:
            continue
        if expected_date is not None and _as_date(point_file.partition["data_date"]) != expected_date:
            continue
        selected.append(point_file)
    selected.sort(
        key=lambda item: (
            _as_date(item.partition["data_date"]),
            item.partition["measurement_unit_id"],
            item.partition["metric_resource_id"],
            item.relative_path,
        )
    )
    return tuple(selected)


def select_generation_files(
    task_root: str | Path,
    generation_id: str,
    *,
    measurement_unit_id: str | Sequence[str] | None = None,
    metric_resource_id: str | Sequence[str] | None = None,
    data_date: date | str | None = None,
) -> tuple[PointFile, ...]:
    """只从 manifest 索引选择已知文件，不 glob、不枚举 generation 目录。"""
    manifest = _load_generation_manifest(task_root, generation_id)
    return _manifest_point_files(
        manifest,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        data_date=data_date,
    )


def _normalize_point_filter_date(value: date | datetime | str | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _utc8_date(value)
    return _as_date(value)


def _matches_point_filters(
    point: Mapping[str, object],
    *,
    metrics: frozenset[str] | None,
    data_date_value: date | None,
    data_date_from: date | None,
    data_date_to: date | None,
    object_key: str | Sequence[str] | None,
    period_minutes: object,
    source_file: str | Sequence[str] | None,
    time_status: str | Sequence[str] | None,
    value_status: str | Sequence[str] | None,
    measured_at_start: datetime | None,
    measured_at_end: datetime | None,
) -> bool:
    if metrics is not None and str(point["metric_resource_id"]) not in metrics:
        return False
    point_date = _as_date(point["data_date"])
    if data_date_value is not None and point_date != data_date_value:
        return False
    if data_date_from is not None and point_date < data_date_from:
        return False
    if data_date_to is not None and point_date > data_date_to:
        return False
    if object_key is not None:
        wanted = {object_key} if isinstance(object_key, str) else {str(item) for item in object_key}
        if str(point["object_key"]) not in wanted:
            return False
    if period_minutes is not _MISSING and point.get("period_minutes") != period_minutes:
        return False
    if source_file is not None:
        wanted_sources = {source_file} if isinstance(source_file, str) else {str(item) for item in source_file}
        if str(point["source_file"]) not in wanted_sources:
            return False
    if time_status is not None:
        wanted_statuses = {time_status} if isinstance(time_status, str) else {str(item) for item in time_status}
        if str(point["time_status"]) not in wanted_statuses:
            return False
    if value_status is not None:
        wanted_value_statuses = (
            {value_status} if isinstance(value_status, str) else {str(item) for item in value_status}
        )
        if str(point["value_status"]) not in wanted_value_statuses:
            return False
    measured_at = point.get("measured_at")
    if measured_at_start is not None:
        if not isinstance(measured_at, datetime) or measured_at.astimezone(UTC) < measured_at_start.astimezone(UTC):
            return False
    if measured_at_end is not None:
        if not isinstance(measured_at, datetime) or measured_at.astimezone(UTC) > measured_at_end.astimezone(UTC):
            return False
    return True


def _merge_point_streams(streams: Sequence[Iterator[dict[str, Any]]]) -> Iterator[dict[str, Any]]:
    heap: list[tuple[tuple[object, ...], int, dict[str, Any], Iterator[dict[str, Any]]]] = []
    serial = 0
    for stream in streams:
        try:
            point = next(stream)
        except StopIteration:
            continue
        heapq.heappush(heap, (_point_sort_key(point), serial, point, stream))
        serial += 1
    while heap:
        _, _, point, stream = heapq.heappop(heap)
        yield point
        try:
            next_point = next(stream)
        except StopIteration:
            continue
        heapq.heappush(heap, (_point_sort_key(next_point), serial, next_point, stream))
        serial += 1


def iter_generation_points(
    task_root: str | Path,
    generation_id: str,
    *,
    measurement_unit_id: str | Sequence[str] | None = None,
    metric_resource_id: str | Sequence[str] | None = None,
    data_date: date | datetime | str | None = None,
    data_date_from: date | datetime | str | None = None,
    data_date_to: date | datetime | str | None = None,
    object_key: str | Sequence[str] | None = None,
    period_minutes: object = _MISSING,
    source_file: str | Sequence[str] | None = None,
    time_status: str | Sequence[str] | None = None,
    value_status: str | Sequence[str] | None = None,
    measured_at_start: datetime | None = None,
    measured_at_end: datetime | None = None,
) -> Iterator[dict[str, Any]]:
    """按 manifest 已知文件和可选过滤条件稳定顺序流式读取点。"""
    manifest = _load_generation_manifest(task_root, generation_id)
    selected_files = _manifest_point_files(
        manifest,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        data_date=data_date,
    )
    metrics = _normalize_string_filter(metric_resource_id)
    date_value = _normalize_point_filter_date(data_date)
    date_from = _normalize_point_filter_date(data_date_from)
    date_to = _normalize_point_filter_date(data_date_to)

    def stream_file(point_file: PointFile) -> Iterator[dict[str, Any]]:
        validate_point_file(task_root, point_file)
        path = resolve_task_relative_path(task_root, point_file.relative_path)
        parquet_file = pq.ParquetFile(path)
        try:
            for batch in parquet_file.iter_batches(batch_size=KPI_POINT_READ_BATCH_SIZE, use_threads=False):
                for point in batch.to_pylist():
                    if _matches_point_filters(
                        point,
                        metrics=metrics,
                        data_date_value=date_value,
                        data_date_from=date_from,
                        data_date_to=date_to,
                        object_key=object_key,
                        period_minutes=period_minutes,
                        source_file=source_file,
                        time_status=time_status,
                        value_status=value_status,
                        measured_at_start=measured_at_start,
                        measured_at_end=measured_at_end,
                    ):
                        yield point
        finally:
            parquet_file.close()

    yield from _merge_point_streams([stream_file(point_file) for point_file in selected_files])


def _statistics(parquet_file: pq.ParquetFile, row_group_index: int, column_name: str) -> object | None:
    column_index = _parquet_column_index(parquet_file, column_name)
    if column_index is None:
        return None
    return parquet_file.metadata.row_group(row_group_index).column(column_index).statistics


def _row_group_may_match(
    parquet_file: pq.ParquetFile,
    row_group_index: int,
    *,
    object_key: str | Sequence[str] | None,
    period_minutes: object,
    measured_at_start: datetime | None,
    measured_at_end: datetime | None,
) -> bool:
    if object_key is not None:
        stats = _statistics(parquet_file, row_group_index, "object_key")
        if stats is not None and stats.has_min_max:
            candidates = {object_key} if isinstance(object_key, str) else {str(item) for item in object_key}
            if not any(str(stats.min) <= candidate <= str(stats.max) for candidate in candidates):
                return False
    if period_minutes is not _MISSING:
        stats = _statistics(parquet_file, row_group_index, "period_minutes")
        if stats is not None:
            if period_minutes is None:
                if stats.null_count == 0:
                    return False
            elif stats.has_min_max and stats.min is not None and stats.max is not None:
                if not (int(stats.min) <= int(period_minutes) <= int(stats.max)):
                    return False
    if measured_at_start is not None or measured_at_end is not None:
        stats = _statistics(parquet_file, row_group_index, "measured_at")
        if stats is not None and stats.has_min_max and stats.min is not None and stats.max is not None:
            row_min = _utc_datetime(stats.min)
            row_max = _utc_datetime(stats.max)
            if row_min is not None and measured_at_end is not None and row_min > measured_at_end.astimezone(UTC):
                return False
            if row_max is not None and measured_at_start is not None and row_max < measured_at_start.astimezone(UTC):
                return False
    return True


def read_generation_evidence(
    task_root: str | Path,
    generation_id: str,
    *,
    measurement_unit_id: str | Sequence[str] | None = None,
    metric_resource_id: str | Sequence[str] | None = None,
    data_date: date | datetime | str | None = None,
    data_date_from: date | datetime | str | None = None,
    data_date_to: date | datetime | str | None = None,
    object_key: str | Sequence[str] | None = None,
    period_minutes: object = _MISSING,
    source_file: str | Sequence[str] | None = None,
    time_status: str | Sequence[str] | None = None,
    value_status: str | Sequence[str] | None = None,
    measured_at_start: datetime | None = None,
    measured_at_end: datetime | None = None,
    enforce_budget: bool = True,
) -> EvidenceReadResult:
    """按文件索引和行组统计读取证据，并强制默认 110% 扫描预算。"""
    manifest = _load_generation_manifest(task_root, generation_id)
    selected_files = _manifest_point_files(
        manifest,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        data_date=data_date,
    )
    metrics = _normalize_string_filter(metric_resource_id)
    date_value = _normalize_point_filter_date(data_date)
    date_from = _normalize_point_filter_date(data_date_from)
    date_to = _normalize_point_filter_date(data_date_to)
    points: list[dict[str, Any]] = []
    selected_row_groups = 0
    scanned_rows = 0
    selected_paths: list[str] = []

    for point_file in selected_files:
        validate_point_file(task_root, point_file)
        path = resolve_task_relative_path(task_root, point_file.relative_path)
        selected_paths.append(point_file.relative_path)
        parquet_file = pq.ParquetFile(path)
        try:
            row_groups = [
                row_group_index
                for row_group_index in range(parquet_file.metadata.num_row_groups)
                if _row_group_may_match(
                    parquet_file,
                    row_group_index,
                    object_key=object_key,
                    period_minutes=period_minutes,
                    measured_at_start=measured_at_start,
                    measured_at_end=measured_at_end,
                )
            ]
            selected_row_groups += len(row_groups)
            scanned_rows += sum(
                parquet_file.metadata.row_group(row_group_index).num_rows for row_group_index in row_groups
            )
            if row_groups:
                for batch in parquet_file.iter_batches(
                    row_groups=row_groups,
                    batch_size=KPI_POINT_READ_BATCH_SIZE,
                    use_threads=False,
                ):
                    for point in batch.to_pylist():
                        if _matches_point_filters(
                            point,
                            metrics=metrics,
                            data_date_value=date_value,
                            data_date_from=date_from,
                            data_date_to=date_to,
                            object_key=object_key,
                            period_minutes=period_minutes,
                            source_file=source_file,
                            time_status=time_status,
                            value_status=value_status,
                            measured_at_start=measured_at_start,
                            measured_at_end=measured_at_end,
                        ):
                            points.append(point)
        finally:
            parquet_file.close()

    points.sort(key=_point_sort_key)
    stats = EvidenceReadStats(
        selected_files=len(selected_files),
        selected_row_groups=selected_row_groups,
        scanned_rows=scanned_rows,
        required_rows=len(points),
    )
    if enforce_budget and not stats.within_budget:
        raise KpiPointStoreError(
            "read_failed",
            "证据读取超过 110% 行扫描预算",
            detail={
                "scanned_rows": stats.scanned_rows,
                "required_rows": stats.required_rows,
            },
            retryable=True,
            code="kpi_evidence_read_budget_exceeded",
        )
    return EvidenceReadResult(points=tuple(points), stats=stats, selected_paths=tuple(selected_paths))


def iter_point_row_groups(
    task_root: str | Path,
    point_file: PointFile | Mapping[str, object],
) -> Iterator[dict[str, Any]]:
    """读取单个已验证文件的点；仅供迭代诊断，仍不会枚举目录。"""
    validated = validate_point_file(task_root, point_file)
    path = resolve_task_relative_path(task_root, validated.relative_path)
    parquet_file = pq.ParquetFile(path)
    try:
        for row_group_index in range(parquet_file.metadata.num_row_groups):
            yield from _iter_row_group_rows(parquet_file, row_group_index)
    finally:
        parquet_file.close()


# 便于上层按存储语义使用而不依赖内部缩写。
manifest_digest = build_manifest_digest
point_fingerprint = build_point_fingerprint
read_point_evidence = read_generation_evidence
