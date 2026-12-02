"""KPI v7 summary、metrics 与 evidence 只读查询装配。

本模块只读取已发布的任务私有快照，不写入 snapshot，也不重新解析 CSV。
读取路径和文件数量严格遵守任务结果文件契约：

- summary 只读 ``current.json`` 与 ``summary.json``；
- metrics 只读 ``current.json``、``result.json`` 与当前页相交的 shard；
- evidence 额外读取一个 lookup shard、一个 row shard、``manifest.json`` 和单个 evidence。

所有读取都在任务结果共享锁内完成，任何结构、路径或摘要异常都 fail-closed。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select

from app.models.db import TaskDataPurgeJob, session_factory
from app.models.kpi_v7 import (
    KpiMetricEvidenceV7,
    KpiMetricResultPageV7,
    KpiMetricResultV7,
    KpiPrimaryBehaviorCountsV7,
    KpiResultConfigSnapshotRefV7,
    KpiResultCountsV7,
    KpiResultIndexShardV7,
    KpiResultLookupPartitionV7,
    KpiResultLookupShardRefV7,
    KpiResultLookupV7,
    KpiResultMeasurementUnitV7,
    KpiResultRowShardRefV7,
    KpiResultShardTotalsV7,
    KpiResultViewsV7,
    KpiResultViewV7,
    KpiTaskSummaryV7,
)
from app.services import task_db
from app.services.kpi_v7.errors import KpiConfigError
from app.services.kpi_v7.result_lock import KpiResultBusyError, task_result_lock

_CURRENT_SCHEMA_VERSION = "patrolx.kpi.current/1"
_SUMMARY_SCHEMA_VERSION = "patrolx.kpi.summary/1"
_RESULT_SCHEMA_VERSION = "patrolx.kpi.result/1"
_RESULT_SHARD_SCHEMA_VERSION = "patrolx.kpi.result-shard/1"
_RESULT_INDEX_SCHEMA_VERSION = "patrolx.kpi.result-index/1"
_MANIFEST_SCHEMA_VERSION = "patrolx.kpi.manifest/1"
_EVIDENCE_SCHEMA_VERSION = "patrolx.kpi.evidence/1"

_KPI_DIR_NAME = "kpi"
_GENERATIONS_DIR_NAME = "generations"
_CURRENT_FILE_NAME = "current.json"
_SUMMARY_FILE_NAME = "summary.json"
_RESULT_FILE_NAME = "result.json"
_MANIFEST_FILE_NAME = "manifest.json"
_CONFIG_SNAPSHOT_FILE_NAME = "config-snapshot.json"
_EVIDENCE_DIR_NAME = "evidence"

_MAX_CURRENT_BYTES = 16 * 1024
_MAX_FILE_BYTES = 4 * 1024 * 1024
_MAX_SUMMARY_FILES = 2
_MAX_METRIC_FILES = 10
_MAX_METRIC_SHARDS = 8
_MAX_EVIDENCE_FILES = 6
_MAX_EVIDENCE_SHARDS = 3

_LOOKUP_PARTITION_COUNT = 8
_LOOKUP_ALGORITHM = "u32(result_id[3:11], 16) % partition_count"

_GENERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_RESULT_ID = re.compile(r"^kr_[0-9a-f]{32}$")
_EVIDENCE_ID = re.compile(r"^ev_[0-9a-f]{32}$")
_INDEX_SHARD_PATH = re.compile(r"^result-index/shard-[0-9a-f]{4}\.json$")
_ROW_SHARD_PATH = re.compile(r"^result-shards/shard-[0-9a-f]{4}\.json$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_UTC_MILLIS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

_VIEW_NAMES = ("needs_attention", "team_focus", "all")
_RESULT_STATES = frozenset({"ready", "partial", "empty", "unjudgeable"})
_STATE_REASONS = frozenset(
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

_CURRENT_KEYS = frozenset(
    {
        "schema_version",
        "task_id",
        "generation_id",
        "previous_generation_id",
        "previous_manifest",
        "committed_at",
        "generation_dir",
        "files",
    }
)
_CURRENT_FILES_KEYS = frozenset({"manifest", "config_snapshot", "summary", "result"})
_DESCRIPTOR_KEYS = frozenset({"path", "size_bytes", "sha256"})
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
_SUMMARY_COUNT_KEYS = frozenset(
    {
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
    }
)
_PRIMARY_BEHAVIOR_COUNT_KEYS = frozenset({"display_only", "success_rate", "failure_count", "cpu_guard", "memory_guard"})
_UNIT_KEYS = frozenset(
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
_RESULT_ROOT_KEYS = frozenset(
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
)
_RESULT_COUNT_KEYS = frozenset(
    {
        "metric_results_total",
        "needs_attention_total",
        "team_focus_total",
        "all_metrics_total",
        "evidence_files_total",
    }
)
_VIEWS_KEYS = frozenset(_VIEW_NAMES)
_VIEW_KEYS = frozenset({"total", "index_shards"})
_VIEW_INDEX_DESCRIPTOR_KEYS = frozenset(
    {"path", "shard_kind", "size_bytes", "sha256", "entry_count", "ordinal_start", "ordinal_end"}
)
_VIEW_INDEX_FILE_KEYS = frozenset(
    {
        "schema_version",
        "task_id",
        "generation_id",
        "shard_kind",
        "shard_id",
        "view",
        "ordinal_start",
        "ordinal_end",
        "entries",
    }
)
_VIEW_ENTRY_KEYS = frozenset({"ordinal", "result_id", "result_row_shard", "result_row_offset"})
_LOOKUP_KEYS = frozenset({"algorithm", "partition_count", "partitions"})
_LOOKUP_PARTITION_KEYS = frozenset({"partition", "index_shard"})
_LOOKUP_DESCRIPTOR_KEYS = frozenset({"path", "shard_kind", "size_bytes", "sha256", "entry_count"})
_LOOKUP_FILE_KEYS = frozenset(
    {"schema_version", "task_id", "generation_id", "shard_kind", "shard_id", "partition", "entries"}
)
_LOOKUP_ENTRY_KEYS = frozenset({"result_id", "result_row_shard", "result_row_offset"})
_ROW_SHARD_DESCRIPTOR_KEYS = frozenset({"path", "size_bytes", "sha256", "row_start", "row_count"})
_ROW_SHARD_FILE_KEYS = frozenset(
    {"schema_version", "task_id", "generation_id", "shard_kind", "shard_id", "row_start", "row_count", "rows"}
)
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
_EVIDENCE_REF_KEYS = frozenset({"available", "evidence_id", "unavailable_reason"})
_SHARD_TOTALS_KEYS = frozenset(
    {
        "row_count",
        "row_shard_count",
        "index_shard_count",
        "shard_file_count",
        "shard_size_bytes",
        "max_shard_size_bytes",
        "max_row_shard_rows",
    }
)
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
_MANIFEST_DESCRIPTOR_KEYS = frozenset({"path", "kind", "media_type", "size_bytes", "sha256"})


class KpiMetricResultNotFoundError(KpiConfigError):
    """按 result_id 定位结果行失败。"""

    def __init__(self, task_id: str, result_id: str) -> None:
        super().__init__(
            404,
            "kpi_metric_result_not_found",
            "KPI 结果不存在",
            {"task_id": task_id, "metric_result_id": result_id},
        )


class KpiGenerationStaleError(KpiConfigError):
    """请求的 generation 已不是当前代。"""

    def __init__(self, task_id: str, active_generation_id: str, requested_generation_id: str) -> None:
        super().__init__(
            409,
            "kpi_result_generation_stale",
            "KPI 结果 generation 已过期",
            {
                "task_id": task_id,
                "active_generation_id": active_generation_id,
                "requested_generation_id": requested_generation_id,
            },
        )


class KpiEvidenceUnavailableError(KpiConfigError):
    """单个 evidence 文件不可用，不影响结果快照。"""

    def __init__(
        self,
        *,
        reason: str,
        task_id: str,
        generation_id: str,
        evidence_id: str,
        result_id: str,
        object_key: str,
    ) -> None:
        super().__init__(
            424,
            "kpi_evidence_unavailable",
            "KPI 证据不可用",
            {
                "reason": reason,
                "retryable": reason == "read_failed",
                "recovery_hint": "重建任务结果或重新读取该证据",
                "task_id": task_id,
                "generation_id": generation_id,
                "evidence_id": evidence_id,
                "result_id": result_id,
                "object_key": object_key,
            },
        )


class _EvidenceFileFailure(Exception):
    """evidence 文件读取失败；``reason`` 映射为契约枚举。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class _ReadLedger:
    """单次查询的文件读取预算。"""

    max_files: int
    max_shards: int | None
    files: int = 0
    shards: int = 0

    def count_file(self, field: str, *, shard: bool = False) -> None:
        self.files += 1
        if self.files > self.max_files:
            raise KpiConfigError(
                409,
                "kpi_result_budget_exceeded",
                "KPI 结果读取超过文件预算",
                {"field": field, "limit": self.max_files},
            )
        if shard:
            self.shards += 1
            if self.max_shards is not None and self.shards > self.max_shards:
                raise KpiConfigError(
                    409,
                    "kpi_result_budget_exceeded",
                    "KPI 结果读取超过 shard 预算",
                    {"field": field, "limit": self.max_shards},
                )


