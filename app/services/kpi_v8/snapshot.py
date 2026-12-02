"""KPI v8 任务快照发布。

快照只冻结任务发现结果和长期忽略标记，供结果页、判定与对比读取；
后续导入资源不会改写已发布快照。发布使用同目录 staging 写入、fsync
和原子 rename，失败时不改写既有完整快照并清理临时文件。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services.kpi_v8.discovery import DiscoveryPendingKind, DiscoveryResult
from app.services.kpi_v8.evaluator import EvaluationConfig
from app.services.kpi_v8.resources import normalize_text_key

SNAPSHOT_SCHEMA_VERSION = "patrolx.kpi_v8.snapshot/1"
SNAPSHOT_DIR_NAME = "kpi_v8"
SNAPSHOT_FILE_NAME = "snapshot.json"


@dataclass(frozen=True)
class SnapshotPublishResult:
    """快照发布结果。"""

    path: Path
    sha256: str
    already_published: bool


def _published_at(now: datetime | None) -> str:
    value = (now or datetime.now(UTC)).astimezone(UTC)
    return value.isoformat()


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _snapshot_bytes(payload: dict[str, Any]) -> bytes:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def _ignored_columns(
    ignored_columns: Mapping[str, Iterable[str]] | None,
) -> dict[str, set[str]]:
    return {
        unit_id: {normalize_text_key(column) for column in columns}
        for unit_id, columns in (ignored_columns or {}).items()
    }


def _build_payload(
    discovery: DiscoveryResult,
    ignored_columns: Mapping[str, Iterable[str]] | None,
    *,
    evaluation_config: EvaluationConfig,
    published_at: str,
) -> dict[str, Any]:
    ignored = _ignored_columns(ignored_columns)
    units: list[dict[str, Any]] = []
    for unit in discovery.units.values():
        unit_payload = dataclasses.asdict(unit)
        for column in unit_payload["columns"]:
            column["ignored"] = column["source_column_key"] in ignored.get(unit.unit_id, set())
        units.append(unit_payload)

    columns_total = sum(len(item["columns"]) for item in units)
    objects_total = sum(len(item["objects"]) for item in units)
    payload: dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "task_id": discovery.task_id,
        "config_version": discovery.config_version,
        "evaluation_config": {
            "volume_merge_strategy": evaluation_config.volume_merge_strategy.value,
        },
        "published_at": published_at,
        "files": [dataclasses.asdict(item) for item in discovery.files],
        "units": units,
        "ignored_files": list(discovery.ignored_files),
        "pending": [dataclasses.asdict(item) for item in discovery.pending],
        "stats": {
            "units_total": len(units),
            "columns_total": columns_total,
            "ignored_columns_total": sum(item["ignored"] for unit in units for item in unit["columns"]),
            "objects_total": objects_total,
            "discovered_metric_columns": sum(
                item["match_state"] == "discovered" for unit in units for item in unit["columns"]
            ),
            "metric_conflicts": sum(item.kind == DiscoveryPendingKind.METRIC_CONFLICT for item in discovery.pending),
        },
    }
    snapshot_identity = dict(payload)
    snapshot_identity.pop("published_at", None)
    payload["snapshot_sha256"] = hashlib.sha256(_canonical_json_bytes(snapshot_identity)).hexdigest()
    return payload


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _staging_paths(target: Path) -> list[Path]:
    return sorted(target.parent.glob(f".{target.name}.*.tmp"))


def _same_snapshot(target: Path, payload: dict[str, Any]) -> bool:
    """比较排除发布时间的快照内容，保证相同事实重跑不改写文件。"""
    if not target.is_file():
        return False
    try:
        existing = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    if not isinstance(existing, dict):
        return False
    existing.pop("published_at", None)
    existing.pop("snapshot_sha256", None)
    candidate = dict(payload)
    candidate.pop("published_at", None)
    candidate.pop("snapshot_sha256", None)
    return _canonical_json_bytes(existing) == _canonical_json_bytes(candidate)


def publish_snapshot(
    task_root: Path | str,
    discovery: DiscoveryResult,
    *,
    ignored_columns: Mapping[str, Iterable[str]] | None = None,
    evaluation_config: EvaluationConfig | None = None,
    now: datetime | None = None,
) -> SnapshotPublishResult:
    """发布任务快照；重复发布相同事实时保持文件字节和 mtime 不变。"""
    target_dir = Path(task_root) / SNAPSHOT_DIR_NAME
    target = target_dir / SNAPSHOT_FILE_NAME
    payload = _build_payload(
        discovery,
        ignored_columns,
        evaluation_config=evaluation_config or EvaluationConfig(),
        published_at=_published_at(now),
    )
    content = _snapshot_bytes(payload)
    sha256 = payload["snapshot_sha256"]

    if _same_snapshot(target, payload):
        _cleanup_staging(target)
        return SnapshotPublishResult(path=target, sha256=sha256, already_published=True)

    target_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_staging(target)
    staging = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with staging.open("wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staging, target)
        _fsync_directory(target_dir)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return SnapshotPublishResult(path=target, sha256=sha256, already_published=False)


def _cleanup_staging(target: Path) -> None:
    for staging in _staging_paths(target):
        staging.unlink(missing_ok=True)
