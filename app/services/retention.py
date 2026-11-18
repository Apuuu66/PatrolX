"""磁盘现场留存治理：只保留最近 N 个任务现场，数据库长期保留。

保留集合 = 按 ``COALESCE(last_run_at, created_at)`` 倒序前 50 个任务 ∪ 所有
``pending``/``running`` 任务。清理通过统一 purge job 删除任务现场，不改动任务行和四类
台账；只把 active generation / 文件索引标记为文件已清理。单次删除失败保留可重试 job，
由下一次任务结束时的清理重试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import settings
from app.core.logging import get_logger
from app.models.db import (
    TaskKpiPointFile,
    TaskKpiPointGeneration,
    TaskKpiPointReadLease,
    session_factory,
)
from app.services import kpi_point_publish, task_db

logger = get_logger("patrolx.retention")

MAX_RETAINED_SCENES = 50
_EXEMPT_STATUSES = {"pending", "running"}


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
    """一次留存清理的结果，供调用方记录日志。"""

    retained: set[str] = field(default_factory=set)
    removed_directories: list[str] = field(default_factory=list)
    removed_packages: list[str] = field(default_factory=list)
    failed_paths: list[str] = field(default_factory=list)
    skipped_unknown: list[str] = field(default_factory=list)
    blocked_tasks: list[str] = field(default_factory=list)
    job_ids: list[str] = field(default_factory=list)


def _has_active_task_lease(task_id: str, *, now: datetime) -> bool:
    """任务下任一未过期读租约都会阻止 retention 物理清理。"""
    with session_factory() as session:
        leases = session.query(TaskKpiPointReadLease).filter(TaskKpiPointReadLease.task_id == task_id).all()
        return any(not kpi_point_publish.lease_expired({"expires_at": lease.expires_at}, now=now) for lease in leases)


def _mark_task_files_purged(task_id: str, *, now: datetime) -> None:
    """保留 active generation/manifest 行，只标记其文件已随任务现场清理。"""
    with session_factory() as session:
        session.query(TaskKpiPointGeneration).filter(
            TaskKpiPointGeneration.task_id == task_id,
            TaskKpiPointGeneration.status == "active",
            TaskKpiPointGeneration.files_purged_at.is_(None),
        ).update({TaskKpiPointGeneration.files_purged_at: now}, synchronize_session=False)
        session.query(TaskKpiPointFile).filter(
            TaskKpiPointFile.task_id == task_id,
            TaskKpiPointFile.purged_at.is_(None),
        ).update({TaskKpiPointFile.purged_at: now}, synchronize_session=False)
        session.commit()


def _cleanup_task(
    task_id: str,
    *,
    output_dir: Path,
    uploads_dir: Path,
    result: CleanupResult,
    now: datetime,
) -> None:
    """通过 retention purge job 清理单个非保留任务。"""
    output_path = output_dir / task_id
    uploads_path = uploads_dir / task_id
    existing_paths = [path for path in (output_path, uploads_path) if path.exists() or path.is_symlink()]
    if not existing_paths:
        return
    if _has_active_task_lease(task_id, now=now):
        result.blocked_tasks.append(task_id)
        logger.info("scene_cleanup_blocked", task_id=task_id, reason="lease_active")
        return

    job = kpi_point_publish.enqueue_purge_job(
        task_id,
        job_kind="retention",
        paths=(f"output:{task_id}", f"uploads:{task_id}"),
        now=now,
    )
    result.job_ids.append(job.job_id)
    claimed = kpi_point_publish.claim_purge_job(job.job_id, now=now)
    if claimed is None:
        result.blocked_tasks.append(task_id)
        logger.info("scene_cleanup_blocked", task_id=task_id, reason="purge_job_busy", job_id=job.job_id)
        return

    purge_result = kpi_point_publish.run_purge_job(
        job.job_id,
        root=output_dir,
        uploads_root=uploads_dir,
        now=now,
    )
    if purge_result.status != "completed":
        result.failed_paths.extend(str(path) for path in existing_paths)
        logger.warning(
            "scene_cleanup_failed",
            task_id=task_id,
            job_id=job.job_id,
            error_code=purge_result.error_code,
            next_retry_at=purge_result.next_retry_at,
            status="failed",
        )
        return

    _mark_task_files_purged(task_id, now=now)
    result.removed_directories.extend(str(path) for path in existing_paths)


def cleanup(
    *,
    output: Path | None = None,
    uploads: Path | None = None,
    records: list[task_db.TaskRecordView] | None = None,
) -> CleanupResult:
    """清理不在保留集合内的任务现场；通过 purge job，不删除任务资产行。"""
    output_dir = output or settings.output
    uploads_dir = uploads or settings.uploads
    rows = task_db.list_task_records() if records is None else records
    known_ids = {record.task_id for record in rows}
    retained = retained_task_ids(rows)
    result = CleanupResult(retained=retained)
    now = datetime.now(UTC)

    disk_task_ids: set[str] = set()
    for base in (uploads_dir, output_dir):
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            task_id = child.name
            if task_id not in known_ids:
                result.skipped_unknown.append(str(child))
                continue
            disk_task_ids.add(task_id)

    for task_id in sorted(disk_task_ids - retained):
        _cleanup_task(
            task_id,
            output_dir=output_dir,
            uploads_dir=uploads_dir,
            result=result,
            now=now,
        )

    logger.info(
        "scene_cleanup_done",
        retained_count=len(retained),
        removed_directory_count=len(result.removed_directories),
        removed_package_count=len(result.removed_packages),
        failed_count=len(result.failed_paths),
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