@dataclass(frozen=True, slots=True)
class _QueryContext:
    """锁内已校验的当前代定位。"""

    task_root: Path
    kpi_root: Path
    generation_root: Path
    current: dict[str, Any]
    generation_id: str
    ledger: _ReadLedger


def _mismatch(message: str) -> KpiConfigError:
    return KpiConfigError(500, "kpi_result_manifest_mismatch", message)


def _require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _mismatch(f"{field} 必须是对象")
    return value


def _require_keys(value: dict[str, Any], expected: frozenset[str], field: str) -> None:
    if set(value) != expected:
        raise _mismatch(f"{field} 字段集合不匹配")


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _mismatch(f"{field} 必须是非空字符串")
    return value


def _require_int(value: Any, field: str, *, minimum: int = 0, maximum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise _mismatch(f"{field} 必须是不小于 {minimum} 的整数")
    if maximum is not None and value > maximum:
        raise _mismatch(f"{field} 不得超过 {maximum}")
    return value


def _validate_sha256(value: Any, field: str) -> str:
    text_value = _require_text(value, field)
    if not _SHA256.fullmatch(text_value):
        raise _mismatch(f"{field} 非法")
    return text_value


def _validate_utc_millis(value: Any, field: str) -> str:
    text_value = _require_text(value, field)
    if not _UTC_MILLIS.fullmatch(text_value):
        raise _mismatch(f"{field} 非法")
    return text_value


def _validate_relative(value: Any, field: str, *, expected: str | None = None) -> PurePosixPath:
    """校验快照内相对路径，拒绝绝对路径、反斜杠、空片段和越界片段。"""
    text_value = _require_text(value, field)
    if "\x00" in text_value or "\\" in text_value or text_value.startswith("/"):
        raise _mismatch(f"{field} 必须是安全的 POSIX 相对路径")
    if any(segment in {"", ".", ".."} for segment in text_value.split("/")):
        raise _mismatch(f"{field} 包含非法路径片段")
    path = PurePosixPath(text_value)
    if expected is not None and str(path) != expected:
        raise _mismatch(f"{field} 与固定位置不一致")
    return path


def _validate_descriptor(value: Any, field: str, *, expected_path: str) -> dict[str, Any]:
    descriptor = _require_dict(value, field)
    _require_keys(descriptor, _DESCRIPTOR_KEYS, field)
    _validate_relative(descriptor.get("path"), f"{field}.path", expected=expected_path)
    _require_int(descriptor.get("size_bytes"), f"{field}.size_bytes")
    _validate_sha256(descriptor.get("sha256"), f"{field}.sha256")
    return descriptor


def _require_directory(path: Path, field: str) -> Path:
    if path.is_symlink() or not path.is_dir():
        raise _mismatch(f"{field} 必须是真实目录")
    return path


def _resolve_under(root: Path, relative: PurePosixPath, field: str) -> Path:
    """逐层解析相对路径，拒绝符号链接并确认中间目录。"""
    current = root
    parts = relative.parts
    for index, part in enumerate(parts):
        current = current / part
        if current.is_symlink():
            raise _mismatch(f"{field} 路径不得包含符号链接")
        if index < len(parts) - 1 and not current.is_dir():
            raise _mismatch(f"{field} 中间目录非法")
    return current


def _read_bounded(
    path: Path,
    field: str,
    ledger: _ReadLedger,
    *,
    maximum: int = _MAX_FILE_BYTES,
    shard: bool = False,
) -> bytes:
    """以固定上限读取普通文件；读取前先计入预算。"""
    ledger.count_file(field, shard=shard)
    if path.is_symlink() or not path.is_file():
        raise _mismatch(f"{field} 文件缺失或不是普通文件")
    try:
        with path.open("rb") as handle:
            payload = handle.read(maximum + 1)
    except OSError as exc:
        raise _mismatch(f"{field} 读取失败") from exc
    if len(payload) > maximum:
        raise _mismatch(f"{field} 超过读取预算")
    return payload


def _parse_json(payload: bytes, field: str) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _mismatch(f"{field} JSON 非法") from exc
    return _require_dict(value, field)


def _read_descriptor_file(
    context: _QueryContext,
    descriptor: Any,
    *,
    field: str,
    expected_path: str,
) -> tuple[bytes, dict[str, Any]]:
    validated = _validate_descriptor(descriptor, f"current.files.{field}", expected_path=expected_path)
    relative = _validate_relative(validated["path"], f"current.files.{field}.path", expected=expected_path)
    resolved = _resolve_under(context.generation_root, relative, field)
    payload = _read_bounded(resolved, field, context.ledger)
    if len(payload) != validated["size_bytes"]:
        raise _mismatch(f"{field} 大小不一致")
    if hashlib.sha256(payload).hexdigest() != validated["sha256"]:
        raise _mismatch(f"{field} 摘要不一致")
    return payload, _parse_json(payload, field)


def _require_identity(payload: dict[str, Any], task_id: str, generation_id: str, field: str) -> None:
    if payload.get("task_id") != task_id or payload.get("generation_id") != generation_id:
        raise _mismatch(f"{field} 身份不一致")


def _has_exact_completed_fence(task_id: str) -> bool:
    """确认是否存在固定 ``paths=["kpi/"]`` 的 completed KPI 清理 fence。"""
    with session_factory() as session:
        stmt = select(TaskDataPurgeJob).where(
            TaskDataPurgeJob.task_id == task_id,
            TaskDataPurgeJob.job_kind == "kpi_v7",
            TaskDataPurgeJob.status == "completed",
            TaskDataPurgeJob.completed_at.is_not(None),
            TaskDataPurgeJob.run_id.is_not(None),
            TaskDataPurgeJob.run_id != "",
            TaskDataPurgeJob.run_epoch.is_not(None),
            TaskDataPurgeJob.run_epoch >= 0,
        )
        rows = session.scalars(stmt).all()
        return any(row.paths == ["kpi/"] for row in rows)


def _missing_result_error(task_id: str) -> KpiConfigError:
    state = task_db.get_kpi_v7_publication_state(task_id)
    if state is not None:
        return KpiConfigError(409, "kpi_result_not_ready", "KPI 结果尚未发布", {"reason": "publish_failed"})
    return KpiConfigError(409, "task_result_requires_rebuild", "任务没有可读取的 v7 KPI 快照")


def _scene_cleaned(task_id: str) -> KpiConfigError:
    return KpiConfigError(410, "scene_cleaned", "任务 KPI 现场已清理", {"task_id": task_id})


def _require_task_can_read(task_id: str, task_root: Path) -> None:
    """锁外只执行最高优先级校验；锁内继续校验 busy 和发布状态。"""
    if not task_db.task_exists(task_id):
        raise KpiConfigError(404, "task_not_found", "任务不存在", {"task_id": task_id})
    if not (task_root / _KPI_DIR_NAME).exists() and _has_exact_completed_fence(task_id):
        raise _scene_cleaned(task_id)


def _validate_current(current: dict[str, Any], task_id: str) -> str:
    _require_keys(current, _CURRENT_KEYS, "current")
    if current.get("schema_version") != _CURRENT_SCHEMA_VERSION:
        raise _mismatch("current schema 非法")
    if current.get("task_id") != task_id:
        raise _mismatch("current task_id 不一致")
    generation_id = _require_text(current.get("generation_id"), "current.generation_id")
    if not _GENERATION_ID.fullmatch(generation_id):
        raise _mismatch("current generation_id 非法")
    previous_generation_id = current.get("previous_generation_id")
    if previous_generation_id is not None and (
        not isinstance(previous_generation_id, str) or not _GENERATION_ID.fullmatch(previous_generation_id)
    ):
        raise _mismatch("current previous_generation_id 非法")
    _validate_utc_millis(current.get("committed_at"), "current.committed_at")
    if current.get("generation_dir") != f"{_GENERATIONS_DIR_NAME}/{generation_id}":
        raise _mismatch("current generation_dir 非法")
    previous_manifest = current.get("previous_manifest")
    if previous_manifest is not None:
        _validate_descriptor(previous_manifest, "current.previous_manifest", expected_path=_MANIFEST_FILE_NAME)
    files = _require_dict(current.get("files"), "current.files")
    _require_keys(files, _CURRENT_FILES_KEYS, "current.files")
    _validate_descriptor(files.get("manifest"), "current.files.manifest", expected_path=_MANIFEST_FILE_NAME)
    _validate_descriptor(
        files.get("config_snapshot"),
        "current.files.config_snapshot",
        expected_path=_CONFIG_SNAPSHOT_FILE_NAME,
    )
    _validate_descriptor(files.get("summary"), "current.files.summary", expected_path=_SUMMARY_FILE_NAME)
    _validate_descriptor(files.get("result"), "current.files.result", expected_path=_RESULT_FILE_NAME)
    return generation_id


def _load_context(task_root: Path | str, task_id: str, ledger: _ReadLedger) -> _QueryContext:
    """获取共享锁并校验 current 与 generation 安全定位。"""
    root = Path(task_root)
    try:
        with task_result_lock(root, exclusive=False):
            kpi_root = root / _KPI_DIR_NAME
            if kpi_root.is_symlink() or not kpi_root.is_dir():
                if _has_exact_completed_fence(task_id):
                    raise _scene_cleaned(task_id)
                raise _missing_result_error(task_id)
            current_path = kpi_root / _CURRENT_FILE_NAME
            if current_path.is_symlink() or not current_path.is_file():
                raise _missing_result_error(task_id)
            current = _parse_json(
                _read_bounded(current_path, "current", ledger, maximum=_MAX_CURRENT_BYTES),
                "current",
            )
            generation_id = _validate_current(current, task_id)
            generations_root = _require_directory(kpi_root / _GENERATIONS_DIR_NAME, "generations")
            generation_root = _require_directory(generations_root / generation_id, "generation")
            state = task_db.get_kpi_v7_publication_state(task_id)
            if state is not None and state.get("current_generation_id") != generation_id:
                raise KpiConfigError(500, "kpi_publish_state_uncertain", "KPI 发布状态无法唯一确认")
            return _QueryContext(root, kpi_root, generation_root, current, generation_id, ledger)
    except KpiResultBusyError as exc:
        raise KpiConfigError(409, "kpi_result_busy", exc.message, {"task_id": task_id}) from exc


def _check_requested_generation(context: _QueryContext, task_id: str, generation_id: str | None) -> None:
    if generation_id is not None and context.generation_id != generation_id:
        raise KpiGenerationStaleError(task_id, context.generation_id, generation_id)


def _validate_summary(summary: dict[str, Any], task_id: str, generation_id: str) -> None:
    _require_keys(summary, _SUMMARY_KEYS, "summary")
    if summary.get("schema_version") != _SUMMARY_SCHEMA_VERSION:
        raise _mismatch("summary schema 非法")
    _require_identity(summary, task_id, generation_id, "summary")
    if summary.get("rule_version") != "7.0.1":
        raise _mismatch("summary rule_version 非法")
    _validate_utc_millis(summary.get("generated_at"), "summary.generated_at")
    _validate_sha256(summary.get("config_snapshot_sha256"), "summary.config_snapshot_sha256")
    counts = _require_dict(summary.get("counts"), "summary.counts")
    _require_keys(counts, _SUMMARY_COUNT_KEYS, "summary.counts")
    for key in _SUMMARY_COUNT_KEYS:
        _require_int(counts.get(key), f"summary.counts.{key}")
    primary = _require_dict(summary.get("primary_behavior_counts"), "summary.primary_behavior_counts")
    _require_keys(primary, _PRIMARY_BEHAVIOR_COUNT_KEYS, "summary.primary_behavior_counts")
    for key in _PRIMARY_BEHAVIOR_COUNT_KEYS:
        _require_int(primary.get(key), f"summary.primary_behavior_counts.{key}")
    units = summary.get("units")
    if not isinstance(units, list):
        raise _mismatch("summary units 非法")
    for index, unit in enumerate(units):
        unit_payload = _require_dict(unit, f"summary.units[{index}]")
        _require_keys(unit_payload, _UNIT_KEYS, f"summary.units[{index}]")
        _require_text(unit_payload.get("measurement_unit_id"), f"summary.units[{index}].measurement_unit_id")
        _require_int(unit_payload.get("metric_results_total"), f"summary.units[{index}].metric_results_total")
        _require_int(unit_payload.get("needs_attention_total"), f"summary.units[{index}].needs_attention_total")


def get_task_summary(
    task_root: Path | str,
    task_id: str,
    *,
    generation_id: str | None = None,
) -> KpiTaskSummaryV7:
    """只读 current.json 和 summary.json 并投影任务摘要。"""
    _require_task_can_read(task_id, Path(task_root))
    ledger = _ReadLedger(max_files=_MAX_SUMMARY_FILES, max_shards=None)
    context = _load_context(task_root, task_id, ledger)
    _check_requested_generation(context, task_id, generation_id)
    files = _require_dict(context.current.get("files"), "current.files")
    _payload, summary = _read_descriptor_file(
        context,
        files.get("summary"),
        field="summary",
        expected_path=_SUMMARY_FILE_NAME,
    )
    _validate_summary(summary, task_id, context.generation_id)
    projected: dict[str, Any] = {
        "task_id": summary.get("task_id"),
        "generation_id": summary.get("generation_id"),
        "published_at": context.current.get("committed_at"),
        "result_state": summary.get("result_state"),
        "state_reason": summary.get("state_reason"),
        "task_context": summary.get("task_context"),
        "counts": summary.get("counts"),
        "primary_behavior_counts": summary.get("primary_behavior_counts"),
        "units": summary.get("units"),
    }
    try:
        return KpiTaskSummaryV7.model_validate(projected)
    except ValueError as exc:
        raise _mismatch("summary DTO 非法") from exc


def _validate_view(view_name: str, view: dict[str, Any]) -> None:
    field = f"result root.views.{view_name}"
    _require_keys(view, _VIEW_KEYS, field)
    total = _require_int(view.get("total"), f"{field}.total")
    descriptors = view.get("index_shards")
    if not isinstance(descriptors, list):
        raise _mismatch(f"{field} index_shards 非法")
    if total == 0:
        if descriptors:
            raise _mismatch(f"{field} 空视图不得包含 index shard")
        return
    expected_start = 0
    for index, descriptor in enumerate(descriptors):
        payload = _require_dict(descriptor, f"{field}.index_shards[{index}]")
        item_field = f"{field}.index_shards[{index}]"
        _require_keys(payload, _VIEW_INDEX_DESCRIPTOR_KEYS, item_field)
        path = _validate_relative(payload.get("path"), f"{item_field}.path")
        if not _INDEX_SHARD_PATH.fullmatch(str(path)):
            raise _mismatch(f"{item_field} 路径非法")
        if payload.get("shard_kind") != "view":
            raise _mismatch(f"{item_field} shard_kind 非法")
        _require_int(payload.get("size_bytes"), f"{item_field}.size_bytes")
        _validate_sha256(payload.get("sha256"), f"{item_field}.sha256")
        entry_count = _require_int(payload.get("entry_count"), f"{item_field}.entry_count")
        ordinal_start = _require_int(payload.get("ordinal_start"), f"{item_field}.ordinal_start")
        ordinal_end = _require_int(payload.get("ordinal_end"), f"{item_field}.ordinal_end")
        if ordinal_start != expected_start:
            raise _mismatch(f"{item_field} ordinal 不连续")
        if ordinal_end < ordinal_start:
            raise _mismatch(f"{item_field} ordinal 区间非法")
        if entry_count != ordinal_end - ordinal_start + 1:
            raise _mismatch(f"{item_field} entry_count 与 ordinal 不一致")
        expected_start = ordinal_end + 1
    if expected_start != total:
        raise _mismatch(f"{field} ordinal 覆盖不完整")


def _validate_lookup(lookup: dict[str, Any]) -> None:
    _require_keys(lookup, _LOOKUP_KEYS, "result root.lookup")
    if lookup.get("algorithm") != _LOOKUP_ALGORITHM:
        raise _mismatch("result root.lookup algorithm 非法")
    if lookup.get("partition_count") != _LOOKUP_PARTITION_COUNT:
        raise _mismatch("result root.lookup partition_count 非法")
    partitions = lookup.get("partitions")
    if not isinstance(partitions, list):
        raise _mismatch("result root.lookup partitions 非法")
    seen: set[int] = set()
    for index, partition_payload in enumerate(partitions):
        field = f"result root.lookup.partitions[{index}]"
        partition = _require_dict(partition_payload, field)
        _require_keys(partition, _LOOKUP_PARTITION_KEYS, field)
        partition_number = _require_int(
            partition.get("partition"),
            f"{field}.partition",
            maximum=_LOOKUP_PARTITION_COUNT - 1,
        )
        if partition_number in seen:
            raise _mismatch(f"{field} partition 重复")
        seen.add(partition_number)
        shard = _require_dict(partition.get("index_shard"), f"{field}.index_shard")
        _require_keys(shard, _LOOKUP_DESCRIPTOR_KEYS, f"{field}.index_shard")
        path = _validate_relative(shard.get("path"), f"{field}.index_shard.path")
        if not _INDEX_SHARD_PATH.fullmatch(str(path)):
            raise _mismatch(f"{field}.index_shard 路径非法")
        if shard.get("shard_kind") != "lookup":
            raise _mismatch(f"{field}.index_shard shard_kind 非法")
        _require_int(shard.get("size_bytes"), f"{field}.index_shard.size_bytes")
        _validate_sha256(shard.get("sha256"), f"{field}.index_shard.sha256")
        _require_int(shard.get("entry_count"), f"{field}.index_shard.entry_count")


def _validate_result_root(root: dict[str, Any], *, task_id: str, generation_id: str) -> None:
    _require_keys(root, _RESULT_ROOT_KEYS, "result root")
    if root.get("schema_version") != _RESULT_SCHEMA_VERSION:
        raise _mismatch("result root schema 非法")
    _require_identity(root, task_id, generation_id, "result root")
    _validate_utc_millis(root.get("generated_at"), "result root.generated_at")
    if root.get("result_state") not in _RESULT_STATES:
        raise _mismatch("result root result_state 非法")
    if root.get("state_reason") not in _STATE_REASONS:
        raise _mismatch("result root state_reason 非法")
    config_snapshot = _require_dict(root.get("config_snapshot"), "result root.config_snapshot")
    _require_keys(config_snapshot, _DESCRIPTOR_KEYS, "result root.config_snapshot")
    _validate_relative(
        config_snapshot.get("path"),
        "result root.config_snapshot.path",
        expected=_CONFIG_SNAPSHOT_FILE_NAME,
    )
    _require_int(config_snapshot.get("size_bytes"), "result root.config_snapshot.size_bytes")
    _validate_sha256(config_snapshot.get("sha256"), "result root.config_snapshot.sha256")

    units = root.get("measurement_units")
    if not isinstance(units, list):
        raise _mismatch("result root measurement_units 非法")
    for index, unit in enumerate(units):
        unit_payload = _require_dict(unit, f"result root.measurement_units[{index}]")
        field = f"result root.measurement_units[{index}]"
        _require_keys(unit_payload, _UNIT_KEYS, field)
        _require_text(unit_payload.get("measurement_unit_id"), f"{field}.measurement_unit_id")
        _require_int(unit_payload.get("metric_results_total"), f"{field}.metric_results_total")
        _require_int(unit_payload.get("needs_attention_total"), f"{field}.needs_attention_total")

    counts = _require_dict(root.get("counts"), "result root.counts")
    _require_keys(counts, _RESULT_COUNT_KEYS, "result root.counts")
    for key in _RESULT_COUNT_KEYS:
        _require_int(counts.get(key), f"result root.counts.{key}")

    primary = _require_dict(root.get("primary_behavior_counts"), "result root.primary_behavior_counts")
    _require_keys(primary, _PRIMARY_BEHAVIOR_COUNT_KEYS, "result root.primary_behavior_counts")
    for key in _PRIMARY_BEHAVIOR_COUNT_KEYS:
        _require_int(primary.get(key), f"result root.primary_behavior_counts.{key}")

    views = _require_dict(root.get("views"), "result root.views")
    _require_keys(views, _VIEWS_KEYS, "result root.views")
    for view_name in _VIEW_NAMES:
        _validate_view(view_name, _require_dict(views.get(view_name), f"result root.views.{view_name}"))

    _validate_lookup(_require_dict(root.get("lookup"), "result root.lookup"))

    result_shards = root.get("result_shards")
    if not isinstance(result_shards, list):
        raise _mismatch("result root result_shards 非法")
    seen_paths: set[str] = set()
    for index, descriptor in enumerate(result_shards):
        field = f"result root.result_shards[{index}]"
        payload = _require_dict(descriptor, field)
        _require_keys(payload, _ROW_SHARD_DESCRIPTOR_KEYS, field)
        path = _validate_relative(payload.get("path"), f"{field}.path")
        if not _ROW_SHARD_PATH.fullmatch(str(path)):
            raise _mismatch(f"{field} 路径非法")
        if str(path) in seen_paths:
            raise _mismatch(f"{field} 路径重复")
        seen_paths.add(str(path))
        _require_int(payload.get("size_bytes"), f"{field}.size_bytes")
        _validate_sha256(payload.get("sha256"), f"{field}.sha256")
        _require_int(payload.get("row_start"), f"{field}.row_start")
        _require_int(payload.get("row_count"), f"{field}.row_count")

    totals = _require_dict(root.get("shard_totals"), "result root.shard_totals")
    _require_keys(totals, _SHARD_TOTALS_KEYS, "result root.shard_totals")
    for key in _SHARD_TOTALS_KEYS:
        _require_int(totals.get(key), f"result root.shard_totals.{key}")


def _build_view_dto(view: dict[str, Any]) -> KpiResultViewV7:
    return KpiResultViewV7(
        total=view["total"],
        index_shards=[KpiResultIndexShardV7.model_validate(item) for item in view["index_shards"]],
    )


def _build_page_dto(
    root: dict[str, Any],
    *,
    items: list[KpiMetricResultV7],
    page: int,
    page_size: int,
    total: int,
    view: str,
    view_total: int,
) -> KpiMetricResultPageV7:
    try:
        measurement_units = [
            KpiResultMeasurementUnitV7.model_validate(
                {
                    key: value
                    for key, value in unit.items()
                    if key not in {"metric_results_total", "needs_attention_total"}
                }
            )
            for unit in root["measurement_units"]
        ]
        views = KpiResultViewsV7(
            needs_attention=_build_view_dto(root["views"]["needs_attention"]),
            team_focus=_build_view_dto(root["views"]["team_focus"]),
            all=_build_view_dto(root["views"]["all"]),
        )
        lookup = KpiResultLookupV7(
            algorithm=root["lookup"]["algorithm"],
            partition_count=root["lookup"]["partition_count"],
            partitions=[
                KpiResultLookupPartitionV7(
                    partition=item["partition"],
                    index_shard=KpiResultLookupShardRefV7.model_validate(item["index_shard"]),
                )
                for item in root["lookup"]["partitions"]
            ],
        )
        return KpiMetricResultPageV7(
            schema_version=root["schema_version"],
            task_id=root["task_id"],
            generation_id=root["generation_id"],
            generated_at=root["generated_at"],
            result_state=root["result_state"],
            state_reason=root["state_reason"],
            config_snapshot=KpiResultConfigSnapshotRefV7.model_validate(root["config_snapshot"]),
            measurement_units=measurement_units,
            counts=KpiResultCountsV7.model_validate(root["counts"]),
            primary_behavior_counts=KpiPrimaryBehaviorCountsV7.model_validate(root["primary_behavior_counts"]),
            views=views,
            lookup=lookup,
            result_shards=[KpiResultRowShardRefV7.model_validate(item) for item in root["result_shards"]],
            shard_totals=KpiResultShardTotalsV7.model_validate(root["shard_totals"]),
            items=items,
            page=page,
            page_size=page_size,
            total=total,
            view=view,
            view_total=view_total,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _mismatch("result page DTO 非法") from exc


def _shard_path(descriptor: dict[str, Any], field: str, pattern: re.Pattern[str]) -> str:
    path = _validate_relative(descriptor.get("path"), f"{field}.path")
    if not pattern.fullmatch(str(path)):
        raise _mismatch(f"{field} 路径非法")
    return str(path)


def _read_index_shard(context: _QueryContext, descriptor: dict[str, Any], *, view: str) -> dict[str, Any]:
    field = "view index shard"
    _require_keys(descriptor, _VIEW_INDEX_DESCRIPTOR_KEYS, field)
    path = _shard_path(descriptor, field, _INDEX_SHARD_PATH)
    resolved = _resolve_under(context.generation_root, PurePosixPath(path), field)
    payload = _read_bounded(resolved, field, context.ledger, shard=True)
    if len(payload) != _require_int(descriptor.get("size_bytes"), f"{field}.size_bytes"):
        raise _mismatch(f"{field} 大小不一致")
    if hashlib.sha256(payload).hexdigest() != _validate_sha256(descriptor.get("sha256"), f"{field}.sha256"):
        raise _mismatch(f"{field} 摘要不一致")
    shard = _parse_json(payload, field)
    _require_keys(shard, _VIEW_INDEX_FILE_KEYS, field)
    if (
        shard.get("schema_version") != _RESULT_INDEX_SCHEMA_VERSION
        or shard.get("shard_kind") != "view"
        or shard.get("task_id") != context.current["task_id"]
        or shard.get("generation_id") != context.generation_id
        or shard.get("view") != view
    ):
        raise _mismatch(f"{field} 身份不一致")
    if shard.get("shard_id") != Path(path).stem.removeprefix("shard-"):
        raise _mismatch(f"{field} shard_id 不一致")
    ordinal_start = _require_int(shard.get("ordinal_start"), f"{field}.ordinal_start")
    ordinal_end = _require_int(shard.get("ordinal_end"), f"{field}.ordinal_end")
    if ordinal_start != descriptor.get("ordinal_start") or ordinal_end != descriptor.get("ordinal_end"):
        raise _mismatch(f"{field} ordinal 与描述不一致")
    entries = shard.get("entries")
    if not isinstance(entries, list):
        raise _mismatch(f"{field} entries 非法")
    entry_count = _require_int(descriptor.get("entry_count"), f"{field}.entry_count")
    if len(entries) != entry_count or entry_count != ordinal_end - ordinal_start + 1:
        raise _mismatch(f"{field} entries 数量非法")
    previous_ordinal = ordinal_start - 1
    for index, entry in enumerate(entries):
        entry_payload = _require_dict(entry, f"{field}.entries[{index}]")
        entry_field = f"{field}.entries[{index}]"
        _require_keys(entry_payload, _VIEW_ENTRY_KEYS, entry_field)
        ordinal = _require_int(entry_payload.get("ordinal"), f"{entry_field}.ordinal")
        if ordinal <= previous_ordinal or ordinal > ordinal_end:
            raise _mismatch(f"{entry_field} ordinal 非法")
        previous_ordinal = ordinal
        result_id = _require_text(entry_payload.get("result_id"), f"{entry_field}.result_id")
        if not _RESULT_ID.fullmatch(result_id):
            raise _mismatch(f"{entry_field} result_id 非法")
        row_shard = _validate_relative(entry_payload.get("result_row_shard"), f"{entry_field}.result_row_shard")
        if not _ROW_SHARD_PATH.fullmatch(str(row_shard)):
            raise _mismatch(f"{entry_field} result_row_shard 非法")
        _require_int(entry_payload.get("result_row_offset"), f"{entry_field}.result_row_offset")
    return shard


def _read_row_shard(context: _QueryContext, descriptor: dict[str, Any]) -> dict[str, Any]:
    field = "result row shard"
    _require_keys(descriptor, _ROW_SHARD_DESCRIPTOR_KEYS, field)
    path = _shard_path(descriptor, field, _ROW_SHARD_PATH)
    resolved = _resolve_under(context.generation_root, PurePosixPath(path), field)
    payload = _read_bounded(resolved, field, context.ledger, shard=True)
    if len(payload) != _require_int(descriptor.get("size_bytes"), f"{field}.size_bytes"):
        raise _mismatch(f"{field} 大小不一致")
    if hashlib.sha256(payload).hexdigest() != _validate_sha256(descriptor.get("sha256"), f"{field}.sha256"):
        raise _mismatch(f"{field} 摘要不一致")
    shard = _parse_json(payload, field)
    _require_keys(shard, _ROW_SHARD_FILE_KEYS, field)
    if (
        shard.get("schema_version") != _RESULT_SHARD_SCHEMA_VERSION
        or shard.get("shard_kind") != "result_rows"
        or shard.get("task_id") != context.current["task_id"]
        or shard.get("generation_id") != context.generation_id
    ):
        raise _mismatch(f"{field} 身份不一致")
    if shard.get("shard_id") != Path(path).stem.removeprefix("shard-"):
        raise _mismatch(f"{field} shard_id 不一致")
    if shard.get("row_start") != descriptor.get("row_start") or shard.get("row_count") != descriptor.get("row_count"):
        raise _mismatch(f"{field} 行区间与描述不一致")
    rows = shard.get("rows")
    if not isinstance(rows, list) or len(rows) != shard.get("row_count"):
        raise _mismatch(f"{field} rows 数量非法")
    return shard


def _find_row_shard_descriptor(root: dict[str, Any], row_shard_path: str) -> dict[str, Any]:
    matches = [
        item for item in root.get("result_shards", []) if isinstance(item, dict) and item.get("path") == row_shard_path
    ]
    if len(matches) != 1:
        raise _mismatch("result row shard 未在 result_shards 中唯一定位")
    return matches[0]


def _validate_row(row: dict[str, Any], *, result_id: str) -> None:
    _require_keys(row, _ROW_KEYS, "result row")
    if row.get("result_id") != result_id:
        raise _mismatch("result row result_id 与 index 不一致")
    metric = _require_dict(row.get("metric"), "result row.metric")
    _require_keys(metric, _METRIC_KEYS, "result row.metric")
    evidence_ref = _require_dict(row.get("evidence"), "result row.evidence")
    _require_keys(evidence_ref, _EVIDENCE_REF_KEYS, "result row.evidence")


def _read_row_for_entry(
    context: _QueryContext,
    root: dict[str, Any],
    entry: dict[str, Any],
    *,
    cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    row_shard_path = str(_validate_relative(entry.get("result_row_shard"), "entry.result_row_shard"))
    descriptor = _find_row_shard_descriptor(root, row_shard_path)
    if cache is not None and row_shard_path in cache:
        shard = cache[row_shard_path]
    else:
        shard = _read_row_shard(context, descriptor)
        if cache is not None:
            cache[row_shard_path] = shard
    rows = shard.get("rows")
    if not isinstance(rows, list):
        raise _mismatch("result row shard rows 非法")
    offset = _require_int(entry.get("result_row_offset"), "entry.result_row_offset")
    if offset >= len(rows):
        raise _mismatch("result row offset 越界")
    row = _require_dict(rows[offset], "result row")
    _validate_row(row, result_id=str(entry.get("result_id")))
    return row


def _project_result_row(row: dict[str, Any]) -> dict[str, Any]:
    """按契约仅做三个固定别名投影。"""
    projected: dict[str, Any] = dict(row)
    projected["metric_result_id"] = projected.pop("result_id")
    today = dict(_require_dict(projected.get("today"), "result row.today"))
    today["daily_unit_code"] = today.pop("unit")
    projected["today"] = today
    baseline = dict(_require_dict(projected.get("baseline"), "result row.baseline"))
    baseline["value"] = baseline.pop("value_percent")
    projected["baseline"] = baseline
    return projected


def _metric_page(context: _QueryContext, *, view: str, page: int, page_size: int) -> KpiMetricResultPageV7:
    files = _require_dict(context.current.get("files"), "current.files")
    _payload, root = _read_descriptor_file(
        context,
        files.get("result"),
        field="result",
        expected_path=_RESULT_FILE_NAME,
    )
    _validate_result_root(root, task_id=str(context.current["task_id"]), generation_id=context.generation_id)
    if view not in _VIEW_NAMES:
        raise KpiConfigError(422, "kpi_query_invalid", "view 非法", {"view": view})
    view_payload = root["views"][view]
    view_total = _require_int(view_payload.get("total"), f"result root.views.{view}.total")
    offset = (page - 1) * page_size
    if offset >= view_total:
        return _build_page_dto(
            root,
            items=[],
            page=page,
            page_size=page_size,
            total=view_total,
            view=view,
            view_total=view_total,
        )

    page_end = offset + page_size - 1
    merged_entries: list[dict[str, Any]] = []
    for descriptor in view_payload["index_shards"]:
        if descriptor["ordinal_end"] < offset:
            continue
        if descriptor["ordinal_start"] > page_end:
            break
        shard = _read_index_shard(context, descriptor, view=view)
        merged_entries.extend(item for item in shard["entries"] if isinstance(item, dict))

    selected = [item for item in merged_entries if offset <= item["ordinal"] <= page_end]
    selected.sort(key=lambda item: (item["ordinal"], item["result_id"]))
    expected_count = min(page_size, view_total - offset)
    if len(selected) != expected_count:
        raise _mismatch("result view index 分页不完整")
    for index, entry in enumerate(selected):
        if entry["ordinal"] != offset + index:
            raise _mismatch("result view index ordinal 不连续")

    row_cache: dict[str, dict[str, Any]] = {}
    items: list[KpiMetricResultV7] = []
    for entry in selected:
        row = _read_row_for_entry(context, root, entry, cache=row_cache)
        try:
            items.append(KpiMetricResultV7.model_validate(_project_result_row(row)))
        except ValueError as exc:
            raise _mismatch("result row DTO 非法") from exc

    return _build_page_dto(
        root,
        items=items,
        page=page,
        page_size=page_size,
        total=view_total,
        view=view,
        view_total=view_total,
    )


def list_metric_results(
    task_root: Path | str,
    task_id: str,
    *,
    generation_id: str | None = None,
    view: str = "all",
    page: int = 1,
    page_size: int = 50,
    **filters: Any,
) -> KpiMetricResultPageV7:
    """分页读取结果页；当前页所需 shard 超过预算时稳定失败。"""
    _require_task_can_read(task_id, Path(task_root))
    ledger = _ReadLedger(max_files=_MAX_METRIC_FILES, max_shards=_MAX_METRIC_SHARDS)
    context = _load_context(task_root, task_id, ledger)
    _check_requested_generation(context, task_id, generation_id)
    if filters:
        # 过滤条件必须显式实现；本任务结果文件未携带可过滤的预建过滤索引时不得静默忽略。
        raise KpiConfigError(
            422,
            "kpi_query_filter_not_supported",
            "KPI 结果过滤条件尚未由快照索引支持",
            {"filters": sorted(filters)},
        )
    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        raise KpiConfigError(422, "kpi_query_invalid", "page 非法", {"page": page})
    if not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= 200:
        raise KpiConfigError(422, "kpi_query_invalid", "page_size 非法", {"page_size": page_size})
    return _metric_page(context, view=view, page=page, page_size=page_size)


def _read_lookup_shard(context: _QueryContext, descriptor: dict[str, Any], *, partition: int) -> dict[str, Any]:
    field = "lookup index shard"
    _require_keys(descriptor, _LOOKUP_DESCRIPTOR_KEYS, field)
    path = _shard_path(descriptor, field, _INDEX_SHARD_PATH)
    resolved = _resolve_under(context.generation_root, PurePosixPath(path), field)
    payload = _read_bounded(resolved, field, context.ledger, shard=True)
    if len(payload) != _require_int(descriptor.get("size_bytes"), f"{field}.size_bytes"):
        raise _mismatch(f"{field} 大小不一致")
    if hashlib.sha256(payload).hexdigest() != _validate_sha256(descriptor.get("sha256"), f"{field}.sha256"):
        raise _mismatch(f"{field} 摘要不一致")
    shard = _parse_json(payload, field)
    _require_keys(shard, _LOOKUP_FILE_KEYS, field)
    if (
        shard.get("schema_version") != _RESULT_INDEX_SCHEMA_VERSION
        or shard.get("shard_kind") != "lookup"
        or shard.get("task_id") != context.current["task_id"]
        or shard.get("generation_id") != context.generation_id
        or shard.get("partition") != partition
    ):
        raise _mismatch(f"{field} 身份不一致")
    if shard.get("shard_id") != Path(path).stem.removeprefix("shard-"):
        raise _mismatch(f"{field} shard_id 不一致")
    entries = shard.get("entries")
    if not isinstance(entries, list):
        raise _mismatch(f"{field} entries 非法")
    entry_count = _require_int(descriptor.get("entry_count"), f"{field}.entry_count")
    if len(entries) != entry_count:
        raise _mismatch(f"{field} entries 数量非法")
    for index, entry in enumerate(entries):
        entry_payload = _require_dict(entry, f"{field}.entries[{index}]")
        entry_field = f"{field}.entries[{index}]"
        _require_keys(entry_payload, _LOOKUP_ENTRY_KEYS, entry_field)
        result_id = _require_text(entry_payload.get("result_id"), f"{entry_field}.result_id")
        if not _RESULT_ID.fullmatch(result_id):
            raise _mismatch(f"{entry_field} result_id 非法")
        row_shard = _validate_relative(entry_payload.get("result_row_shard"), f"{entry_field}.result_row_shard")
        if not _ROW_SHARD_PATH.fullmatch(str(row_shard)):
            raise _mismatch(f"{entry_field} result_row_shard 非法")
        _require_int(entry_payload.get("result_row_offset"), f"{entry_field}.result_row_offset")
    return shard


def _validate_manifest(manifest: dict[str, Any], *, task_id: str, generation_id: str) -> None:
    _require_keys(manifest, _MANIFEST_KEYS, "manifest")
    if manifest.get("schema_version") != _MANIFEST_SCHEMA_VERSION:
        raise _mismatch("manifest schema 非法")
    _require_identity(manifest, task_id, generation_id, "manifest")
    if manifest.get("state") != "complete":
        raise _mismatch("manifest state 非法")
    if manifest.get("timezone") != "Asia/Shanghai":
        raise _mismatch("manifest timezone 非法")
    _validate_utc_millis(manifest.get("generated_at"), "manifest.generated_at")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise _mismatch("manifest files 非法")
    for index, descriptor in enumerate(files):
        field = f"manifest.files[{index}]"
        payload = _require_dict(descriptor, field)
        _require_keys(payload, _MANIFEST_DESCRIPTOR_KEYS, field)
        _validate_relative(payload.get("path"), f"{field}.path")
        if not isinstance(payload.get("kind"), str) or not payload["kind"]:
            raise _mismatch(f"{field} kind 非法")
        if not isinstance(payload.get("media_type"), str) or not payload["media_type"]:
            raise _mismatch(f"{field} media_type 非法")
        _require_int(payload.get("size_bytes"), f"{field}.size_bytes")
        _validate_sha256(payload.get("sha256"), f"{field}.sha256")


def _resolve_evidence_path(context: _QueryContext, relative: PurePosixPath) -> Path:
    """evidence 路径中的符号链接统一视为 file_missing。"""
    current = context.generation_root
    parts = relative.parts
    for index, part in enumerate(parts):
        current = current / part
        if current.is_symlink():
            raise _EvidenceFileFailure("file_missing")
        if index < len(parts) - 1 and not current.is_dir():
            raise _EvidenceFileFailure("file_missing")
    return current


def _read_evidence_payload(context: _QueryContext, relative: PurePosixPath, descriptor: dict[str, Any]) -> bytes:
    context.ledger.count_file("evidence")
    resolved = _resolve_evidence_path(context, relative)
    if not resolved.exists():
        raise _EvidenceFileFailure("file_missing")
    if not resolved.is_file():
        raise _EvidenceFileFailure("file_corrupt")
    try:
        with resolved.open("rb") as handle:
            payload = handle.read(_MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise _EvidenceFileFailure("read_failed") from exc
    if len(payload) > _MAX_FILE_BYTES:
        raise _EvidenceFileFailure("file_corrupt")
    if len(payload) != descriptor.get("size_bytes"):
        raise _EvidenceFileFailure("file_corrupt")
    if hashlib.sha256(payload).hexdigest() != descriptor.get("sha256"):
        raise _EvidenceFileFailure("file_corrupt")
    return payload


def _parse_evidence_json(payload: bytes) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _EvidenceFileFailure("file_corrupt") from exc
    if not isinstance(value, dict):
        raise _EvidenceFileFailure("file_corrupt")
    return value


def get_metric_evidence(
    task_root: Path | str,
    task_id: str,
    metric_result_id: str,
    *,
    generation_id: str | None = None,
) -> KpiMetricEvidenceV7:
    """只读一个 lookup shard、一个 row shard、manifest 和一个 evidence。"""
    _require_task_can_read(task_id, Path(task_root))
    ledger = _ReadLedger(max_files=_MAX_EVIDENCE_FILES, max_shards=_MAX_EVIDENCE_SHARDS)
    context = _load_context(task_root, task_id, ledger)
    _check_requested_generation(context, task_id, generation_id)
    if not isinstance(metric_result_id, str) or not _RESULT_ID.fullmatch(metric_result_id):
        raise KpiMetricResultNotFoundError(task_id, metric_result_id)
    files = _require_dict(context.current.get("files"), "current.files")
    _payload, root = _read_descriptor_file(
        context,
        files.get("result"),
        field="result",
        expected_path=_RESULT_FILE_NAME,
    )
    _validate_result_root(root, task_id=task_id, generation_id=context.generation_id)

    target_partition = int(metric_result_id[3:11], 16) % _LOOKUP_PARTITION_COUNT
    partitions = [
        item
        for item in root["lookup"]["partitions"]
        if isinstance(item, dict) and item.get("partition") == target_partition
    ]
    if len(partitions) != 1:
        raise KpiMetricResultNotFoundError(task_id, metric_result_id)
    lookup_descriptor = _require_dict(partitions[0].get("index_shard"), "lookup partition index_shard")
    lookup_shard = _read_lookup_shard(context, lookup_descriptor, partition=target_partition)
    located = [
        item for item in lookup_shard["entries"] if isinstance(item, dict) and item.get("result_id") == metric_result_id
    ]
    if len(located) != 1:
        raise KpiMetricResultNotFoundError(task_id, metric_result_id)
    entry = located[0]
    row = _read_row_for_entry(context, root, entry)
    object_payload = _require_dict(row.get("object"), "result row.object")
    object_key = _require_text(object_payload.get("object_key"), "result row.object.object_key")

    evidence_ref = _require_dict(row.get("evidence"), "result row.evidence")
    evidence_id = _require_text(evidence_ref.get("evidence_id"), "result row.evidence.evidence_id")
    if not _EVIDENCE_ID.fullmatch(evidence_id):
        raise _mismatch("result row evidence_id 非法")
    if evidence_ref.get("available") is not True:
        raise KpiEvidenceUnavailableError(
            reason=str(evidence_ref.get("unavailable_reason") or "file_missing"),
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        )

    _payload, manifest = _read_descriptor_file(
        context,
        files.get("manifest"),
        field="manifest",
        expected_path=_MANIFEST_FILE_NAME,
    )
    _validate_manifest(manifest, task_id=task_id, generation_id=context.generation_id)
    evidence_relative = f"{_EVIDENCE_DIR_NAME}/{evidence_id}.json"
    evidence_descriptors = [item for item in manifest["files"] if item.get("path") == evidence_relative]
    if not evidence_descriptors:
        raise KpiEvidenceUnavailableError(
            reason="file_missing",
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        )
    if len(evidence_descriptors) != 1:
        raise KpiEvidenceUnavailableError(
            reason="schema_invalid",
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        )
    evidence_descriptor = evidence_descriptors[0]
    if evidence_descriptor.get("kind") != "evidence":
        raise KpiEvidenceUnavailableError(
            reason="schema_invalid",
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        )

    try:
        payload = _read_evidence_payload(context, PurePosixPath(evidence_relative), evidence_descriptor)
        evidence_payload = _parse_evidence_json(payload)
        if evidence_payload.get("schema_version") != _EVIDENCE_SCHEMA_VERSION:
            raise _EvidenceFileFailure("schema_invalid")
        evidence = KpiMetricEvidenceV7.model_validate(evidence_payload)
    except _EvidenceFileFailure as exc:
        raise KpiEvidenceUnavailableError(
            reason=exc.reason,
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        ) from exc
    except ValueError as exc:
        raise KpiEvidenceUnavailableError(
            reason="schema_invalid",
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        ) from exc

    metric = _require_dict(row.get("metric"), "result row.metric")
    if (
        evidence.task_id != task_id
        or evidence.generation_id != context.generation_id
        or evidence.evidence_id != evidence_id
        or evidence.result_id != metric_result_id
        or str(evidence.metric.unit_code) != metric.get("unit_code")
    ):
        raise KpiEvidenceUnavailableError(
            reason="schema_invalid",
            task_id=task_id,
            generation_id=context.generation_id,
            evidence_id=evidence_id,
            result_id=metric_result_id,
            object_key=object_key,
        )
    return evidence


__all__ = [
    "KpiEvidenceUnavailableError",
    "KpiGenerationStaleError",
    "KpiMetricResultNotFoundError",
    "get_metric_evidence",
    "get_task_summary",
    "list_metric_results",
]
