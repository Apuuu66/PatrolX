"""KPI v7 单证据存储读取边界。

读取严格按 result 文件契约执行：active current → result root → 恰好一个
lookup index shard → 恰好一个 result row shard → manifest → 恰好一个目标
evidence。禁止目录枚举、读取 view index、config snapshot、其他 evidence、
CSV 或原始点。
"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.models.kpi_v7 import KpiMetricEvidenceV7
from app.services.kpi_v7.errors import KpiConfigError
from app.services.kpi_v7.result_lock import shared_task_lock
from app.services.kpi_v7.snapshot import (
    CURRENT_SCHEMA_VERSION,
    MANIFEST_SCHEMA_VERSION,
    RESULT_INDEX_SCHEMA_VERSION,
    RESULT_SCHEMA_VERSION,
    RESULT_SHARD_SCHEMA_VERSION,
    sha256_bytes,
)

_MAX_FILE_BYTES = 4 * 1024 * 1024
_SHARD_ID_PATTERN = re.compile(r"^result-index/shard-([0-9a-f]{4})\.json$")
_ROW_SHARD_PATTERN = re.compile(r"^result-shards/shard-([0-9a-f]{4})\.json$")
_LOOKUP_ENTRY_KEYS = frozenset({"result_id", "result_row_shard", "result_row_offset"})


class KpiMetricResultNotFoundError(KpiConfigError):
    """请求的 metric result 不在 active generation 中。"""

    def __init__(self, task_id: str, generation_id: str, metric_result_id: str) -> None:
        super().__init__(
            404,
            "kpi_metric_result_not_found",
            "KPI 指标结果不存在",
            detail={"task_id": task_id, "generation_id": generation_id, "metric_result_id": metric_result_id},
        )


class KpiGenerationStaleError(KpiConfigError):
    """请求 generation 与 active current 不一致。"""

    def __init__(self, task_id: str, active_generation_id: str, expected_generation_id: str) -> None:
        super().__init__(
            409,
            "kpi_result_generation_stale",
            "KPI 结果 generation 已过期",
            detail={
                "task_id": task_id,
                "active_generation_id": active_generation_id,
                "requested_generation_id": expected_generation_id,
            },
        )


class KpiEvidenceUnavailableError(KpiConfigError):
    """单个 evidence 不可用；不影响 summary 或 result 首屏。"""

    def __init__(
        self,
        *,
        reason: str,
        task_id: str,
        generation_id: str,
        evidence_id: str,
        result_id: str,
        object_key: str,
        message: str,
    ) -> None:
        super().__init__(
            424,
            "kpi_evidence_unavailable",
            message,
            detail={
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


def _mismatch(message: str) -> KpiConfigError:
    return KpiConfigError(500, "kpi_result_manifest_mismatch", message)


def _read_bounded(path: Path, field: str) -> bytes:
    """读取至多 4 MiB 的普通文件；拒绝符号链接并保持读取边界。"""

    if path.is_symlink():
        raise _mismatch(f"{field} 不得是符号链接")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise _mismatch(f"{field} 必须是普通文件")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                payload = handle.read(_MAX_FILE_BYTES + 1)
        finally:
            os.close(fd)
    except OSError as exc:
        raise _mismatch(f"{field} 读取失败") from exc
    if len(payload) > _MAX_FILE_BYTES:
        raise _mismatch(f"{field} 超过读取预算")
    return payload


def _parse_json(payload: bytes, field: str) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _mismatch(f"{field} JSON 解析失败") from exc
    if not isinstance(value, dict):
        raise _mismatch(f"{field} 必须是 JSON 对象")
    return value


def _read_descriptor_file(
    path: Path, descriptor: object, *, expected_path: str, field: str
) -> tuple[bytes, dict[str, Any]]:
    if not isinstance(descriptor, dict):
        raise _mismatch(f"{field} 文件描述必须是对象")
    if descriptor.get("path") != expected_path:
        raise _mismatch(f"{field} 文件描述路径不一致")
    payload = _read_bounded(path / expected_path, field)
    if descriptor.get("size_bytes") != len(payload) or descriptor.get("sha256") != sha256_bytes(payload):
        raise _mismatch(f"{field} 文件大小或哈希不一致")
    return payload, _parse_json(payload, field)


def _require_identity(value: dict[str, Any], task_id: str, generation_id: str, field: str) -> None:
    if value.get("task_id") != task_id or value.get("generation_id") != generation_id:
        raise _mismatch(f"{field} 任务或 generation 不一致")


def _read_lookup_entry(
    generation_root: Path,
    root: dict[str, Any],
    task_id: str,
    generation_id: str,
    metric_result_id: str,
) -> dict[str, Any]:
    lookup = root.get("lookup")
    if not isinstance(lookup, dict) or lookup.get("partition_count") != 8:
        raise _mismatch("lookup 分区数非法")
    partitions = lookup.get("partitions")
    if not isinstance(partitions, list):
        raise _mismatch("lookup partitions 必须是数组")
    try:
        partition = int(metric_result_id[3:11], 16) % 8
    except (ValueError, IndexError) as exc:
        raise _mismatch("metric_result_id 非法") from exc

    descriptors = [item for item in partitions if isinstance(item, dict) and item.get("partition") == partition]
    if len(descriptors) != 1:
        raise KpiMetricResultNotFoundError(task_id, generation_id, metric_result_id)
    descriptor = descriptors[0].get("index_shard")
    if not isinstance(descriptor, dict):
        raise _mismatch("lookup index shard 描述非法")
    path = descriptor.get("path")
    if not isinstance(path, str):
        raise _mismatch("lookup index shard 路径非法")
    match = _SHARD_ID_PATTERN.fullmatch(path)
    if match is None:
        raise _mismatch("lookup index shard 路径非法")
    payload, shard = _read_descriptor_file(
        generation_root,
        descriptor,
        expected_path=path,
        field="lookup index shard",
    )
    del payload
    _require_identity(shard, task_id, generation_id, "lookup index shard")
    if shard.get("schema_version") != RESULT_INDEX_SCHEMA_VERSION or shard.get("shard_kind") != "lookup":
        raise _mismatch("lookup index shard schema 非法")
    if shard.get("shard_id") != match.group(1) or shard.get("partition") != partition:
        raise _mismatch("lookup index shard 身份不一致")
    entries = shard.get("entries")
    if not isinstance(entries, list):
        raise _mismatch("lookup entries 必须是数组")
    matches = [entry for entry in entries if isinstance(entry, dict) and entry.get("result_id") == metric_result_id]
    if len(matches) != 1:
        raise KpiMetricResultNotFoundError(task_id, generation_id, metric_result_id)
    entry = matches[0]
    if set(entry) != _LOOKUP_ENTRY_KEYS:
        raise _mismatch("lookup entry 字段集合不匹配")
    if not isinstance(entry["result_row_offset"], int) or isinstance(entry["result_row_offset"], bool):
        raise _mismatch("lookup entry offset 非法")
    return entry


def _read_result_row(
    generation_root: Path,
    root: dict[str, Any],
    task_id: str,
    generation_id: str,
    entry: dict[str, Any],
    metric_result_id: str,
) -> dict[str, Any]:
    row_path = entry["result_row_shard"]
    if not isinstance(row_path, str) or _ROW_SHARD_PATTERN.fullmatch(row_path) is None:
        raise _mismatch("result row shard 路径非法")
    row_descriptors = [
        item for item in root.get("result_shards", []) if isinstance(item, dict) and item.get("path") == row_path
    ]
    if len(row_descriptors) != 1:
        raise _mismatch("result row shard 未在 root 声明")
    offset = entry["result_row_offset"]
    payload, shard = _read_descriptor_file(
        generation_root,
        row_descriptors[0],
        expected_path=row_path,
        field="result row shard",
    )
    del payload
    _require_identity(shard, task_id, generation_id, "result row shard")
    if shard.get("schema_version") != RESULT_SHARD_SCHEMA_VERSION or shard.get("shard_kind") != "result_rows":
        raise _mismatch("result row shard schema 非法")
    shard_id = _ROW_SHARD_PATTERN.fullmatch(row_path).group(1)
    if shard.get("shard_id") != shard_id:
        raise _mismatch("result row shard 身份不一致")
    rows = shard.get("rows")
    if not isinstance(rows, list) or offset >= len(rows):
        raise _mismatch("result row offset 越界")
    row = rows[offset]
    if not isinstance(row, dict) or row.get("result_id") != metric_result_id:
        raise _mismatch("result row 定位不一致")
    return row


def read_active_evidence(
    task_root: Path | str,
    metric_result_id: str,
    *,
    expected_generation_id: str | None = None,
) -> KpiMetricEvidenceV7:
    """按冻结读取边界读取单条 evidence；错误不触碰其他 evidence。"""

    root_path = Path(task_root)
    with shared_task_lock(root_path):
        kpi_root = root_path / "kpi"
        current_path = kpi_root / "current.json"
        if not current_path.is_file():
            raise KpiConfigError(409, "kpi_result_not_ready", "KPI 结果尚未发布", detail={"reason": "publish_failed"})
        raw_current = _read_bounded(current_path, "current")
        current = _parse_json(raw_current, "current")
        if current.get("schema_version") != CURRENT_SCHEMA_VERSION:
            raise _mismatch("current schema 非法")
        task_id = current.get("task_id")
        generation_id = current.get("generation_id")
        if not isinstance(task_id, str) or not isinstance(generation_id, str):
            raise _mismatch("current 身份非法")
        _require_identity(current, task_id, generation_id, "current")
        if current.get("generation_dir") != f"generations/{generation_id}":
            raise _mismatch("current generation_dir 不一致")
        if expected_generation_id is not None and generation_id != expected_generation_id:
            raise KpiGenerationStaleError(task_id, generation_id, expected_generation_id)

        generation_root = kpi_root / "generations" / generation_id
        payload, root = _read_descriptor_file(
            generation_root,
            current.get("files", {}).get("result"),
            expected_path="result.json",
            field="result root",
        )
        del payload
        _require_identity(root, task_id, generation_id, "result root")
        if root.get("schema_version") != RESULT_SCHEMA_VERSION:
            raise _mismatch("result root schema 非法")
        entry = _read_lookup_entry(generation_root, root, task_id, generation_id, metric_result_id)
        row = _read_result_row(generation_root, root, task_id, generation_id, entry, metric_result_id)

        row_evidence = row.get("evidence")
        if not isinstance(row_evidence, dict) or not isinstance(row_evidence.get("evidence_id"), str):
            raise _mismatch("result row evidence 引用非法")
        evidence_id = row_evidence["evidence_id"]
        object_row = row.get("object")
        object_key = object_row.get("object_key") if isinstance(object_row, dict) else None
        if not isinstance(object_key, str):
            raise _mismatch("result row object_key 非法")
        if row_evidence.get("available") is not True:
            reason = row_evidence.get("unavailable_reason")
            if not isinstance(reason, str):
                reason = "file_missing"
            raise KpiEvidenceUnavailableError(
                reason=reason,
                task_id=task_id,
                generation_id=generation_id,
                evidence_id=evidence_id,
                result_id=metric_result_id,
                object_key=object_key,
                message="KPI 证据不可用",
            )

        evidence_path = f"evidence/{evidence_id}.json"
        payload, manifest = _read_descriptor_file(
            generation_root,
            current.get("files", {}).get("manifest"),
            expected_path="manifest.json",
            field="manifest",
        )
        del payload
        _require_identity(manifest, task_id, generation_id, "manifest")
        if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION or manifest.get("state") != "complete":
            raise _mismatch("manifest 状态或 schema 非法")
        descriptors = [
            item for item in manifest.get("files", []) if isinstance(item, dict) and item.get("path") == evidence_path
        ]
        if len(descriptors) != 1:
            raise _mismatch("manifest 缺少目标 evidence")
        try:
            raw_evidence = _read_bounded(generation_root / evidence_path, "evidence")
        except KpiConfigError as exc:
            if exc.code == "kpi_result_manifest_mismatch" and not (generation_root / evidence_path).exists():
                reason = "file_missing"
            elif exc.message.endswith("文件大小或哈希不一致"):
                reason = "file_corrupt"
            else:
                reason = "read_failed"
            raise KpiEvidenceUnavailableError(
                reason=reason,
                task_id=task_id,
                generation_id=generation_id,
                evidence_id=evidence_id,
                result_id=metric_result_id,
                object_key=object_key,
                message="KPI 证据不可用",
            ) from exc
        if descriptors[0].get("size_bytes") != len(raw_evidence) or descriptors[0].get("sha256") != sha256_bytes(
            raw_evidence
        ):
            raise KpiEvidenceUnavailableError(
                reason="file_corrupt",
                task_id=task_id,
                generation_id=generation_id,
                evidence_id=evidence_id,
                result_id=metric_result_id,
                object_key=object_key,
                message="KPI 证据不可用",
            )
        try:
            value = json.loads(raw_evidence.decode("utf-8"))
            payload_model = KpiMetricEvidenceV7.model_validate(value)
        except (UnicodeDecodeError, json.JSONDecodeError, ValidationError):
            raise KpiEvidenceUnavailableError(
                reason="schema_invalid",
                task_id=task_id,
                generation_id=generation_id,
                evidence_id=evidence_id,
                result_id=metric_result_id,
                object_key=object_key,
                message="KPI 证据 Schema 不合法",
            ) from None
        if (
            payload_model.task_id != task_id
            or payload_model.generation_id != generation_id
            or payload_model.evidence_id != evidence_id
            or payload_model.result_id != metric_result_id
        ):
            raise KpiEvidenceUnavailableError(
                reason="schema_invalid",
                task_id=task_id,
                generation_id=generation_id,
                evidence_id=evidence_id,
                result_id=metric_result_id,
                object_key=object_key,
                message="KPI 证据 Schema 不合法",
            )
        return payload_model


__all__ = [
    "KpiEvidenceUnavailableError",
    "KpiGenerationStaleError",
    "KpiMetricResultNotFoundError",
    "read_active_evidence",
]
