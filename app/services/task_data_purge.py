"""任务派生数据物理清理任务的安全入队、claim 与执行。"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db import TaskDataPurgeJob, session_factory

PURGE_RETRY_DELAY = timedelta(seconds=60)
_CLAIMABLE_STATUSES = frozenset({"pending"})
_PURGE_TERMINAL_SUCCESS = "completed"
_PURGE_TERMINAL_FAILED = "failed"


class TaskDataPurgeError(RuntimeError):
    """带稳定错误码的清理任务错误。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class PurgeJob:
    """任务派生数据清理任务的持久化视图。"""

    job_id: str
    task_id: str
    scope_key: str | None
    job_kind: str
    status: str
    attempt_count: int
    requested_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    next_retry_at: datetime | None
    error_code: str | None
    request_fingerprint: str
    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PurgeJobResult:
    """单次 purge 执行结果。"""

    job_id: str
    status: str
    attempt_count: int
    deleted_paths: tuple[str, ...]
    missing_paths: tuple[str, ...]
    next_retry_at: datetime | None
    error_code: str | None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite 回读可能丢失时区；统一按 UTC 规范化后比较。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _task_root(root: Path | None, task_id: str) -> Path:
    base = Path(root) if root is not None else settings.output
    return base / task_id


def _validate_relative_path(relative_path: str) -> PurePosixPath:
    """返回规范化相对路径；拒绝绝对路径、父目录、NUL、反斜杠与空段。"""
    text = str(relative_path)
    if not text or "\x00" in text or "\\" in text:
        raise TaskDataPurgeError("path_unsafe", "清理路径非法")
    pure = PurePosixPath(text)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise TaskDataPurgeError("path_unsafe", "清理路径非法")
    return pure


def _parse_purge_path(relative_path: str) -> tuple[str, PurePosixPath]:
    """解析 purge 路径目标。

    普通 generation 路径仍相对于 ``output/<task_id>``；任务级删除使用
    ``output:<相对 output 根路径>`` / ``uploads:<相对 uploads 根路径>``，
    避免把绝对路径写入数据库。
    """
    text = str(relative_path)
    for namespace in ("output", "uploads"):
        prefix = f"{namespace}:"
        if text.startswith(prefix):
            relative = text[len(prefix) :]
            if not relative:
                raise TaskDataPurgeError("path_unsafe", "清理路径非法")
            return namespace, _validate_relative_path(relative)
    return "task", _validate_relative_path(text)


def _resolve_relative_path(task_root: Path, relative_path: str) -> Path:
    """把规范化相对路径解析到任务根内，拒绝 symlink 组件与逃逸。"""
    pure = _validate_relative_path(relative_path)
    root = Path(task_root)
    if root.is_symlink():
        raise TaskDataPurgeError("path_unsafe", "任务根路径不得是 symlink")
    try:
        resolved_root = root.resolve(strict=False)
    except OSError as exc:
        raise TaskDataPurgeError("purge_io_failed", "任务根路径解析失败") from exc
    if resolved_root.exists() and not resolved_root.is_dir():
        raise TaskDataPurgeError("path_unsafe", "任务根路径不是目录")

    candidate = resolved_root
    for part in pure.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise TaskDataPurgeError("path_unsafe", "清理路径经过 symlink")
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise TaskDataPurgeError("purge_io_failed", "清理路径解析失败") from exc
    if not resolved.is_relative_to(resolved_root):
        raise TaskDataPurgeError("path_unsafe", "清理路径逃逸任务根")
    return resolved


def _resolve_base_path(base: Path, relative_path: PurePosixPath) -> Path:
    """把相对路径安全解析到显式根目录内，拒绝 symlink 与逃逸。"""
    root = Path(base)
    if root.is_symlink():
        raise TaskDataPurgeError("path_unsafe", "清理根路径不得是 symlink")
    try:
        resolved_root = root.resolve(strict=False)
    except OSError as exc:
        raise TaskDataPurgeError("purge_io_failed", "清理根路径解析失败") from exc
    if resolved_root.exists() and not resolved_root.is_dir():
        raise TaskDataPurgeError("path_unsafe", "清理根路径不是目录")

    candidate = resolved_root
    for part in relative_path.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise TaskDataPurgeError("path_unsafe", "清理路径经过 symlink")
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise TaskDataPurgeError("purge_io_failed", "清理路径解析失败") from exc
    if not resolved.is_relative_to(resolved_root):
        raise TaskDataPurgeError("path_unsafe", "清理路径逃逸根目录")
    return resolved


