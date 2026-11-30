"""KPI v7 磁盘现场留存治理：只保留最近 N 个任务现场。

留存集合按 ``COALESCE(last_run_at, created_at)`` 倒序取前 50 个任务，并叠加所有
``pending``/``running`` 任务。KPI retention purge 的唯一删除根是
``output/<task_id>/kpi/``；锁文件、任务元数据、报告、上传包与长期配置资产必须保留。
清理通过 ``task_data_purge_jobs`` 的精确 completed fence 固化，可安全重试。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.models.db import TaskDataPurgeJob, session_factory
from app.services import task_db
from app.services.kpi_v7 import snapshot
from app.services.kpi_v7.result_lock import KpiResultBusyError, task_result_lock

logger = get_logger("patrolx.retention")

MAX_RETAINED_SCENES = 50
_EXEMPT_STATUSES = {"pending", "running"}
KPI_ROOT_RELPATH = "kpi/"
DEFAULT_LOCK_TIMEOUT_SECONDS = 0.5


def _sort_key(record: task_db.TaskRecordView) -> tuple[datetime, str]:
    """排序键：最近一次运行开始时刻优先，从未运行回退创建时刻。"""
    value = record.last_run_at or record.created_at
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value, record.task_id


def retained_task_ids(records: list[task_db.TaskRecordView] | None = None) -> set[str]:
    """计算保留集合：最近 N 个任务 ∪ 执行中任务。"""
    rows = task_db.list_task_records() if records is None else records
    ordered = sorted(rows, key=_sort_key, reverse=True)
    retained = {record.task_id for record in ordered[:MAX_RETAINED_SCENES]}
    retained |= {record.task_id for record in rows if record.status in _EXEMPT_STATUSES}
    return retained


@dataclass(slots=True)
class CleanupResult:
    """一次 v7 retention 清理的结果，供调用方记录日志。"""

    retained: set[str] = field(default_factory=set)
    purged_tasks: list[str] = field(default_factory=list)
    already_cleaned: list[str] = field(default_factory=list)
    failed_tasks: list[str] = field(default_factory=list)
    skipped_unknown: list[str] = field(default_factory=list)
    blocked_tasks: list[str] = field(default_factory=list)
    job_ids: list[str] = field(default_factory=list)


def _package_fingerprint(path: Path) -> dict[str, Any]:
    """核对原始上传包在清理前后不能发生任何变化。"""
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("original_package_missing")
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest.hexdigest()}


def _resolved_task_root(output_dir: Path, task_id: str) -> Path:
    root = output_dir / task_id
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError("task_root_invalid")
    return root


def _validate_kpi_root(task_root: Path) -> Path:
    """严格解析唯一删除根 ``output/<task_id>/kpi/``，拒绝 symlink 与路径逃逸。"""
    resolved_root = task_root.resolve(strict=True)
    candidate = task_root / KPI_ROOT_RELPATH
    if candidate.is_symlink():
        raise RuntimeError("kpi_root_symlink")
    resolved = candidate.resolve(strict=False)
    if resolved != resolved_root / KPI_ROOT_RELPATH or not resolved.is_relative_to(resolved_root):
        raise RuntimeError("kpi_root_unsafe")
    return candidate


def _remove_kpi_root(kpi_root: Path) -> None:
    """删除 KPI 目录本体；不清理其父目录，不跟随或删除 symlink。"""
    if not kpi_root.exists():
        return
    if kpi_root.is_symlink():
        raise RuntimeError("kpi_root_symlink")
    shutil.rmtree(kpi_root)
    parent_fd = os.open(kpi_root.parent, os.O_RDONLY)
    try:
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def _clear_completed_fences(task_id: str) -> None:
    """同一任务进入新 purge 前显式清除旧 kpi_v7 completed fence。"""
    with session_factory() as session:
        session.query(TaskDataPurgeJob).filter(
            TaskDataPurgeJob.task_id == task_id,
            TaskDataPurgeJob.job_kind == "kpi_v7",
        ).delete(synchronize_session=False)
        session.commit()


def _latest_fence_epoch(task_id: str) -> int:
    """读取旧 fence 的最大 epoch，为下一次清理分配更大的 run epoch。"""
    with session_factory() as session:
        values = (
            session.query(TaskDataPurgeJob.run_epoch)
            .filter(TaskDataPurgeJob.task_id == task_id, TaskDataPurgeJob.job_kind == "kpi_v7")
            .all()
        )
        return max((int(value[0] or 0) for value in values), default=0)


def _create_fence_record(
    task_id: str,
    *,
    request_fingerprint: str,
    status: str,
    run_epoch: int,
    error_code: str | None,
    now: datetime,
) -> tuple[str, str]:
    """创建或更新同一任务当前 purge run 的唯一 job 记录。"""
    run_id = f"kpi_retention_{uuid.uuid4().hex}"
    job_id = f"job_{uuid.uuid4().hex}"
    with session_factory() as session:
        row = TaskDataPurgeJob(
            job_id=job_id,
            task_id=task_id,
            scope_key="kpi_v7",
            job_kind="kpi_v7",
            status=status,
            attempt_count=1,
            requested_at=now,
            started_at=now,
            completed_at=now if status == "completed" else None,
            next_retry_at=now if status == "failed" else None,
            error_code=error_code,
            request_fingerprint=request_fingerprint,
            paths=[KPI_ROOT_RELPATH],
            run_id=run_id,
            run_epoch=run_epoch,
        )
        session.add(row)
        session.commit()
    return job_id, run_id


def _complete_fence_record(job_id: str, *, now: datetime, error_code: str | None = None) -> None:
    """把已 claim 的 purge run 收敛为 completed 或 failed。"""
    with session_factory() as session:
        row = session.get(TaskDataPurgeJob, job_id)
        if row is None:
            raise RuntimeError("purge_job_missing")
        if error_code is None:
            row.status = "completed"
            row.completed_at = now
            row.next_retry_at = None
            row.error_code = None
        else:
            row.status = "failed"
            row.completed_at = None
            row.next_retry_at = now
            row.error_code = error_code
        session.commit()


def _has_completed_fence(task_id: str) -> bool:
    """是否存在任意当前精确 kpi_v7 completed fence。"""
    with session_factory() as session:
        row = (
            session.query(TaskDataPurgeJob)
            .filter(
                TaskDataPurgeJob.task_id == task_id,
                TaskDataPurgeJob.job_kind == "kpi_v7",
                TaskDataPurgeJob.status == "completed",
                TaskDataPurgeJob.completed_at.is_not(None),
                TaskDataPurgeJob.run_id.is_not(None),
                TaskDataPurgeJob.run_id != "",
                TaskDataPurgeJob.run_epoch.is_not(None),
                TaskDataPurgeJob.run_epoch >= 0,
            )
            .first()
        )
        return row is not None


def _mark_already_cleaned(task_id: str, request_fingerprint: str, result: CleanupResult, now: datetime) -> None:
    """KPI 根已不存在时补齐 completed fence；已有 fence 则直接幂等返回。"""
    if _has_completed_fence(task_id):
        result.already_cleaned.append(task_id)
        return
    run_epoch = _latest_fence_epoch(task_id) + 1
    job_id, _run_id = _create_fence_record(
        task_id,
        request_fingerprint=request_fingerprint,
        status="completed",
        run_epoch=run_epoch,
        error_code=None,
        now=now,
    )
    result.job_ids.append(job_id)
    result.already_cleaned.append(task_id)


def _cleanup_task(
    task_id: str,
    *,
    record: task_db.TaskRecordView,
    output_dir: Path,
    uploads_dir: Path,
    result: CleanupResult,
    now: datetime,
    lock_timeout: float,
) -> None:
    """在任务独占锁内执行恢复闸门和 KPI-only purge。"""
    try:
        task_root = _resolved_task_root(output_dir, task_id)
    except RuntimeError:
        result.failed_tasks.append(task_id)
        logger.warning("scene_cleanup_failed", task_id=task_id, error_code="task_root_invalid")
        return

    package_path = uploads_dir / task_id / record.name
    package_candidates = (package_path, uploads_dir / task_id / f"{task_id}.zip")
    try:
        fingerprint = _package_fingerprint(next(path for path in package_candidates if path.is_file()))
    except (StopIteration, RuntimeError):
        result.failed_tasks.append(task_id)
        logger.warning("scene_cleanup_failed", task_id=task_id, error_code="original_package_missing")
        return

    try:
        with task_result_lock(task_root, exclusive=True, timeout=lock_timeout):
            try:
                snapshot.recover_publication(task_root, task_id=task_id)
            except snapshot.KpiSnapshotError as exc:
                result.failed_tasks.append(task_id)
                logger.warning(
                    "scene_cleanup_failed",
                    task_id=task_id,
                    error_code="publication_recovery_failed",
                    detail=exc.code,
                )
                return

            kpi_root = _validate_kpi_root(task_root)
            request_fingerprint = f"sha256:{fingerprint['sha256']}"
            if not kpi_root.exists():
                _mark_already_cleaned(task_id, request_fingerprint, result, now)
                return

            _clear_completed_fences(task_id)
            run_epoch = _latest_fence_epoch(task_id) + 1
            job_id, _run_id = _create_fence_record(
                task_id,
                request_fingerprint=request_fingerprint,
                status="running",
                run_epoch=run_epoch,
                error_code=None,
                now=now,
            )
            result.job_ids.append(job_id)
            try:
                _remove_kpi_root(kpi_root)
                after_fingerprint = _package_fingerprint(next(path for path in package_candidates if path.is_file()))
                if after_fingerprint != fingerprint:
                    raise RuntimeError("original_package_changed")
                _complete_fence_record(job_id, now=now)
                result.purged_tasks.append(task_id)
            except (OSError, RuntimeError, snapshot.KpiSnapshotError) as exc:
                code = getattr(exc, "code", None) or str(exc)
                _complete_fence_record(job_id, now=now, error_code=str(code))
                result.failed_tasks.append(task_id)
                logger.warning("scene_cleanup_failed", task_id=task_id, job_id=job_id, error_code=str(code))
                return
    except KpiResultBusyError:
        result.blocked_tasks.append(task_id)
        logger.info("scene_cleanup_blocked", task_id=task_id, reason="kpi_result_busy")
    except (OSError, RuntimeError, snapshot.KpiSnapshotError) as exc:
        result.failed_tasks.append(task_id)
        logger.warning("scene_cleanup_failed", task_id=task_id, error_code=getattr(exc, "code", None) or str(exc))


def cleanup(
    *,
    output: Path | None = None,
    uploads: Path | None = None,
    records: list[task_db.TaskRecordView] | None = None,
    lock_timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
) -> CleanupResult:
    """清理不在保留集合内任务的 KPI 磁盘现场，并固化精确 completed fence。"""
    output_dir = output or settings.output
    uploads_dir = uploads or settings.uploads
    rows = task_db.list_task_records() if records is None else records
    known = {record.task_id: record for record in rows}
    retained = retained_task_ids(rows)
    result = CleanupResult(retained=retained)
    now = datetime.now(UTC)

    disk_task_ids: set[str] = set()
    if output_dir.is_dir():
        for child in sorted(output_dir.iterdir()):
            if not child.is_dir():
                continue
            task_id = child.name
            if task_id not in known:
                result.skipped_unknown.append(str(child))
                continue
            disk_task_ids.add(task_id)

    for task_id in sorted(disk_task_ids - retained):
        _cleanup_task(
            task_id,
            record=known[task_id],
            output_dir=output_dir,
            uploads_dir=uploads_dir,
            result=result,
            now=now,
            lock_timeout=lock_timeout,
        )

    logger.info(
        "scene_cleanup_done",
        retained_count=len(retained),
        purged_count=len(result.purged_tasks),
        already_cleaned_count=len(result.already_cleaned),
        failed_count=len(result.failed_tasks),
        blocked_count=len(result.blocked_tasks),
        purge_job_count=len(result.job_ids),
    )
    return result


def cleanup_safely(
    *,
    output: Path | None = None,
    uploads: Path | None = None,
    records: list[task_db.TaskRecordView] | None = None,
) -> CleanupResult | None:
    """终态收口使用的安全清理入口：任何异常只记日志，不改变任务终态。"""
    try:
        return cleanup(output=output, uploads=uploads, records=records)
    except Exception as exc:  # noqa: BLE001 - 清理失败不得影响任务终态与已发布数据
        logger.warning("scene_cleanup_error", error=str(exc), status="failed")
        return None
