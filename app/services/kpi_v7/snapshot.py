"""KPI v7 任务结果 generation 写入、校验、发布与恢复。

发布协议固定为：

独占任务锁 → 恢复闸门 → ``kpi/.staging/<generation_id>/`` 逐文件写入并
``fsync`` → 跨文件校验 → ``os.replace`` 到 ``kpi/generations/<generation_id>/``
并目录 ``fsync`` → ``publish-intent.json`` → ``current.json`` 临时文件 + 原子替换
→ ``kpi/`` 目录 ``fsync`` → ``publish-commit.json`` → 任务级发布状态 CAS。

任何一步失败都立即停止；旧 current 在失败时保持不变。只有 current 替换和
``kpi/`` 目录 ``fsync`` 均成功后，才允许写 commit 并推进发布状态。
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from app.services import task_db
from app.services.kpi_v7.config_snapshot import (
    RULE_VERSION,
    validate_config_snapshot,
)
from app.services.kpi_v7.result_lock import task_result_lock

RESULT_SCHEMA_VERSION = "patrolx.kpi.result/1"
RESULT_SHARD_SCHEMA_VERSION = "patrolx.kpi.result-shard/1"
RESULT_INDEX_SCHEMA_VERSION = "patrolx.kpi.result-index/1"
SUMMARY_SCHEMA_VERSION = "patrolx.kpi.summary/1"
MANIFEST_SCHEMA_VERSION = "patrolx.kpi.manifest/1"
CURRENT_SCHEMA_VERSION = "patrolx.kpi.current/1"
PUBLISH_INTENT_SCHEMA_VERSION = "patrolx.kpi.publish-intent/1"
PUBLISH_COMMIT_SCHEMA_VERSION = "patrolx.kpi.publish-commit/1"
EVIDENCE_SCHEMA_VERSION = "patrolx.kpi.evidence/1"
CONFIG_SNAPSHOT_SCHEMA_VERSION = "patrolx.kpi.config-snapshot/1"
SNAPSHOT_SCHEMA_VERSION = "patrolx.kpi.result/1"
PUBLISHER_RULE_CODE = "kpi.measurement_units"
APP_VERSION = "0.44.0"

KPI_DIR_NAME = "kpi"
GENERATIONS_DIR_NAME = "generations"
STAGING_DIR_NAME = ".staging"
CURRENT_FILE_NAME = "current.json"
PUBLISH_INTENT_FILE_NAME = "publish-intent.json"
PUBLISH_COMMIT_FILE_NAME = "publish-commit.json"
CONFIG_SNAPSHOT_FILE_NAME = "config-snapshot.json"
SUMMARY_FILE_NAME = "summary.json"
RESULT_FILE_NAME = "result.json"
MANIFEST_FILE_NAME = "manifest.json"
ROW_SHARD_DIR_NAME = "result-shards"
INDEX_SHARD_DIR_NAME = "result-index"
EVIDENCE_DIR_NAME = "evidence"

MAX_RESULT_ROWS = 10_000
MAX_ROW_SHARD_ROWS = 200
MAX_SHARD_FILES = 64
MAX_SHARD_TOTAL_BYTES = 64 * 1024 * 1024
MAX_SHARD_FILE_BYTES = 4 * 1024 * 1024
MAX_ROOT_BYTES = 4 * 1024 * 1024
MAX_CURRENT_BYTES = 16 * 1024
LOOKUP_PARTITION_COUNT = 8
LOOKUP_ALGORITHM = "u32(result_id[3:11], 16) % partition_count"

RESULT_STATES = frozenset({"ready", "partial", "empty", "unjudgeable"})
STATE_REASONS = frozenset(
    {
        None,
        "no_matching_files",
        "no_effective_points",
        "no_valid_start_time",
        "no_confirmed_bindings",
        "partial_source_errors",
        "configuration_conflict",
    }
)
UNIT_STATUSES = frozenset({"ready", "empty", "skipped", "unjudgeable", "configuration_conflict", "data_error"})
RESULT_STATUSES = frozenset({"attention", "normal", "observe", "no_baseline", "unjudgeable", "data_error"})
PRIMARY_BEHAVIORS = frozenset({"display_only", "success_rate", "failure_count", "cpu_guard", "memory_guard"})
AGGREGATIONS = frozenset({"max", "min", "sum", "latest"})
BASELINE_STATUSES = frozenset({"configured", "missing", "not_applicable"})
EVIDENCE_UNAVAILABLE_REASONS = frozenset({"file_missing", "file_corrupt", "schema_invalid", "read_failed"})
NEEDS_ATTENTION_STATUSES = frozenset({"attention", "unjudgeable", "data_error"})
BEHAVIOR_AGGREGATION = {
    "cpu_guard": "max",
    "success_rate": "min",
    "failure_count": "sum",
    "memory_guard": "latest",
    "display_only": "latest",
}
STATUS_REASONS = frozenset(
    {
        None,
        "cpu_above_baseline",
        "success_rate_below_100",
        "failure_count_positive",
        "no_baseline",
        "no_effective_points",
        "no_valid_start_time",
        "file_parse_error",
        "invalid_metric_value",
        "configuration_conflict",
        "display_only",
        "memory_trend_display_only",
    }
)
SUMMARY_COUNT_KEYS = (
    "measurement_units_total",
    "measurement_units_ready",
    "measurement_units_empty",
    "measurement_units_skipped",
    "measurement_units_unjudgeable",
    "measurement_units_configuration_conflict",
    "measurement_units_data_error",
    "metric_results_total",
    "needs_attention_total",
    "team_focus_total",
    "all_metrics_total",
    "data_error_total",
    "unjudgeable_total",
    "no_baseline_total",
    "evidence_available_total",
)
PRIMARY_BEHAVIOR_COUNT_KEYS = ("display_only", "success_rate", "failure_count", "cpu_guard", "memory_guard")
EXCLUDED_COUNT_KEYS = (
    "unit_disabled",
    "unit_out_of_scope",
    "unconfirmed_binding",
    "unmapped_file",
    "volume_not_zero",
    "period_not_selected",
)

_GENERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_RESULT_ID = re.compile(r"^kr_[0-9a-f]{32}$")
_EVIDENCE_ID = re.compile(r"^ev_[0-9a-f]{32}$")
_UTC_MILLIS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_ROW_KEYS = frozenset(
    {
        "result_id",
        "measurement_unit_id",
        "object",
        "metric",
        "primary_behavior",
        "primary_behavior_label",
        "additional_tags",
        "is_team_focus",
        "status",
        "status_reason",
        "status_detail",
        "today",
        "trend",
        "baseline",
        "data_quality",
        "evidence",
    }
)
_OBJECT_KEYS = frozenset({"object_key", "display_name"})
_METRIC_KEYS = frozenset(
    {
        "metric_definition_id",
        "metric_id",
        "name_zh",
        "name_en",
        "unit_code",
        "display_unit",
        "source_column",
    }
)
_TAG_KEYS = frozenset({"tag_id", "code", "name", "color"})
_TODAY_KEYS = frozenset({"date", "value", "aggregation", "unit", "point_count"})
_TREND_KEYS = frozenset({"date", "value", "aggregation", "point_count"})
_BASELINE_KEYS = frozenset({"status", "value_percent", "frozen_at"})
_DATA_QUALITY_KEYS = frozenset(
    {
        "input_point_count",
        "effective_point_count",
        "invalid_time_count",
        "not_reliable_count",
        "nonempty_cause_count",
        "invalid_value_count",
    }
)
_EVIDENCE_REF_KEYS = frozenset({"available", "evidence_id", "unavailable_reason"})
_SUMMARY_KEYS = frozenset(
    {
        "schema_version",
        "task_id",
        "generation_id",
        "rule_version",
        "config_snapshot_sha256",
        "generated_at",
        "result_state",
        "state_reason",
        "task_context",
        "counts",
        "primary_behavior_counts",
        "units",
    }
)
_UNIT_SUMMARY_KEYS = frozenset(
    {
        "measurement_unit_id",
        "measurement_unit_name",
        "measurement_unit_name_en",
        "measurement_unit_type",
        "status",
        "status_reason",
        "window",
        "selection",
        "metric_results_total",
        "needs_attention_total",
    }
)
_WINDOW_KEYS = frozenset({"anchor_date", "start_at", "end_at", "timezone"})
_EVIDENCE_WINDOW_KEYS = frozenset({"start_at", "end_at", "timezone"})
_SELECTION_KEYS = frozenset({"volume", "period_minutes", "source_files"})
_SOURCE_FILE_KEYS = frozenset({"source_file_id", "relative_path", "size_bytes", "sha256"})
_MANIFEST_KEYS = frozenset(
    {
        "schema_version",
        "task_id",
        "generation_id",
        "generated_at",
        "state",
        "result_state",
        "producer",
        "timezone",
        "selection",
        "counts",
        "files",
    }
)
_MANIFEST_SELECTION_KEYS = frozenset(
    {"volume", "period_priority_minutes", "excluded_period_minutes", "selected_files", "excluded_counts"}
)
_MANIFEST_COUNT_KEYS = frozenset(
    {
        "measurement_units",
        "metric_results",
        "result_rows",
        "result_row_shards",
        "result_index_shards",
        "result_shard_files",
        "result_shard_bytes",
        "evidence_files",
        "effective_points",
        "data_errors",
    }
)
_EVIDENCE_KEYS = frozenset(
    {
        "schema_version",
        "task_id",
        "generation_id",
        "evidence_id",
        "result_id",
        "measurement_unit",
        "object",
        "metric",
        "window",
        "selection",
        "baseline",
        "summary",
        "daily_summary",
        "points",
        "empty_state",
        "sources",
        "data_errors",
    }
)


class KpiSnapshotError(RuntimeError):
    """KPI generation 构建或校验失败。"""

    def __init__(self, code: str, message: str, detail: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class KpiPublishUncertain(KpiSnapshotError):
    """发布状态无法唯一证明。"""

    def __init__(self, message: str, detail: dict[str, object] | None = None) -> None:
        super().__init__("kpi_publish_state_uncertain", message, detail)


class KpiResultNotReady(KpiSnapshotError):
    """任务尚无可读的 v7 current。"""

    def __init__(self, message: str = "KPI 结果尚未发布", detail: dict[str, object] | None = None) -> None:
        super().__init__("kpi_result_not_ready", message, detail)


@dataclass(frozen=True, slots=True)
class FileDescriptor:
    """generation 内文件的相对路径、大小与 SHA-256。"""

    path: str
    size_bytes: int
    sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size_bytes": self.size_bytes, "sha256": self.sha256}


@dataclass(slots=True)
class SnapshotDraft:
    """发布器消费的 generation 草稿。"""

    task_id: str
    generation_id: str
    generated_at: str
    task_context: dict[str, Any]
    config_snapshot: dict[str, Any]
    summary: dict[str, Any]
    rows: list[dict[str, Any]]
    evidences: dict[str, dict[str, Any]]
    selected_files: list[dict[str, Any]]
    excluded_counts: dict[str, int]
    rule_code: str = PUBLISHER_RULE_CODE
    app_version: str = APP_VERSION


@dataclass(frozen=True, slots=True)
class GenerationBundle:
    """已构建并校验的 generation 文件集合。"""

    task_id: str
    generation_id: str
    generated_at: str
    config_snapshot: dict[str, Any]
    summary: dict[str, Any]
    root: dict[str, Any]
    manifest: dict[str, Any]
    files: dict[str, bytes]
    config_snapshot_sha256: str
    config_snapshot_descriptor: FileDescriptor
    summary_descriptor: FileDescriptor
    result_descriptor: FileDescriptor
    manifest_descriptor: FileDescriptor
    row_shard_paths: tuple[str, ...]
    index_shard_paths: tuple[str, ...]
    evidence_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PublishResult:
    generation_id: str
    transaction_id: str
    publish_epoch: int
    generation_dir: str
    current: dict[str, Any]
    manifest: dict[str, Any]
    commit: dict[str, Any]
    commit_marker: str
    previous_generation_id: str | None


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    outcome: Literal["not_ready", "ready", "committed", "failed", "uncertain"]
    active_generation_id: str | None
    current: dict[str, Any] | None
    commit_marker: str | None
    cleaned_paths: tuple[str, ...] = ()


@dataclass(slots=True)
class _RowLocation:
    result_id: str
    shard_path: str
    offset: int


def canonical_json_bytes(payload: Any) -> bytes:
    """按契约序列化：UTF-8、键排序、紧凑分隔符、末尾 LF。"""

    return (json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def utc_millis(value: datetime | None = None) -> str:
    moment = value or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_transaction_id(value: datetime | None = None) -> str:
    stamp = (value or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"pub_{stamp}_{uuid.uuid4().hex[:12]}"


def _require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是对象")
    return value


def _require_keys(value: dict[str, Any], expected: frozenset[str], field: str) -> None:
    missing = sorted(expected - set(value))
    extra = sorted(set(value) - expected)
    if missing or extra:
        raise KpiSnapshotError(
            "kpi_snapshot_invalid",
            f"{field} 字段集合不匹配",
            {"missing": missing, "extra": extra},
        )


def _require_int(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是大于等于 {minimum} 的整数")
    return value


def _require_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(float(value)):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是有限数字")
    return float(value)


def _require_text(value: Any, field: str, *, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not value:
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是非空字符串")
    return value


def _validate_utc_millis(value: Any, field: str) -> str:
    text = _require_text(value, field)
    if not _UTC_MILLIS.fullmatch(text):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是 UTC 毫秒 RFC 3339")
    return text


def _validate_relative_path(value: Any, field: str) -> PurePosixPath:
    text = _require_text(value, field)
    if "\x00" in text or "\\" in text:
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 含非法字符")
    pure = PurePosixPath(text)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是安全相对路径")
    return pure


def _validate_sha256(value: Any, field: str) -> str:
    text = _require_text(value, field)
    if not _SHA256.fullmatch(text):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是 64 位小写十六进制 SHA-256")
    return text


def _validate_tag_list(value: Any, field: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field} 必须是数组")
    tags: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        tag = _require_dict(item, f"{field}[{index}]")
        _require_keys(tag, _TAG_KEYS, f"{field}[{index}]")
        _require_text(tag["tag_id"], f"{field}[{index}].tag_id")
        _require_text(tag["code"], f"{field}[{index}].code")
        _require_text(tag["name"], f"{field}[{index}].name")
        color = tag["color"]
        if color is not None and (not isinstance(color, str) or not _COLOR.fullmatch(color)):
            raise KpiSnapshotError("kpi_snapshot_invalid", f"{field}[{index}].color 必须是 null 或 #RRGGBB")
        tags.append(tag)
    return tags


def _validate_config_snapshot(snapshot: dict[str, Any], *, task_id: str, generation_id: str) -> None:
    validate_config_snapshot(snapshot)
    if snapshot.get("task_id") != task_id or snapshot.get("generation_id") != generation_id:
        raise KpiSnapshotError("kpi_snapshot_invalid", "配置快照任务或 generation 不一致")
    if snapshot.get("schema_version") != CONFIG_SNAPSHOT_SCHEMA_VERSION:
        raise KpiSnapshotError("kpi_snapshot_invalid", "配置快照 schema_version 非法")


def _validate_row(row: dict[str, Any], *, config: dict[str, Any]) -> None:
    _require_keys(row, _ROW_KEYS, "result row")
    result_id = _require_text(row["result_id"], "result row.result_id")
    if not _RESULT_ID.fullmatch(result_id):
        raise KpiSnapshotError("kpi_snapshot_invalid", "result_id 必须是 kr_ + 32 位小写十六进制")
    unit_id = _require_text(row["measurement_unit_id"], "result row.measurement_unit_id")
    unit = next((item for item in config["measurement_units"] if item["measurement_unit_id"] == unit_id), None)
    if unit is None:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row 引用了未冻结测量单元")

    obj = _require_dict(row["object"], "result row.object")
    _require_keys(obj, _OBJECT_KEYS, "result row.object")
    object_key = _require_text(obj["object_key"], "result row.object.object_key")
    _require_text(obj["display_name"], "result row.object.display_name")
    if object_key not in {item["object_key"] for item in unit["objects"]}:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row 引用了未冻结对象")

    metric = _require_dict(row["metric"], "result row.metric")
    _require_keys(metric, _METRIC_KEYS, "result row.metric")
    metric_definition_id = _require_text(metric["metric_definition_id"], "result row.metric.metric_definition_id")
    definition = next(
        (item for item in unit["metrics"] if item["metric_definition_id"] == metric_definition_id),
        None,
    )
    if definition is None:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row 引用了未冻结指标")
    for key in ("metric_id", "name_zh", "name_en", "unit_code", "display_unit", "source_column"):
        if metric.get(key) != definition.get(key):
            raise KpiSnapshotError(
                "kpi_snapshot_invalid",
                f"result row.metric.{key} 与冻结配置不一致",
                {"metric_definition_id": metric_definition_id},
            )
    if metric["unit_code"] not in {"percent", "count", "bytes", "millicores", "unknown"}:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.metric.unit_code 非法")

    behavior = _require_text(row["primary_behavior"], "result row.primary_behavior")
    if behavior not in PRIMARY_BEHAVIORS or behavior != definition.get("primary_behavior"):
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.primary_behavior 与冻结配置不一致")
    _require_text(row["primary_behavior_label"], "result row.primary_behavior_label")
    tags = _validate_tag_list(row["additional_tags"], "result row.additional_tags")
    if tags != definition.get("additional_tags", []):
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.additional_tags 与冻结配置不一致")
    if not isinstance(row["is_team_focus"], bool):
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.is_team_focus 必须是布尔值")
    if row["is_team_focus"] != any(tag["code"] == "team_focus" for tag in tags):
        raise KpiSnapshotError("kpi_snapshot_invalid", "is_team_focus 与冻结标签不一致")

    status = _require_text(row["status"], "result row.status")
    if status not in RESULT_STATUSES:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.status 非法")
    reason = row["status_reason"]
    if reason is not None and reason not in STATUS_REASONS:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.status_reason 非法")
    if row["status_detail"] is not None:
        _require_text(row["status_detail"], "result row.status_detail")

    today = _require_dict(row["today"], "result row.today")
    _require_keys(today, _TODAY_KEYS, "result row.today")
    if today["date"] is not None and not _DATE.fullmatch(_require_text(today["date"], "result row.today.date")):
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.today.date 非法")
    if today["value"] is not None:
        _require_number(today["value"], "result row.today.value")
    if today["aggregation"] not in AGGREGATIONS or today["aggregation"] != BEHAVIOR_AGGREGATION[behavior]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.today.aggregation 与主行为不一致")
    if today["unit"] != metric["unit_code"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.today.unit 与 metric.unit_code 不一致")
    _require_int(today["point_count"], "result row.today.point_count")

    trend = row["trend"]
    if not isinstance(trend, list) or len(trend) > 3:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.trend 必须是最多 3 个元素的数组")
    for index, point in enumerate(trend):
        item = _require_dict(point, f"result row.trend[{index}]")
        _require_keys(item, _TREND_KEYS, f"result row.trend[{index}]")
        if not _DATE.fullmatch(_require_text(item["date"], f"result row.trend[{index}].date")):
            raise KpiSnapshotError("kpi_snapshot_invalid", "trend.date 非法")
        if item["value"] is not None:
            _require_number(item["value"], f"result row.trend[{index}].value")
        if item["aggregation"] != BEHAVIOR_AGGREGATION[behavior]:
            raise KpiSnapshotError("kpi_snapshot_invalid", "trend.aggregation 与主行为不一致")
        _require_int(item["point_count"], f"result row.trend[{index}].point_count")

    baseline = _require_dict(row["baseline"], "result row.baseline")
    _require_keys(baseline, _BASELINE_KEYS, "result row.baseline")
    baseline_status = _require_text(baseline["status"], "result row.baseline.status")
    if baseline_status not in BASELINE_STATUSES:
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.baseline.status 非法")
    if behavior == "cpu_guard":
        if baseline_status not in {"configured", "missing"}:
            raise KpiSnapshotError("kpi_snapshot_invalid", "CPU 基线状态非法")
        if baseline_status == "configured" and baseline["value_percent"] is None:
            raise KpiSnapshotError("kpi_snapshot_invalid", "已配置 CPU 基线必须提供 value_percent")
    elif baseline_status != "not_applicable":
        raise KpiSnapshotError("kpi_snapshot_invalid", "非 CPU 指标基线必须为 not_applicable")
    if baseline["value_percent"] is not None:
        _require_number(baseline["value_percent"], "result row.baseline.value_percent")
    if baseline["frozen_at"] is not None:
        _validate_utc_millis(baseline["frozen_at"], "result row.baseline.frozen_at")

    quality = _require_dict(row["data_quality"], "result row.data_quality")
    _require_keys(quality, _DATA_QUALITY_KEYS, "result row.data_quality")
    for key in _DATA_QUALITY_KEYS:
        _require_int(quality[key], f"result row.data_quality.{key}")

    evidence = _require_dict(row["evidence"], "result row.evidence")
    _require_keys(evidence, _EVIDENCE_REF_KEYS, "result row.evidence")
    if not isinstance(evidence["available"], bool):
        raise KpiSnapshotError("kpi_snapshot_invalid", "result row.evidence.available 必须是布尔值")
    evidence_id = _require_text(evidence["evidence_id"], "result row.evidence.evidence_id")
    if not _EVIDENCE_ID.fullmatch(evidence_id):
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence_id 必须是 ev_ + 32 位小写十六进制")
    reason_value = evidence["unavailable_reason"]
    if reason_value is not None and reason_value not in EVIDENCE_UNAVAILABLE_REASONS:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.unavailable_reason 非法")
    if evidence["available"] and reason_value is not None:
        raise KpiSnapshotError("kpi_snapshot_invalid", "可用 evidence 不得填写 unavailable_reason")
    if not evidence["available"] and reason_value is None:
        raise KpiSnapshotError("kpi_snapshot_invalid", "不可用 evidence 必须填写 unavailable_reason")


def _validate_window(window: dict[str, Any], field_name: str) -> None:
    _require_keys(window, _WINDOW_KEYS, field_name)
    if not _DATE.fullmatch(_require_text(window["anchor_date"], f"{field_name}.anchor_date")):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field_name}.anchor_date 非法")
    _validate_utc_millis(window["start_at"], f"{field_name}.start_at")
    _validate_utc_millis(window["end_at"], f"{field_name}.end_at")
    if window["timezone"] != "Asia/Shanghai":
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field_name}.timezone 必须是 Asia/Shanghai")


def _validate_evidence_window(window: dict[str, Any], field_name: str) -> None:
    _require_keys(window, _EVIDENCE_WINDOW_KEYS, field_name)
    _validate_utc_millis(window["start_at"], f"{field_name}.start_at")
    _validate_utc_millis(window["end_at"], f"{field_name}.end_at")
    if window["timezone"] != "Asia/Shanghai":
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field_name}.timezone 必须是 Asia/Shanghai")


def _validate_source_file(item: dict[str, Any], field_name: str) -> None:
    _require_keys(item, _SOURCE_FILE_KEYS, field_name)
    _require_text(item["source_file_id"], f"{field_name}.source_file_id")
    _validate_relative_path(item["relative_path"], f"{field_name}.relative_path")
    _require_int(item["size_bytes"], f"{field_name}.size_bytes")
    _validate_sha256(item["sha256"], f"{field_name}.sha256")


def _validate_selection(selection: dict[str, Any], field_name: str) -> None:
    _require_keys(selection, _SELECTION_KEYS, field_name)
    if selection["volume"] != 0:
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field_name}.volume 必须为 0")
    period = selection["period_minutes"]
    if period is not None and period not in {5, 15, 30, 60}:
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field_name}.period_minutes 非法")
    if not isinstance(selection["source_files"], list):
        raise KpiSnapshotError("kpi_snapshot_invalid", f"{field_name}.source_files 必须是数组")
    for index, item in enumerate(selection["source_files"]):
        source = _require_dict(item, f"{field_name}.source_files[{index}]")
        _validate_source_file(source, f"{field_name}.source_files[{index}]")


def _validate_task_context(context: dict[str, Any]) -> None:
    _require_keys(context, frozenset({"province", "operator", "product", "version"}), "task_context")
    for key in ("province", "operator", "product", "version"):
        if context[key] is not None:
            _require_text(context[key], f"task_context.{key}")


def _unit_map(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {unit["measurement_unit_id"]: unit for unit in config["measurement_units"]}


def _metric_map(unit: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {metric["metric_definition_id"]: metric for metric in unit["metrics"]}


def _validate_summary(
    summary: dict[str, Any],
    *,
    task_id: str,
    generation_id: str,
    config: dict[str, Any],
    config_sha256: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    _require_keys(summary, _SUMMARY_KEYS, "summary")
    if summary["schema_version"] != SUMMARY_SCHEMA_VERSION:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary schema_version 非法")
    if summary["task_id"] != task_id or summary["generation_id"] != generation_id:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary 任务或 generation 不一致")
    if summary["rule_version"] != RULE_VERSION:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary rule_version 非法")
    if summary["config_snapshot_sha256"] != config_sha256:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary 配置摘要与 config-snapshot 不一致")
    _validate_utc_millis(summary["generated_at"], "summary.generated_at")
    state = summary["result_state"]
    reason = summary["state_reason"]
    if state not in RESULT_STATES:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary.result_state 非法")
    if reason not in STATE_REASONS:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary.state_reason 非法")
    allowed_reasons = {
        "ready": {None},
        "partial": {"partial_source_errors", "configuration_conflict"},
        "empty": {"no_matching_files", "no_effective_points"},
        "unjudgeable": {"no_valid_start_time", "configuration_conflict"},
    }
    if reason not in allowed_reasons[state]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary result_state 与 state_reason 不匹配")
    _validate_task_context(_require_dict(summary["task_context"], "summary.task_context"))

    units = summary["units"]
    if not isinstance(units, list):
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary.units 必须是数组")
    config_units = _unit_map(config)
    seen_units: set[str] = set()
    status_counts = {name: 0 for name in UNIT_STATUSES}
    unit_results: dict[str, int] = {}
    unit_attention: dict[str, int] = {}
    for index, item in enumerate(units):
        unit = _require_dict(item, f"summary.units[{index}]")
        _require_keys(unit, _UNIT_SUMMARY_KEYS, f"summary.units[{index}]")
        unit_id = _require_text(unit["measurement_unit_id"], f"summary.units[{index}].measurement_unit_id")
        if unit_id in seen_units or unit_id not in config_units:
            raise KpiSnapshotError("kpi_snapshot_invalid", "summary 测量单元重复或未冻结")
        seen_units.add(unit_id)
        config_unit = config_units[unit_id]
        if unit["measurement_unit_name"] != config_unit["name_zh"]:
            raise KpiSnapshotError("kpi_snapshot_invalid", "summary 测量单元中文名与冻结配置不一致")
        if unit["measurement_unit_name_en"] != config_unit["name_en"]:
            raise KpiSnapshotError("kpi_snapshot_invalid", "summary 测量单元英文名与冻结配置不一致")
        if unit["measurement_unit_type"] != unit_id:
            raise KpiSnapshotError("kpi_snapshot_invalid", "summary 测量单元类型非法")
        status = _require_text(unit["status"], f"summary.units[{index}].status")
        if status not in UNIT_STATUSES:
            raise KpiSnapshotError("kpi_snapshot_invalid", "summary 测量单元状态非法")
        status_counts[status] += 1
        if unit["status_reason"] is not None:
            _require_text(unit["status_reason"], f"summary.units[{index}].status_reason")
        _validate_window(
            _require_dict(unit["window"], f"summary.units[{index}].window"), f"summary.units[{index}].window"
        )
        _validate_selection(
            _require_dict(unit["selection"], f"summary.units[{index}].selection"),
            f"summary.units[{index}].selection",
        )
        unit_results[unit_id] = _require_int(
            unit["metric_results_total"], f"summary.units[{index}].metric_results_total"
        )
        unit_attention[unit_id] = _require_int(
            unit["needs_attention_total"], f"summary.units[{index}].needs_attention_total"
        )

    actual_unit_results: dict[str, int] = {unit_id: 0 for unit_id in seen_units}
    actual_unit_attention: dict[str, int] = {unit_id: 0 for unit_id in seen_units}
    primary_counts = {key: 0 for key in PRIMARY_BEHAVIOR_COUNT_KEYS}
    status_totals = {"data_error": 0, "unjudgeable": 0, "no_baseline": 0}
    needs_attention = 0
    team_focus = 0
    evidence_available = 0
    for row in rows:
        unit_id = row["measurement_unit_id"]
        actual_unit_results[unit_id] = actual_unit_results.get(unit_id, 0) + 1
        status = row["status"]
        if status in NEEDS_ATTENTION_STATUSES:
            needs_attention += 1
            actual_unit_attention[unit_id] = actual_unit_attention.get(unit_id, 0) + 1
        if row["is_team_focus"]:
            team_focus += 1
        if status in status_totals:
            status_totals[status] += 1
        if row["evidence"]["available"]:
            evidence_available += 1
        behavior = row["primary_behavior"]
        primary_counts[behavior] = primary_counts.get(behavior, 0) + 1

    if actual_unit_results != unit_results or actual_unit_attention != unit_attention:
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary 测量单元结果计数与 result 行不一致")

    counts = _require_dict(summary["counts"], "summary.counts")
    _require_keys(counts, frozenset(SUMMARY_COUNT_KEYS), "summary.counts")
    expected_counts = {
        "measurement_units_total": len(units),
        "measurement_units_ready": status_counts["ready"],
        "measurement_units_empty": status_counts["empty"],
        "measurement_units_skipped": status_counts["skipped"],
        "measurement_units_unjudgeable": status_counts["unjudgeable"],
        "measurement_units_configuration_conflict": status_counts["configuration_conflict"],
        "measurement_units_data_error": status_counts["data_error"],
        "metric_results_total": len(rows),
        "needs_attention_total": needs_attention,
        "team_focus_total": team_focus,
        "all_metrics_total": len(rows),
        "data_error_total": status_totals["data_error"],
        "unjudgeable_total": status_totals["unjudgeable"],
        "no_baseline_total": status_totals["no_baseline"],
        "evidence_available_total": evidence_available,
    }
    for key in SUMMARY_COUNT_KEYS:
        if _require_int(counts[key], f"summary.counts.{key}") != expected_counts[key]:
            raise KpiSnapshotError(
                "kpi_snapshot_invalid",
                f"summary.counts.{key} 与 result 行汇总不一致",
                {"expected": expected_counts[key], "actual": counts[key]},
            )

    primary = _require_dict(summary["primary_behavior_counts"], "summary.primary_behavior_counts")
    _require_keys(primary, frozenset(PRIMARY_BEHAVIOR_COUNT_KEYS), "summary.primary_behavior_counts")
    for key in PRIMARY_BEHAVIOR_COUNT_KEYS:
        if _require_int(primary[key], f"summary.primary_behavior_counts.{key}") != primary_counts[key]:
            raise KpiSnapshotError("kpi_snapshot_invalid", f"summary.primary_behavior_counts.{key} 与 result 行不一致")
    return summary


def _validate_evidence(
    evidence: dict[str, Any],
    *,
    task_id: str,
    generation_id: str,
    row: dict[str, Any],
) -> None:
    _require_keys(evidence, _EVIDENCE_KEYS, "evidence")
    if evidence["schema_version"] != EVIDENCE_SCHEMA_VERSION:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence schema_version 非法")
    if evidence["task_id"] != task_id or evidence["generation_id"] != generation_id:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 任务或 generation 不一致")
    evidence_id = _require_text(evidence["evidence_id"], "evidence.evidence_id")
    if not _EVIDENCE_ID.fullmatch(evidence_id) or evidence_id != row["evidence"]["evidence_id"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence_id 与 result 行不一致")
    if evidence["result_id"] != row["result_id"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.result_id 与 result 行不一致")

    unit = _require_dict(evidence["measurement_unit"], "evidence.measurement_unit")
    _require_keys(
        unit, frozenset({"measurement_unit_id", "name_zh", "measurement_unit_type"}), "evidence.measurement_unit"
    )
    if unit["measurement_unit_id"] != row["measurement_unit_id"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 测量单元与 result 行不一致")

    obj = _require_dict(evidence["object"], "evidence.object")
    _require_keys(obj, _OBJECT_KEYS, "evidence.object")
    if obj["object_key"] != row["object"]["object_key"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 对象与 result 行不一致")

    metric = _require_dict(evidence["metric"], "evidence.metric")
    _require_keys(
        metric,
        frozenset(
            {
                "metric_definition_id",
                "metric_id",
                "name_zh",
                "name_en",
                "unit_code",
                "display_unit",
                "primary_behavior",
                "source_column",
                "additional_tags",
            }
        ),
        "evidence.metric",
    )
    for key in (
        "metric_definition_id",
        "metric_id",
        "name_zh",
        "name_en",
        "unit_code",
        "display_unit",
        "source_column",
    ):
        if metric.get(key) != row["metric"].get(key):
            raise KpiSnapshotError("kpi_snapshot_invalid", f"evidence.metric.{key} 与 result 行不一致")
    if metric["unit_code"] != row["metric"]["unit_code"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.metric.unit_code 与 result 行不一致")
    if metric["primary_behavior"] != row["primary_behavior"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.metric.primary_behavior 与 result 行不一致")
    if _validate_tag_list(metric["additional_tags"], "evidence.metric.additional_tags") != row["additional_tags"]:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.metric.additional_tags 与 result 行不一致")

    window = _require_dict(evidence["window"], "evidence.window")
    _validate_evidence_window(window, "evidence.window")
    _validate_selection(_require_dict(evidence["selection"], "evidence.selection"), "evidence.selection")

    baseline = _require_dict(evidence["baseline"], "evidence.baseline")
    _require_keys(baseline, _BASELINE_KEYS, "evidence.baseline")
    if baseline["status"] not in BASELINE_STATUSES:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.baseline.status 非法")
    if baseline["value_percent"] is not None:
        _require_number(baseline["value_percent"], "evidence.baseline.value_percent")
    if baseline["frozen_at"] is not None:
        _validate_utc_millis(baseline["frozen_at"], "evidence.baseline.frozen_at")

    summary = _require_dict(evidence["summary"], "evidence.summary")
    summary_keys = frozenset(
        {
            "input_point_count",
            "point_count",
            "effective_point_count",
            "invalid_time_count",
            "not_reliable_count",
            "nonempty_cause_count",
            "invalid_value_count",
        }
    )
    _require_keys(summary, summary_keys, "evidence.summary")
    for key in summary_keys:
        _require_int(summary[key], f"evidence.summary.{key}")

    points = evidence["points"]
    if not isinstance(points, list):
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.points 必须是数组")
    if summary["point_count"] != len(points):
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.summary.point_count 与 points 数量不一致")
    effective = 0
    for index, item in enumerate(points):
        point = _require_dict(item, f"evidence.points[{index}]")
        _require_keys(
            point,
            frozenset(
                {
                    "object_key",
                    "measured_at",
                    "star_at",
                    "end_at",
                    "value",
                    "reliability",
                    "cause",
                    "included_in_calculation",
                    "exclusion_reason",
                    "source_file_id",
                    "source_line",
                }
            ),
            f"evidence.points[{index}]",
        )
        if point["object_key"] != row["object"]["object_key"]:
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 点位对象与 result 行不一致")
        for key in ("measured_at", "star_at", "end_at"):
            _validate_utc_millis(point[key], f"evidence.points[{index}].{key}")
        if not window["start_at"] <= point["star_at"] <= window["end_at"]:
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 点位超出三天窗口")
        _require_number(point["value"], f"evidence.points[{index}].value")
        _require_text(point["reliability"], f"evidence.points[{index}].reliability")
        if not isinstance(point["cause"], str):
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 点位 cause 必须是字符串")
        if not isinstance(point["included_in_calculation"], bool):
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 点位 included_in_calculation 必须是布尔值")
        exclusion = point["exclusion_reason"]
        if exclusion not in {None, "not_reliable", "nonempty_cause"}:
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 点位 exclusion_reason 非法")
        if point["included_in_calculation"] and exclusion is not None:
            raise KpiSnapshotError("kpi_snapshot_invalid", "参与计算的点位不得填写 exclusion_reason")
        if not point["included_in_calculation"] and exclusion is None:
            raise KpiSnapshotError("kpi_snapshot_invalid", "未参与计算的点位必须填写 exclusion_reason")
        _require_text(point["source_file_id"], f"evidence.points[{index}].source_file_id")
        _require_int(point["source_line"], f"evidence.points[{index}].source_line", minimum=1)
        if point["included_in_calculation"]:
            effective += 1
    if summary["effective_point_count"] != effective:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.summary.effective_point_count 与点位不一致")

    daily = evidence["daily_summary"]
    if not isinstance(daily, list):
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.daily_summary 必须是数组")
    for index, item in enumerate(daily):
        day = _require_dict(item, f"evidence.daily_summary[{index}]")
        _require_keys(day, _TREND_KEYS, f"evidence.daily_summary[{index}]")
        if not _DATE.fullmatch(_require_text(day["date"], f"evidence.daily_summary[{index}].date")):
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.daily_summary.date 非法")
        if day["value"] is not None:
            _require_number(day["value"], f"evidence.daily_summary[{index}].value")
        if day["aggregation"] not in AGGREGATIONS:
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.daily_summary.aggregation 非法")
        _require_int(day["point_count"], f"evidence.daily_summary[{index}].point_count")

    if evidence["empty_state"] not in {None, "no_points"}:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.empty_state 非法")
    if points and evidence["empty_state"] is not None:
        raise KpiSnapshotError("kpi_snapshot_invalid", "非空 evidence 的 empty_state 必须为 null")
    if not points and evidence["empty_state"] != "no_points":
        raise KpiSnapshotError("kpi_snapshot_invalid", "空 evidence 的 empty_state 必须为 no_points")

    sources = evidence["sources"]
    if not isinstance(sources, list):
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.sources 必须是数组")
    for index, item in enumerate(sources):
        source = _require_dict(item, f"evidence.sources[{index}]")
        _require_keys(
            source,
            frozenset({"source_file_id", "relative_path", "period_minutes", "volume", "row_count"}),
            f"evidence.sources[{index}]",
        )
        _require_text(source["source_file_id"], f"evidence.sources[{index}].source_file_id")
        _validate_relative_path(source["relative_path"], f"evidence.sources[{index}].relative_path")
        if source["period_minutes"] not in {5, 15, 30, 60}:
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.sources.period_minutes 非法")
        if source["volume"] != 0:
            raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.sources.volume 必须为 0")
        _require_int(source["row_count"], f"evidence.sources[{index}].row_count")

    errors = evidence["data_errors"]
    if not isinstance(errors, list):
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence.data_errors 必须是数组")
    for index, item in enumerate(errors):
        error = _require_dict(item, f"evidence.data_errors[{index}]")
        _require_keys(
            error, frozenset({"source_file_id", "source_line", "code", "message"}), f"evidence.data_errors[{index}]"
        )
        _require_text(error["source_file_id"], f"evidence.data_errors[{index}].source_file_id")
        _require_int(error["source_line"], f"evidence.data_errors[{index}].source_line", minimum=1)
        _require_text(error["code"], f"evidence.data_errors[{index}].code")
        _require_text(error["message"], f"evidence.data_errors[{index}].message")


class _ShardIdAllocator:
    def __init__(self) -> None:
        self._next = 0

    def next(self) -> str:
        if self._next > 0xFFFF:
            raise KpiSnapshotError("kpi_result_budget_exceeded", "shard 数量超过 4 位十六进制编号空间")
        value = f"{self._next:04x}"
        self._next += 1
        return value


def _build_row_shards(
    task_id: str,
    generation_id: str,
    rows: list[dict[str, Any]],
    allocator: _ShardIdAllocator,
) -> tuple[list[tuple[str, dict[str, Any], int, int]], dict[str, _RowLocation]]:
    shards: list[tuple[str, dict[str, Any], int, int]] = []
    locations: dict[str, _RowLocation] = {}
    for start in range(0, len(rows), MAX_ROW_SHARD_ROWS):
        shard_id = allocator.next()
        path = f"{ROW_SHARD_DIR_NAME}/shard-{shard_id}.json"
        chunk = rows[start : start + MAX_ROW_SHARD_ROWS]
        payload = {
            "schema_version": RESULT_SHARD_SCHEMA_VERSION,
            "task_id": task_id,
            "generation_id": generation_id,
            "shard_kind": "result_rows",
            "shard_id": shard_id,
            "row_start": start,
            "row_count": len(chunk),
            "rows": chunk,
        }
        shards.append((path, payload, start, len(chunk)))
        for offset, row in enumerate(chunk):
            locations[row["result_id"]] = _RowLocation(row["result_id"], path, offset)
    return shards, locations


def _chunk_view_entries(entries: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not entries:
        return []
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_bytes = 0
    for entry in entries:
        entry_bytes = len(canonical_json_bytes(entry)) + 1
        if current and current_bytes + entry_bytes > MAX_SHARD_FILE_BYTES:
            chunks.append(current)
            current = []
            current_bytes = 0
        current.append(entry)
        current_bytes += entry_bytes
    if current:
        chunks.append(current)
    return chunks


def _build_index_shards(
    task_id: str,
    generation_id: str,
    rows: list[dict[str, Any]],
    locations: dict[str, _RowLocation],
    allocator: _ShardIdAllocator,
) -> tuple[
    list[tuple[str, dict[str, Any]]],
    dict[str, list[dict[str, Any]]],
    list[dict[str, Any]],
    dict[int, dict[str, Any]],
]:
    index_files: list[tuple[str, dict[str, Any]]] = []
    view_specs: dict[str, list[dict[str, Any]]] = {}
    view_rows = {
        "needs_attention": [row for row in rows if row["status"] in NEEDS_ATTENTION_STATUSES],
        "team_focus": [row for row in rows if row["is_team_focus"]],
        "all": list(rows),
    }
    for view_name, selected in view_rows.items():
        entries = [
            {
                "ordinal": ordinal,
                "result_id": row["result_id"],
                "result_row_shard": locations[row["result_id"]].shard_path,
                "result_row_offset": locations[row["result_id"]].offset,
            }
            for ordinal, row in enumerate(selected)
        ]
        descriptors: list[dict[str, Any]] = []
        for chunk in _chunk_view_entries(entries):
            shard_id = allocator.next()
            path = f"{INDEX_SHARD_DIR_NAME}/shard-{shard_id}.json"
            payload = {
                "schema_version": RESULT_INDEX_SCHEMA_VERSION,
                "task_id": task_id,
                "generation_id": generation_id,
                "shard_kind": "view",
                "shard_id": shard_id,
                "view": view_name,
                "ordinal_start": chunk[0]["ordinal"],
                "ordinal_end": chunk[-1]["ordinal"],
                "entries": chunk,
            }
            index_files.append((path, payload))
            descriptors.append(
                {
                    "path": path,
                    "shard_kind": "view",
                    "entry_count": len(chunk),
                    "ordinal_start": chunk[0]["ordinal"],
                    "ordinal_end": chunk[-1]["ordinal"],
                }
            )
        view_specs[view_name] = descriptors

    partitions: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        result_id = row["result_id"]
        partition = int(result_id[3:11], 16) % LOOKUP_PARTITION_COUNT
        location = locations[result_id]
        partitions.setdefault(partition, []).append(
            {
                "result_id": result_id,
                "result_row_shard": location.shard_path,
                "result_row_offset": location.offset,
            }
        )
    lookup_specs: dict[int, dict[str, Any]] = {}
    for partition in sorted(partitions):
        entries = sorted(partitions[partition], key=lambda item: item["result_id"])
        shard_id = allocator.next()
        path = f"{INDEX_SHARD_DIR_NAME}/shard-{shard_id}.json"
        payload = {
            "schema_version": RESULT_INDEX_SCHEMA_VERSION,
            "task_id": task_id,
            "generation_id": generation_id,
            "shard_kind": "lookup",
            "shard_id": shard_id,
            "partition": partition,
            "entries": entries,
        }
        index_files.append((path, payload))
        lookup_specs[partition] = {
            "partition": partition,
            "index_shard": {
                "path": path,
                "shard_kind": "lookup",
                "entry_count": len(entries),
            },
        }
    return index_files, view_specs, list(index_files), lookup_specs


def _budget_error(message: str) -> KpiSnapshotError:
    return KpiSnapshotError("kpi_result_budget_exceeded", message)


def _descriptor_for(path: str, payload: bytes) -> dict[str, Any]:
    return {"path": path, "size_bytes": len(payload), "sha256": sha256_bytes(payload)}


def _shard_kind_for(path: str) -> str:
    return "result_row_shard" if path.startswith(f"{ROW_SHARD_DIR_NAME}/") else "result_index_shard"


def _validate_selected_files(files: list[dict[str, Any]], *, config: dict[str, Any]) -> None:
    unit_ids = {unit["measurement_unit_id"] for unit in config["measurement_units"]}
    keys = frozenset({"relative_path", "measurement_unit_ids", "period_minutes", "volume", "size_bytes", "sha256"})
    for index, item in enumerate(files):
        source = _require_dict(item, f"selected_files[{index}]")
        _require_keys(source, keys, f"selected_files[{index}]")
        _validate_relative_path(source["relative_path"], f"selected_files[{index}].relative_path")
        unit_values = source["measurement_unit_ids"]
        if not isinstance(unit_values, list) or not unit_values or len(unit_values) != len(set(unit_values)):
            raise KpiSnapshotError("kpi_snapshot_invalid", "selected_files 测量单元列表非法")
        if any(not isinstance(value, str) or value not in unit_ids for value in unit_values):
            raise KpiSnapshotError("kpi_snapshot_invalid", "selected_files 引用未冻结测量单元")
        if source["period_minutes"] not in {5, 15, 30, 60} or source["volume"] != 0:
            raise KpiSnapshotError("kpi_snapshot_invalid", "selected_files 周期或分卷非法")
        _require_int(source["size_bytes"], f"selected_files[{index}].size_bytes")
        _validate_sha256(source["sha256"], f"selected_files[{index}].sha256")


def _enforce_budgets(rows: list[dict[str, Any]], files: dict[str, bytes], root_bytes: bytes) -> None:
    prefixes = (f"{ROW_SHARD_DIR_NAME}/", f"{INDEX_SHARD_DIR_NAME}/")
    shard_paths = [path for path in files if path.startswith(prefixes)]
    shard_bytes = sum(len(files[path]) for path in shard_paths)
    if len(rows) > MAX_RESULT_ROWS:
        raise _budget_error("result 行数量超过预算")
    if len(shard_paths) > MAX_SHARD_FILES:
        raise _budget_error("shard 文件数量超过预算")
    if shard_bytes > MAX_SHARD_TOTAL_BYTES:
        raise _budget_error("shard 总大小超过预算")
    if any(len(files[path]) > MAX_SHARD_FILE_BYTES for path in shard_paths):
        raise _budget_error("单个 shard 大小超过预算")


def _build_result_root(
    *,
    draft: SnapshotDraft,
    config_sha256: str,
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
    row_shards: list[tuple[str, dict[str, Any], int, int]],
    index_shards: list[tuple[str, dict[str, Any]]],
    view_specs: dict[str, list[dict[str, Any]]],
    lookup_specs: dict[int, dict[str, Any]],
    shard_files: dict[str, bytes],
) -> dict[str, Any]:
    enriched_views: dict[str, dict[str, Any]] = {}
    view_rows = {
        "needs_attention": [row for row in rows if row["status"] in NEEDS_ATTENTION_STATUSES],
        "team_focus": [row for row in rows if row["is_team_focus"]],
        "all": list(rows),
    }
    for view_name in ("needs_attention", "team_focus", "all"):
        descriptors: list[dict[str, Any]] = []
        for spec in view_specs.get(view_name, []):
            path = spec["path"]
            payload = shard_files[path]
            descriptors.append(
                {
                    "path": path,
                    "shard_kind": spec["shard_kind"],
                    "size_bytes": len(payload),
                    "sha256": sha256_bytes(payload),
                    "entry_count": spec["entry_count"],
                    "ordinal_start": spec["ordinal_start"],
                    "ordinal_end": spec["ordinal_end"],
                }
            )
        enriched_views[view_name] = {"total": len(view_rows[view_name]), "index_shards": descriptors}

    partitions: list[dict[str, Any]] = []
    for partition in sorted(lookup_specs):
        spec = lookup_specs[partition]
        path = spec["index_shard"]["path"]
        payload = shard_files[path]
        partitions.append(
            {
                "partition": partition,
                "index_shard": {
                    "path": path,
                    "shard_kind": "lookup",
                    "size_bytes": len(payload),
                    "sha256": sha256_bytes(payload),
                    "entry_count": spec["index_shard"]["entry_count"],
                },
            }
        )

    result_shards: list[dict[str, Any]] = []
    for path, _payload, row_start, row_count in row_shards:
        payload = shard_files[path]
        result_shards.append(
            {
                "path": path,
                "size_bytes": len(payload),
                "sha256": sha256_bytes(payload),
                "row_start": row_start,
                "row_count": row_count,
            }
        )

    shard_paths = [path for path, _payload, _start, _count in row_shards] + [path for path, _payload in index_shards]
    shard_size = sum(len(shard_files[path]) for path in shard_paths)
    evidence_total = sum(1 for row in rows if row["evidence"]["available"])
    return {
        "schema_version": RESULT_SCHEMA_VERSION,
        "task_id": draft.task_id,
        "generation_id": draft.generation_id,
        "generated_at": draft.generated_at,
        "result_state": summary["result_state"],
        "state_reason": summary["state_reason"],
        "config_snapshot": {
            "path": CONFIG_SNAPSHOT_FILE_NAME,
            "size_bytes": len(shard_files[CONFIG_SNAPSHOT_FILE_NAME]),
            "sha256": config_sha256,
        },
        "measurement_units": summary["units"],
        "counts": {
            "metric_results_total": len(rows),
            "needs_attention_total": len(view_rows["needs_attention"]),
            "team_focus_total": len(view_rows["team_focus"]),
            "all_metrics_total": len(view_rows["all"]),
            "evidence_files_total": evidence_total,
        },
        "primary_behavior_counts": summary["primary_behavior_counts"],
        "views": enriched_views,
        "lookup": {
            "algorithm": LOOKUP_ALGORITHM,
            "partition_count": LOOKUP_PARTITION_COUNT,
            "partitions": partitions,
        },
        "result_shards": result_shards,
        "shard_totals": {
            "row_count": len(rows),
            "row_shard_count": len(row_shards),
            "index_shard_count": len(index_shards),
            "shard_file_count": len(shard_paths),
            "shard_size_bytes": shard_size,
            "max_shard_size_bytes": max((len(shard_files[path]) for path in shard_paths), default=0),
            "max_row_shard_rows": max((count for _path, _payload, _start, count in row_shards), default=0),
        },
    }


def _build_manifest(
    *,
    draft: SnapshotDraft,
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
    row_shards: list[tuple[str, dict[str, Any], int, int]],
    index_shards: list[tuple[str, dict[str, Any]]],
    evidences: list[tuple[str, dict[str, Any]]],
    files: dict[str, bytes],
) -> dict[str, Any]:
    descriptors: list[dict[str, Any]] = []
    fixed_kinds = {
        CONFIG_SNAPSHOT_FILE_NAME: "config_snapshot",
        SUMMARY_FILE_NAME: "summary",
        RESULT_FILE_NAME: "result",
    }
    for path in (CONFIG_SNAPSHOT_FILE_NAME, SUMMARY_FILE_NAME, RESULT_FILE_NAME):
        payload = files[path]
        descriptor = _descriptor_for(path, payload)
        descriptors.append({"path": path, "kind": fixed_kinds[path], "media_type": "application/json", **descriptor})
    for path, _payload, _start, _count in row_shards:
        payload = files[path]
        descriptor = _descriptor_for(path, payload)
        descriptors.append({"path": path, "kind": "result_row_shard", "media_type": "application/json", **descriptor})
    for path, _payload in index_shards:
        payload = files[path]
        descriptor = _descriptor_for(path, payload)
        descriptors.append({"path": path, "kind": "result_index_shard", "media_type": "application/json", **descriptor})
    for path, _payload in evidences:
        payload = files[path]
        descriptor = _descriptor_for(path, payload)
        descriptors.append({"path": path, "kind": "evidence", "media_type": "application/json", **descriptor})

    shard_paths = [path for path, _payload, _start, _count in row_shards] + [path for path, _payload in index_shards]
    shard_bytes = sum(len(files[path]) for path in shard_paths)
    evidence_count = len(evidences)
    effective_points = sum(evidence["summary"]["effective_point_count"] for _path, evidence in evidences)
    data_errors = sum(len(evidence["data_errors"]) for _path, evidence in evidences)
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "task_id": draft.task_id,
        "generation_id": draft.generation_id,
        "generated_at": draft.generated_at,
        "state": "complete",
        "result_state": summary["result_state"],
        "producer": {
            "rule_code": draft.rule_code,
            "rule_version": RULE_VERSION,
            "app_version": draft.app_version,
        },
        "timezone": "Asia/Shanghai",
        "selection": {
            "volume": 0,
            "period_priority_minutes": [15, 30, 60, 5],
            "excluded_period_minutes": [1440],
            "selected_files": draft.selected_files,
            "excluded_counts": draft.excluded_counts,
        },
        "counts": {
            "measurement_units": len(summary["units"]),
            "metric_results": len(rows),
            "result_rows": len(rows),
            "result_row_shards": len(row_shards),
            "result_index_shards": len(index_shards),
            "result_shard_files": len(shard_paths),
            "result_shard_bytes": shard_bytes,
            "evidence_files": evidence_count,
            "effective_points": effective_points,
            "data_errors": data_errors,
        },
        "files": descriptors,
    }


def build_generation_bundle(draft: SnapshotDraft) -> GenerationBundle:
    """构建并自检 generation 的全部 JSON 文件字节。"""
    config_identity = (draft.config_snapshot.get("task_id"), draft.config_snapshot.get("generation_id"))
    if (draft.task_id, draft.generation_id) != config_identity:
        raise KpiSnapshotError("kpi_snapshot_invalid", "config snapshot 任务或 generation 不一致")
    if draft.task_id != draft.summary.get("task_id") or draft.generation_id != draft.summary.get("generation_id"):
        raise KpiSnapshotError("kpi_snapshot_invalid", "summary 任务或 generation 不一致")
    if draft.task_context != draft.summary.get("task_context"):
        raise KpiSnapshotError("kpi_snapshot_invalid", "task_context 与 summary 不一致")
    _validate_utc_millis(draft.generated_at, "generated_at")
    if not isinstance(draft.rows, list) or len(draft.rows) > MAX_RESULT_ROWS:
        raise _budget_error("result 行数量超过预算")
    result_ids: set[str] = set()
    for row in draft.rows:
        _validate_row(row, config=draft.config_snapshot)
        result_id = row["result_id"]
        if result_id in result_ids:
            raise KpiSnapshotError("kpi_snapshot_invalid", "result_id 必须唯一")
        result_ids.add(result_id)
        if row["evidence"]["available"]:
            evidence_id = row["evidence"]["evidence_id"]
            evidence = draft.evidences.get(evidence_id)
            if evidence is None:
                raise KpiSnapshotError("kpi_snapshot_invalid", "可用 result 行缺少 evidence")
            _validate_evidence(evidence, task_id=draft.task_id, generation_id=draft.generation_id, row=row)
    if set(draft.evidences) != {row["evidence"]["evidence_id"] for row in draft.rows if row["evidence"]["available"]}:
        raise KpiSnapshotError("kpi_snapshot_invalid", "evidence 与 result 行映射不一致")
    _validate_selected_files(draft.selected_files, config=draft.config_snapshot)
    excluded_counts = draft.excluded_counts
    if not isinstance(excluded_counts, dict) or set(excluded_counts) != set(EXCLUDED_COUNT_KEYS):
        raise KpiSnapshotError("kpi_snapshot_invalid", "excluded_counts 字段集合不匹配")
    if any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in excluded_counts.values()):
        raise KpiSnapshotError("kpi_snapshot_invalid", "excluded_counts 必须是非负整数")

    config_bytes = canonical_json_bytes(draft.config_snapshot)
    config_sha256 = sha256_bytes(config_bytes)
    summary = _validate_summary(
        draft.summary,
        task_id=draft.task_id,
        generation_id=draft.generation_id,
        config=draft.config_snapshot,
        config_sha256=config_sha256,
        rows=draft.rows,
    )
    allocator = _ShardIdAllocator()
    row_shards, locations = _build_row_shards(draft.task_id, draft.generation_id, draft.rows, allocator)
    index_shards, view_specs, _ordered_specs, lookup_specs = _build_index_shards(
        draft.task_id, draft.generation_id, draft.rows, locations, allocator
    )

    files: dict[str, bytes] = {CONFIG_SNAPSHOT_FILE_NAME: config_bytes}
    summary_bytes = canonical_json_bytes(summary)
    files[SUMMARY_FILE_NAME] = summary_bytes
    evidence_files: list[tuple[str, dict[str, Any]]] = []
    for row in draft.rows:
        if not row["evidence"]["available"]:
            continue
        evidence = draft.evidences[row["evidence"]["evidence_id"]]
        path = f"{EVIDENCE_DIR_NAME}/{row['evidence']['evidence_id']}.json"
        evidence_files.append((path, evidence))
        files[path] = canonical_json_bytes(evidence)
    for shard in row_shards + index_shards:
        path, payload = shard[0], shard[1]
        files[path] = canonical_json_bytes(payload)

    root = _build_result_root(
        draft=draft,
        config_sha256=config_sha256,
        summary=summary,
        rows=draft.rows,
        row_shards=row_shards,
        index_shards=index_shards,
        view_specs=view_specs,
        lookup_specs=lookup_specs,
        shard_files=files,
    )
    root_bytes = canonical_json_bytes(root)
    files[RESULT_FILE_NAME] = root_bytes
    _enforce_budgets(draft.rows, files, root_bytes)

    manifest = _build_manifest(
        draft=draft,
        summary=summary,
        rows=draft.rows,
        row_shards=row_shards,
        index_shards=index_shards,
        evidences=evidence_files,
        files=files,
    )
    manifest_bytes = canonical_json_bytes(manifest)
    files[MANIFEST_FILE_NAME] = manifest_bytes
    return GenerationBundle(
        task_id=draft.task_id,
        generation_id=draft.generation_id,
        generated_at=draft.generated_at,
        config_snapshot=draft.config_snapshot,
        summary=summary,
        root=root,
        manifest=manifest,
        files=files,
        config_snapshot_sha256=config_sha256,
        config_snapshot_descriptor=FileDescriptor(CONFIG_SNAPSHOT_FILE_NAME, len(config_bytes), config_sha256),
        summary_descriptor=FileDescriptor(SUMMARY_FILE_NAME, len(summary_bytes), sha256_bytes(summary_bytes)),
        result_descriptor=FileDescriptor(RESULT_FILE_NAME, len(root_bytes), sha256_bytes(root_bytes)),
        manifest_descriptor=FileDescriptor(MANIFEST_FILE_NAME, len(manifest_bytes), sha256_bytes(manifest_bytes)),
        row_shard_paths=tuple(path for path, _payload, _start, _count in row_shards),
        index_shard_paths=tuple(path for path, _payload in index_shards),
        evidence_paths=tuple(path for path, _payload in evidence_files),
    )


def _require_regular(path: Path, *, field: str = "文件") -> None:
    if path.is_symlink() or not path.is_file():
        raise KpiSnapshotError("kpi_result_manifest_mismatch", f"{field}必须是普通文件", {"path": str(path)})


def _read_bytes(path: Path) -> bytes:
    _require_regular(path)
    return path.read_bytes()


def _parse_json(payload: bytes, field: str) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KpiSnapshotError("kpi_result_manifest_mismatch", f"{field} JSON 解析失败") from exc
    return _require_dict(value, field)


def _walk_regular_files(root: Path) -> set[str]:
    if root.is_symlink() or not root.is_dir():
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "generation 必须是目录", {"path": str(root)})
    paths: set[str] = set()
    for current, dir_names, file_names in os.walk(root):
        current_path = Path(current)
        for name in dir_names:
            if (current_path / name).is_symlink():
                raise KpiSnapshotError("kpi_result_manifest_mismatch", "generation 目录不得包含符号链接")
        for name in file_names:
            relative = current_path.relative_to(root) / name
            relative_text = relative.as_posix()
            paths.add(relative_text)
            _require_regular(root / relative_text, field="generation 文件")
    return paths


def _write_file_bytes(path: Path, payload: bytes) -> None:
    if path.is_symlink():
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "目标文件不得是符号链接")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _fsync_dir(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_tree(root: Path) -> None:
    for current, dir_names, _file_names in os.walk(root, topdown=False):
        for name in dir_names:
            _fsync_dir(Path(current) / name)
    _fsync_dir(root)


def _atomic_write(path: Path, payload: bytes, *, transaction_id: str) -> None:
    temp = path.parent / f".{path.name}.tmp-{transaction_id}"
    _write_file_bytes(temp, payload)
    os.replace(temp, path)
    _fsync_dir(path.parent)


def _write_marker(path: Path, payload: dict[str, Any], *, transaction_id: str) -> None:
    _atomic_write(path, canonical_json_bytes(payload), transaction_id=transaction_id)


def _write_current_tmp(kpi_root: Path, payload: dict[str, Any], *, transaction_id: str) -> Path:
    path = kpi_root / f"{CURRENT_FILE_NAME}.tmp-{transaction_id}"
    _write_file_bytes(path, canonical_json_bytes(payload))
    return path


def _write_commit_marker(kpi_root: Path, payload: dict[str, Any], *, transaction_id: str) -> None:
    _write_marker(kpi_root / PUBLISH_COMMIT_FILE_NAME, payload, transaction_id=transaction_id)


def _marker_payload(raw: bytes | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _marker_identity(marker: dict[str, Any]) -> tuple[Any, ...] | None:
    if marker.get("schema_version") not in {PUBLISH_INTENT_SCHEMA_VERSION, PUBLISH_COMMIT_SCHEMA_VERSION}:
        return None
    if marker.get("filesystem_commit_complete") is False:
        return None
    return (
        marker.get("task_id"),
        marker.get("publish_epoch"),
        marker.get("transaction_id"),
        marker.get("candidate_generation_id", marker.get("candidate", {}).get("generation_id")),
    )


def _current_bytes_from_marker(marker: dict[str, Any]) -> bytes | None:
    if marker.get("schema_version") == PUBLISH_INTENT_SCHEMA_VERSION:
        candidate = marker.get("candidate")
        if not isinstance(candidate, dict):
            return None
        current = candidate.get("current")
        if not isinstance(current, dict):
            return None
        encoded = current.get("raw_bytes_base64")
        if not isinstance(encoded, str):
            return None
        try:
            return base64.b64decode(encoded, validate=True)
        except ValueError:
            return None
    return None


def _old_current_bytes_from_marker(marker: dict[str, Any]) -> bytes | None:
    if marker.get("schema_version") != PUBLISH_INTENT_SCHEMA_VERSION:
        return None
    old = marker.get("old_current")
    if not isinstance(old, dict):
        return None
    encoded = old.get("raw_bytes_base64")
    if not isinstance(encoded, str):
        return None
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError:
        return None


def _validate_descriptor(descriptor: object, *, path: str | None = None, payload: bytes | None = None) -> None:
    if not isinstance(descriptor, dict):
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "文件描述必须是对象")
    if path is not None and descriptor["path"] != path:
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "文件描述路径不一致")
    if payload is not None and descriptor["size_bytes"] != len(payload):
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "文件描述大小不一致")
    if payload is not None and descriptor["sha256"] != sha256_bytes(payload):
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "文件描述哈希不一致")


def _validate_generation(
    generation_root: Path,
    *,
    task_id: str,
    generation_id: str,
) -> dict[str, Any]:
    actual = _walk_regular_files(generation_root)
    manifest_bytes = _read_bytes(generation_root / MANIFEST_FILE_NAME)
    manifest = _parse_json(manifest_bytes, "manifest")
    _require_keys(manifest, _MANIFEST_KEYS, "manifest")
    expected_files = {item["path"] for item in manifest.get("files", []) if isinstance(item, dict)} | {
        MANIFEST_FILE_NAME
    }
    if manifest.get("task_id") != task_id or manifest.get("generation_id") != generation_id:
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "manifest 任务或 generation 不一致")
    if manifest.get("state") != "complete" or manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "manifest 状态或 schema 非法")
    if actual != expected_files:
        raise KpiSnapshotError(
            "kpi_result_manifest_mismatch",
            "manifest 文件集合不匹配",
            {"missing": sorted(expected_files - actual), "extra": sorted(actual - expected_files)},
        )
    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, list) or len(manifest_files) != len(expected_files) - 1:
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "manifest 文件索引非法")
    by_path: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(manifest_files):
        source = _require_dict(item, f"manifest.files[{index}]")
        expected_keys = frozenset({"path", "kind", "media_type", "size_bytes", "sha256"})
        _require_keys(source, expected_keys, f"manifest.files[{index}]")
        if source["path"] in by_path:
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "manifest 文件路径重复")
        payload = _read_bytes(generation_root / source["path"])
        _validate_descriptor(source, path=source["path"], payload=payload)
        by_path[source["path"]] = source

    config_bytes = _read_bytes(generation_root / CONFIG_SNAPSHOT_FILE_NAME)
    config = _parse_json(config_bytes, "config-snapshot")
    _validate_config_snapshot(config, task_id=task_id, generation_id=generation_id)
    config_entry = by_path[CONFIG_SNAPSHOT_FILE_NAME]
    if config_entry["kind"] != "config_snapshot":
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "config-snapshot kind 非法")

    summary_bytes = _read_bytes(generation_root / SUMMARY_FILE_NAME)
    summary = _parse_json(summary_bytes, "summary")
    root_bytes = _read_bytes(generation_root / RESULT_FILE_NAME)
    root = _parse_json(root_bytes, "result")
    _require_keys(
        root,
        frozenset(
            {
                "schema_version",
                "task_id",
                "generation_id",
                "generated_at",
                "result_state",
                "state_reason",
                "config_snapshot",
                "measurement_units",
                "counts",
                "primary_behavior_counts",
                "views",
                "lookup",
                "result_shards",
                "shard_totals",
            }
        ),
        "result",
    )
    if (
        root["schema_version"] != RESULT_SCHEMA_VERSION
        or root["task_id"] != task_id
        or root["generation_id"] != generation_id
    ):
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "result 根身份不一致")

    rows: list[dict[str, Any]] = []
    row_paths: list[str] = []
    for descriptor in root.get("result_shards", []):
        if not isinstance(descriptor, dict):
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "result_shards 描述非法")
        path = descriptor["path"]
        row_paths.append(path)
        shard = _parse_json(_read_bytes(generation_root / path), "result row shard")
        _require_keys(
            shard,
            frozenset(
                {
                    "schema_version",
                    "task_id",
                    "generation_id",
                    "shard_kind",
                    "shard_id",
                    "row_start",
                    "row_count",
                    "rows",
                }
            ),
            "result row shard",
        )
        if shard["schema_version"] != RESULT_SHARD_SCHEMA_VERSION or shard["shard_kind"] != "result_rows":
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "result row shard schema 非法")
        if shard["task_id"] != task_id or shard["generation_id"] != generation_id:
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "result row shard 身份不一致")
        if (
            not isinstance(shard["rows"], list)
            or shard["row_count"] != len(shard["rows"])
            or shard["row_count"] > MAX_ROW_SHARD_ROWS
        ):
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "result row shard 行数非法")
        rows.extend(shard["rows"])
    if [row["result_id"] for row in rows] != list(dict.fromkeys(row["result_id"] for row in rows)):
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "result row shard result_id 重复")
    for row in rows:
        _validate_row(row, config=config)
    _validate_summary(
        summary,
        task_id=task_id,
        generation_id=generation_id,
        config=config,
        config_sha256=sha256_bytes(config_bytes),
        rows=rows,
    )
    expected_evidence = {row["evidence"]["evidence_id"] for row in rows if row["evidence"]["available"]}
    for row in rows:
        if not row["evidence"]["available"]:
            continue
        path = f"{EVIDENCE_DIR_NAME}/{row['evidence']['evidence_id']}.json"
        if path not in by_path:
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "manifest 缺少 evidence")
        evidence = _parse_json(_read_bytes(generation_root / path), "evidence")
        _validate_evidence(evidence, task_id=task_id, generation_id=generation_id, row=row)
    if {path for path in by_path if path.startswith(f"{EVIDENCE_DIR_NAME}/")} != {
        f"{EVIDENCE_DIR_NAME}/{evidence_id}.json" for evidence_id in expected_evidence
    }:
        raise KpiSnapshotError("kpi_result_manifest_mismatch", "evidence 文件集合不一致")

    for view_name, view in root.get("views", {}).items():
        if view_name not in {"needs_attention", "team_focus", "all"} or not isinstance(view, dict):
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "result 视图非法")
        expected_rows = [
            row
            for row in rows
            if view_name == "all"
            or (view_name == "team_focus" and row["is_team_focus"])
            or (view_name == "needs_attention" and row["status"] in NEEDS_ATTENTION_STATUSES)
        ]
        entries: list[dict[str, Any]] = []
        ordinal = 0
        for descriptor in view.get("index_shards", []):
            path = descriptor["path"]
            shard = _parse_json(_read_bytes(generation_root / path), "view index shard")
            if shard["schema_version"] != RESULT_INDEX_SCHEMA_VERSION or shard["shard_kind"] != "view":
                raise KpiSnapshotError("kpi_result_manifest_mismatch", "view index shard schema 非法")
            if shard["view"] != view_name or shard["ordinal_start"] != ordinal:
                raise KpiSnapshotError("kpi_result_manifest_mismatch", "view index ordinal 不连续")
            for entry in shard["entries"]:
                if entry["ordinal"] != ordinal or entry["result_id"] != expected_rows[ordinal]["result_id"]:
                    raise KpiSnapshotError("kpi_result_manifest_mismatch", "view index 定位不一致")
                ordinal += 1
                entries.append(entry)
            ordinal = shard["ordinal_end"] + 1
        if ordinal != len(expected_rows) or view.get("total") != len(expected_rows):
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "result 视图 total 不一致")

    lookup_entries: dict[str, dict[str, Any]] = {}
    for descriptor in root.get("lookup", {}).get("partitions", []):
        path = descriptor["index_shard"]["path"]
        shard = _parse_json(_read_bytes(generation_root / path), "lookup index shard")
        if shard["schema_version"] != RESULT_INDEX_SCHEMA_VERSION or shard["shard_kind"] != "lookup":
            raise KpiSnapshotError("kpi_result_manifest_mismatch", "lookup index shard schema 非法")
        for entry in shard["entries"]:
            if entry["result_id"] in lookup_entries:
                raise KpiSnapshotError("kpi_result_manifest_mismatch", "lookup result_id 重复")
            lookup_entries[entry["result_id"]] = entry

    state = task_db.get_kpi_v7_publication_state(task_id)
    _ = state
    _enforce_budgets(
        rows,
        {
            path: (generation_root / path).read_bytes()
            for path in row_paths + [item["path"] for item in manifest_files if item["kind"] == "result_index_shard"]
        },
        root_bytes,
    )
    return {"config": config, "summary": summary, "rows": rows, "manifest": manifest, "root": root}


def validate_generation(generation_root: Path | str, *, task_id: str) -> dict[str, Any]:
    """校验一个完整 generation；任意哈希、结构或跨文件一致性失败都 fail-closed。"""
    path = Path(generation_root)
    generation_id = path.name
    return _validate_generation(path, task_id=task_id, generation_id=generation_id)


def _cleanup_transaction_files(kpi_root: Path) -> tuple[str, ...]:
    cleaned: list[str] = []
    staging = kpi_root / STAGING_DIR_NAME
    if staging.exists() and not staging.is_symlink():
        shutil.rmtree(staging)
        cleaned.append(str(staging))
    for path in kpi_root.glob(".*.tmp-*"):
        if path.is_file() and not path.is_symlink():
            path.unlink()
            cleaned.append(str(path))
    return tuple(cleaned)


def recover_publication(task_root: Path | str, *, task_id: str) -> RecoveryResult:
    """在独占锁内执行恢复闸门，收敛不可变的发布现场。"""
    kpi_root = Path(task_root) / KPI_DIR_NAME
    current_path = kpi_root / CURRENT_FILE_NAME
    intent_path = kpi_root / PUBLISH_INTENT_FILE_NAME
    current_raw = _read_bytes(current_path) if current_path.exists() else None
    intent_raw = _read_bytes(intent_path) if intent_path.exists() else None
    intent = _marker_payload(intent_raw)
    if intent_raw is not None and intent is None:
        intent_path.unlink(missing_ok=True)
    cleaned = _cleanup_transaction_files(kpi_root)

    if intent is not None:
        candidate_bytes = _current_bytes_from_marker(intent)
        old_bytes = _old_current_bytes_from_marker(intent)
        if current_raw is not None and candidate_bytes is not None and current_raw == candidate_bytes:
            candidate_current = _parse_json(current_raw, "candidate current")
            candidate_id = candidate_current.get("generation_id")
            generation = kpi_root / GENERATIONS_DIR_NAME / str(candidate_id)
            try:
                _validate_generation(generation, task_id=task_id, generation_id=str(candidate_id))
            except KpiSnapshotError:
                raise KpiPublishUncertain("候选 current 与 generation 无法证明完整一致") from None
            commit = {
                "schema_version": PUBLISH_COMMIT_SCHEMA_VERSION,
                "transaction_id": intent["transaction_id"],
                "publish_epoch": intent["publish_epoch"],
                "task_id": task_id,
                "candidate_generation_id": candidate_id,
                "generation_dir": f"{GENERATIONS_DIR_NAME}/{candidate_id}",
                "manifest": candidate_current["files"]["manifest"],
                "current": {
                    "path": CURRENT_FILE_NAME,
                    "size_bytes": len(current_raw),
                    "sha256": sha256_bytes(current_raw),
                },
                "filesystem_commit_complete": True,
                "committed_at": candidate_current["committed_at"],
            }
            _write_commit_marker(kpi_root, commit, transaction_id=str(intent["transaction_id"]))
            marker = "sha256:" + sha256_bytes(canonical_json_bytes(commit))
            task_db.cas_kpi_v7_publication(
                task_id,
                publish_epoch=int(intent["publish_epoch"]),
                transaction_id=str(intent["transaction_id"]),
                current_generation_id=str(candidate_id),
                publish_state="completed",
                last_publish_commit_marker=marker,
            )
            return RecoveryResult("committed", str(candidate_id), candidate_current, marker, cleaned)
        if current_raw is not None and old_bytes is not None and current_raw == old_bytes:
            old_current = _parse_json(current_raw, "old current")
            old_id = old_current.get("generation_id")
            generation = kpi_root / GENERATIONS_DIR_NAME / str(old_id)
            try:
                _validate_generation(generation, task_id=task_id, generation_id=str(old_id))
            except KpiSnapshotError as exc:
                raise KpiPublishUncertain("旧 current 与 generation 无法证明完整一致", {"detail": exc.code}) from None
            candidate_id = intent.get("candidate", {}).get("generation_id")
            if candidate_id and candidate_id != old_id:
                candidate = kpi_root / GENERATIONS_DIR_NAME / str(candidate_id)
                if candidate.exists() and not candidate.is_symlink():
                    shutil.rmtree(candidate)
                    cleaned = (*cleaned, str(candidate))
            intent_path.unlink(missing_ok=True)
            return RecoveryResult("ready", str(old_id), old_current, None, cleaned)
        if current_raw is None and old_bytes is None:
            candidate_id = intent.get("candidate", {}).get("generation_id")
            if candidate_id:
                candidate = kpi_root / GENERATIONS_DIR_NAME / str(candidate_id)
                if candidate.exists() and not candidate.is_symlink():
                    shutil.rmtree(candidate)
                    cleaned = (*cleaned, str(candidate))
            intent_path.unlink(missing_ok=True)
            return RecoveryResult("not_ready", None, None, None, cleaned)
        raise KpiPublishUncertain("发布现场无法唯一证明 old 或 candidate 状态")

    if current_raw is None:
        return RecoveryResult("not_ready", None, None, None, cleaned)
    current = _parse_json(current_raw, "current")
    generation_id = current.get("generation_id")
    generation = kpi_root / GENERATIONS_DIR_NAME / str(generation_id)
    _validate_generation(generation, task_id=task_id, generation_id=str(generation_id))
    return RecoveryResult("ready", str(generation_id), current, None, cleaned)


def gc_generations(task_root: Path | str, *, task_id: str) -> RecoveryResult:
    """清理 active 和 previous 之外的 generation 及无效事务文件。"""
    result = recover_publication(task_root, task_id=task_id)
    if result.current is None:
        return result
    kpi_root = Path(task_root) / KPI_DIR_NAME
    keep = {result.active_generation_id}
    if result.current.get("previous_generation_id"):
        keep.add(result.current["previous_generation_id"])
    cleaned: list[str] = []
    generations = kpi_root / GENERATIONS_DIR_NAME
    if generations.is_dir():
        for path in generations.iterdir():
            if path.name in keep or path.is_symlink() or not path.is_dir():
                continue
            shutil.rmtree(path)
            cleaned.append(str(path))
    if cleaned:
        _fsync_dir(generations)
    return RecoveryResult(
        result.outcome,
        result.active_generation_id,
        result.current,
        result.commit_marker,
        (*result.cleaned_paths, *cleaned),
    )


def read_active_current(task_root: Path | str) -> dict[str, Any]:
    """在共享锁内读取 active current；无 current 或现场未收敛时保持稳定失败。"""
    path = Path(task_root)
    with task_result_lock(path, exclusive=False):
        kpi_root = path / KPI_DIR_NAME
        current_path = kpi_root / CURRENT_FILE_NAME
        if not current_path.exists():
            raise KpiResultNotReady(detail={"reason": "publish_failed"})
        raw = _read_bytes(current_path)
        current = _parse_json(raw, "current")
        generation = kpi_root / GENERATIONS_DIR_NAME / str(current.get("generation_id"))
        _validate_generation(
            generation, task_id=str(current.get("task_id")), generation_id=str(current.get("generation_id"))
        )
        return current


def _build_current(
    bundle: GenerationBundle,
    *,
    old_current: dict[str, Any] | None,
    committed_at: str,
) -> dict[str, Any]:
    previous_manifest = old_current.get("files", {}).get("manifest") if old_current else None
    previous_generation_id = old_current.get("generation_id") if old_current else None
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "task_id": bundle.task_id,
        "generation_id": bundle.generation_id,
        "previous_generation_id": previous_generation_id,
        "previous_manifest": previous_manifest,
        "committed_at": committed_at,
        "generation_dir": f"{GENERATIONS_DIR_NAME}/{bundle.generation_id}",
        "files": {
            "manifest": {
                "path": bundle.manifest_descriptor.path,
                "size_bytes": bundle.manifest_descriptor.size_bytes,
                "sha256": bundle.manifest_descriptor.sha256,
            },
            "config_snapshot": {
                "path": bundle.config_snapshot_descriptor.path,
                "size_bytes": bundle.config_snapshot_descriptor.size_bytes,
                "sha256": bundle.config_snapshot_descriptor.sha256,
            },
            "summary": {
                "path": bundle.summary_descriptor.path,
                "size_bytes": bundle.summary_descriptor.size_bytes,
                "sha256": bundle.summary_descriptor.sha256,
            },
            "result": {
                "path": bundle.result_descriptor.path,
                "size_bytes": bundle.result_descriptor.size_bytes,
                "sha256": bundle.result_descriptor.sha256,
            },
        },
    }


def publish_snapshot(
    task_root: Path | str,
    draft: SnapshotDraft,
    *,
    now: datetime | None = None,
    transaction_id: str | None = None,
) -> PublishResult:
    """以独占锁、恢复闸门和 CAS 发布一个完整 KPI generation。"""
    path = Path(task_root)
    kpi_root = path / KPI_DIR_NAME
    committed_at = utc_millis(now)
    publish_transaction_id = transaction_id or new_transaction_id(now)
    with task_result_lock(path, exclusive=True):
        recovery = recover_publication(path, task_id=draft.task_id)
        current_path = kpi_root / CURRENT_FILE_NAME
        old_current: dict[str, Any] | None = None
        if current_path.exists():
            if recovery.current is None:
                raise KpiPublishUncertain("current 存在但恢复闸门未收敛")
            old_current = recovery.current
        state = task_db.get_kpi_v7_publication_state(draft.task_id)
        expected_epoch = int(state["publish_epoch"]) if state else 0
        expected_transaction = str(state["transaction_id"]) if state else ""
        expected_generation = str(state["current_generation_id"]) if state else ""
        try:
            bundle = build_generation_bundle(draft)
        except KpiSnapshotError:
            _cleanup_transaction_files(kpi_root)
            raise
        candidate = _build_current(bundle, old_current=old_current, committed_at=committed_at)
        candidate_bytes = canonical_json_bytes(candidate)
        publish_epoch = expected_epoch + 1
        if not task_db.begin_kpi_v7_publication(
            draft.task_id,
            expected_publish_epoch=expected_epoch,
            expected_transaction_id=expected_transaction,
            expected_current_generation_id=expected_generation,
            publish_epoch=publish_epoch,
            transaction_id=publish_transaction_id,
            current_generation_id=draft.generation_id,
        ):
            raise KpiSnapshotError("kpi_publish_state_conflict", "发布状态 CAS 失败")

        staging = kpi_root / STAGING_DIR_NAME / draft.generation_id
        generation_root = kpi_root / GENERATIONS_DIR_NAME / draft.generation_id
        try:
            if staging.exists() or generation_root.exists():
                raise KpiSnapshotError("kpi_result_generation_exists", "候选 generation 已存在")
            staging.mkdir(parents=True, exist_ok=False)
            for relative, payload in bundle.files.items():
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                _write_file_bytes(target, payload)
            _fsync_tree(staging)
            _validate_generation(staging, task_id=draft.task_id, generation_id=draft.generation_id)
            generation_root.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, generation_root)
            _fsync_dir(generation_root)
            _fsync_dir(generation_root.parent)
        except KpiSnapshotError:
            if staging.exists() and not staging.is_symlink():
                shutil.rmtree(staging)
            raise

        manifest_descriptor = bundle.manifest_descriptor.as_dict()
        intent = {
            "schema_version": PUBLISH_INTENT_SCHEMA_VERSION,
            "transaction_id": publish_transaction_id,
            "publish_epoch": publish_epoch,
            "task_id": draft.task_id,
            "created_at": committed_at,
            "candidate": {
                "generation_id": draft.generation_id,
                "generation_dir": f"{GENERATIONS_DIR_NAME}/{draft.generation_id}",
                "manifest": manifest_descriptor,
                "current": {
                    "path": CURRENT_FILE_NAME,
                    "size_bytes": len(candidate_bytes),
                    "sha256": sha256_bytes(candidate_bytes),
                    "raw_bytes_base64": base64.b64encode(candidate_bytes).decode("ascii"),
                },
            },
            "old_current": None,
        }
        if old_current is not None:
            old_raw = canonical_json_bytes(old_current)
            intent["old_current"] = {
                "path": CURRENT_FILE_NAME,
                "size_bytes": len(old_raw),
                "sha256": sha256_bytes(old_raw),
                "raw_bytes_base64": base64.b64encode(old_raw).decode("ascii"),
            }
        try:
            _write_marker(kpi_root / PUBLISH_INTENT_FILE_NAME, intent, transaction_id=publish_transaction_id)
            _write_current_tmp(kpi_root, candidate, transaction_id=publish_transaction_id)
            os.replace(kpi_root / f"{CURRENT_FILE_NAME}.tmp-{publish_transaction_id}", current_path)
            _fsync_dir(kpi_root)
        except OSError as exc:
            raise KpiPublishUncertain("current 替换耐久性无法证明", {"os_error": str(exc)}) from None

        commit = {
            "schema_version": PUBLISH_COMMIT_SCHEMA_VERSION,
            "transaction_id": publish_transaction_id,
            "publish_epoch": publish_epoch,
            "task_id": draft.task_id,
            "candidate_generation_id": draft.generation_id,
            "generation_dir": f"{GENERATIONS_DIR_NAME}/{draft.generation_id}",
            "manifest": manifest_descriptor,
            "current": {
                "path": CURRENT_FILE_NAME,
                "size_bytes": len(candidate_bytes),
                "sha256": sha256_bytes(candidate_bytes),
            },
            "filesystem_commit_complete": True,
            "committed_at": committed_at,
        }
        try:
            _write_commit_marker(kpi_root, commit, transaction_id=publish_transaction_id)
        except OSError as exc:
            raise KpiPublishUncertain("publish-commit 耐久性无法证明", {"os_error": str(exc)}) from None
        commit_bytes = canonical_json_bytes(commit)
        commit_marker = "sha256:" + sha256_bytes(commit_bytes)
        if not task_db.cas_kpi_v7_publication(
            draft.task_id,
            publish_epoch=publish_epoch,
            transaction_id=publish_transaction_id,
            current_generation_id=draft.generation_id,
            publish_state="completed",
            last_publish_commit_marker=commit_marker,
        ):
            raise KpiPublishUncertain("发布 DB CAS 无法推进到 completed")
        _cleanup_transaction_files(kpi_root)
        gc_generations(path, task_id=draft.task_id)
        return PublishResult(
            generation_id=draft.generation_id,
            transaction_id=publish_transaction_id,
            publish_epoch=publish_epoch,
            generation_dir=f"{GENERATIONS_DIR_NAME}/{draft.generation_id}",
            current=candidate,
            manifest=bundle.manifest,
            commit=commit,
            commit_marker=commit_marker,
            previous_generation_id=old_current.get("generation_id") if old_current else None,
        )