def _remove_path(resolved: Path, relative_path: str) -> None:
    """删除单个显式解析路径；文件或目录均可，绝不跟随 symlink。"""
    if resolved.is_symlink():
        raise TaskDataPurgeError("path_unsafe", "拒绝删除 symlink")
    if resolved.is_dir():
        # Windows 的目录句柄释放存在短暂延迟，145/目录非空值得有限重试；其他错误立即交给 job 重试。
        for attempt in range(4):
            try:
                shutil.rmtree(resolved)
                return
            except OSError as exc:
                transient = (getattr(exc, "winerror", None) or exc.errno) == 145
                if not transient or attempt == 3:
                    raise
                time.sleep(0.05 * (attempt + 1))
    else:
        resolved.unlink()


@contextmanager
def _session_scope(session: Session | None) -> Iterator[Session]:
    if session is not None:
        yield session
        return
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------------------
# scope key 与跨进程文件锁
# ---------------------------------------------------------------------------


def _purge_job_from_row(row: TaskDataPurgeJob) -> PurgeJob:
    return PurgeJob(
        job_id=row.job_id,
        task_id=row.task_id,
        scope_key=row.scope_key,
        job_kind=row.job_kind,
        status=row.status,
        attempt_count=row.attempt_count,
        requested_at=_as_utc(row.requested_at) or _utc_now(),
        started_at=_as_utc(row.started_at),
        completed_at=_as_utc(row.completed_at),
        next_retry_at=_as_utc(row.next_retry_at),
        error_code=row.error_code,
        request_fingerprint=row.request_fingerprint,
        paths=tuple(row.paths or ()),
    )


def _request_fingerprint(task_id: str, scope: str | None, job_kind: str, paths: Sequence[str]) -> str:
    payload = json.dumps(
        {"task_id": task_id, "scope_key": scope, "job_kind": job_kind, "paths": sorted(paths)},
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def enqueue_purge_job(
    task_id: str,
    *,
    job_kind: str,
    paths: Sequence[str],
    scope_key: str | None = None,
    request_fingerprint: str | None = None,
    session: Session | None = None,
    now: datetime | None = None,
    commit: bool = True,
) -> PurgeJob:
    """幂等入队清理任务；相同请求复用未完成 job，完成后再次入队开启新周期。"""
    normalized = sorted(str(path) for path in paths)
    for rel in normalized:
        _parse_purge_path(rel)
    fingerprint = request_fingerprint or _request_fingerprint(task_id, scope_key, job_kind, normalized)
    ts = _as_utc(now) or _utc_now()
    with _session_scope(session) as db:
        existing = db.scalars(
            select(TaskDataPurgeJob)
            .where(
                TaskDataPurgeJob.task_id == task_id,
                TaskDataPurgeJob.scope_key == scope_key,
                TaskDataPurgeJob.job_kind == job_kind,
                TaskDataPurgeJob.request_fingerprint == fingerprint,
                TaskDataPurgeJob.status != _PURGE_TERMINAL_SUCCESS,
            )
            .order_by(TaskDataPurgeJob.requested_at.desc())
        ).first()
        if existing is not None:
            return _purge_job_from_row(existing)
        row = TaskDataPurgeJob(
            job_id=uuid.uuid4().hex,
            task_id=task_id,
            scope_key=scope_key,
            job_kind=job_kind,
            status="pending",
            attempt_count=0,
            requested_at=ts,
            request_fingerprint=fingerprint,
            paths=normalized,
        )
        db.add(row)
        if commit:
            db.commit()
        else:
            db.flush()
        return _purge_job_from_row(row)


def _claimable(row: TaskDataPurgeJob, now: datetime) -> bool:
    if row.status in _CLAIMABLE_STATUSES:
        return True
    if row.status == _PURGE_TERMINAL_FAILED:
        next_retry = _as_utc(row.next_retry_at)
        return next_retry is not None and next_retry <= now
    return False


def claim_purge_job(
    job_id: str | None = None,
    *,
    session: Session | None = None,
    now: datetime | None = None,
) -> PurgeJob | None:
    """claim 一个可执行任务；未指定 job_id 时取最旧的 pending/到期重试任务。"""
    ts = _as_utc(now) or _utc_now()
    with _session_scope(session) as db:
        if job_id is not None:
            row = db.get(TaskDataPurgeJob, job_id)
            if row is None or not _claimable(row, ts):
                return None
        else:
            row = db.scalars(
                select(TaskDataPurgeJob)
                .where(
                    or_(
                        TaskDataPurgeJob.status.in_(_CLAIMABLE_STATUSES),
                        and_(
                            TaskDataPurgeJob.status == _PURGE_TERMINAL_FAILED,
                            TaskDataPurgeJob.next_retry_at.is_not(None),
                            TaskDataPurgeJob.next_retry_at <= ts,
                        ),
                    )
                )
                .order_by(TaskDataPurgeJob.requested_at, TaskDataPurgeJob.job_id)
                .limit(1)
            ).first()
            if row is None:
                return None
        row.status = "running"
        row.attempt_count += 1
        row.started_at = ts
        row.error_code = None
        db.commit()
        return _purge_job_from_row(row)


def run_purge_job(
    job_id: str,
    *,
    root: Path | None = None,
    uploads_root: Path | None = None,
    session: Session | None = None,
    now: datetime | None = None,
) -> PurgeJobResult:
    """执行已 claim 的清理任务；缺失文件视为成功，失败保留可重试 job。"""
    ts = _as_utc(now) or _utc_now()
    with _session_scope(session) as db:
        row = db.get(TaskDataPurgeJob, job_id)
        if row is None:
            raise TaskDataPurgeError("purge_job_not_found", "清理任务不存在")
        if row.status != "running":
            raise TaskDataPurgeError("purge_job_not_claimed", "清理任务必须先 claim")
        output_base = Path(root) if root is not None else settings.output
        upload_base = Path(uploads_root) if uploads_root is not None else settings.uploads
        task_root = _task_root(output_base, row.task_id)
        deleted: list[str] = []
        missing: list[str] = []
        try:
            for rel in row.paths or ():
                namespace, relative = _parse_purge_path(rel)
                if namespace == "output":
                    resolved = _resolve_base_path(output_base, relative)
                elif namespace == "uploads":
                    resolved = _resolve_base_path(upload_base, relative)
                else:
                    resolved = _resolve_relative_path(task_root, str(relative))
                if not resolved.exists() and not resolved.is_symlink():
                    missing.append(rel)
                    continue
                _remove_path(resolved, rel)
                deleted.append(rel)
        except TaskDataPurgeError as exc:
            row.status = _PURGE_TERMINAL_FAILED
            row.error_code = exc.code
            row.next_retry_at = ts + PURGE_RETRY_DELAY
            db.commit()
            return PurgeJobResult(
                job_id=job_id,
                status=_PURGE_TERMINAL_FAILED,
                attempt_count=row.attempt_count,
                deleted_paths=tuple(deleted),
                missing_paths=tuple(missing),
                next_retry_at=row.next_retry_at,
                error_code=exc.code,
            )
        except OSError:
            row.status = _PURGE_TERMINAL_FAILED
            row.error_code = "purge_io_failed"
            row.next_retry_at = ts + PURGE_RETRY_DELAY
            db.commit()
            return PurgeJobResult(
                job_id=job_id,
                status=_PURGE_TERMINAL_FAILED,
                attempt_count=row.attempt_count,
                deleted_paths=tuple(deleted),
                missing_paths=tuple(missing),
                next_retry_at=row.next_retry_at,
                error_code="purge_io_failed",
            )
        row.status = _PURGE_TERMINAL_SUCCESS
        row.completed_at = ts
        db.commit()
        return PurgeJobResult(
            job_id=job_id,
            status=_PURGE_TERMINAL_SUCCESS,
            attempt_count=row.attempt_count,
            deleted_paths=tuple(deleted),
            missing_paths=tuple(missing),
            next_retry_at=None,
            error_code=None,
        )


# ---------------------------------------------------------------------------
