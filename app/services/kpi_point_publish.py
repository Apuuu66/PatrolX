"""KPI 点 generation 生命周期基础设施：发布锁、读租约、清理任务与 staging 目录。

边界（宪法/契约红线）：
- 只操作 043 新生命周期表（``task_kpi_point_generation_locks`` /
  ``task_kpi_point_read_leases`` / ``task_data_purge_jobs``），不触碰任务台账或
  task_db 其他表；generation/文件行仅作只读来源用于收集待清理的相对路径。
- 文件删除只针对显式传入的规范化相对路径；拒绝绝对路径、``..``、NUL、反斜杠与
  symlink 逃逸；禁止 glob 与目录枚举；不主动扫描真实数据目录。
- 所有时间字段 UTC 持久化并统一以 ``*_at`` 命名；可注入 ``now`` 保证 TTL/lease
  判定可确定性测试。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.file_lock import FileLockBusyError, acquire_file_lock, release_file_lock
from app.models.db import (
    TaskDataPurgeJob,
    TaskKpiPointFile,
    TaskKpiPointGeneration,
    TaskKpiPointGenerationLock,
    TaskKpiPointReadLease,
    session_factory,
)

KPI_POINT_LOCK_TTL = timedelta(seconds=60)
KPI_POINT_LEASE_TTL = timedelta(seconds=30)
KPI_POINT_PURGE_RETRY_DELAY = timedelta(seconds=60)
KPI_POINT_LOCK_DIR_NAME = ".kpi-locks"
KPI_POINT_STAGING_PREFIX = ".tmp-"

_CLEANABLE_STATUSES = frozenset({"superseded", "failed"})
_STALE_PUBLISH_STATUSES = frozenset({"building", "validated"})
_CLAIMABLE_STATUSES = frozenset({"pending"})
_PURGE_TERMINAL_SUCCESS = "completed"
_PURGE_TERMINAL_FAILED = "failed"


class KpiPointPublishError(RuntimeError):
    """带稳定错误码的 generation 生命周期错误。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ScopeLock:
    """scope 发布锁的持久化视图。"""

    scope_key: str
    owner_token: str
    acquired_at: datetime
    heartbeat_at: datetime
    expires_at: datetime
    task_id: str
    network_element_type: str
    source_rule_code: str


@dataclass(frozen=True, slots=True)
class ReadLease:
    """证据读取租约的持久化视图。"""

    lease_id: str
    generation_id: str
    task_id: str
    owner_token: str
    acquired_at: datetime
    heartbeat_at: datetime
    expires_at: datetime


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


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """单个 generation 文件清理结果。"""

    generation_id: str
    outcome: Literal["cleaned", "blocked", "skipped", "failed"]
    reason: str
    job_id: str | None = None


@dataclass(frozen=True, slots=True)
class StaleRecoveryResult:
    """stale generation 批量恢复汇总。"""

    cleaned: tuple[str, ...]
    blocked: tuple[str, ...]
    skipped: tuple[str, ...]

    @property
    def total(self) -> int:
        return len(self.cleaned) + len(self.blocked) + len(self.skipped)


# ---------------------------------------------------------------------------
# 时间与路径基础
# ---------------------------------------------------------------------------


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


def _validate_scope_key(scope: str) -> None:
    if not isinstance(scope, str) or len(scope) != 64 or any(char not in "0123456789abcdef" for char in scope):
        raise KpiPointPublishError("path_unsafe", "scope key 非法，拒绝用于文件路径")


def _validate_relative_path(relative_path: str) -> PurePosixPath:
    """返回规范化相对路径；拒绝绝对路径、父目录、NUL、反斜杠与空段。"""
    text = str(relative_path)
    if not text or "\x00" in text or "\\" in text:
        raise KpiPointPublishError("path_unsafe", "清理路径非法")
    pure = PurePosixPath(text)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise KpiPointPublishError("path_unsafe", "清理路径非法")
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
                raise KpiPointPublishError("path_unsafe", "清理路径非法")
            return namespace, _validate_relative_path(relative)
    return "task", _validate_relative_path(text)


def _resolve_relative_path(task_root: Path, relative_path: str) -> Path:
    """把规范化相对路径解析到任务根内，拒绝 symlink 组件与逃逸。"""
    pure = _validate_relative_path(relative_path)
    root = Path(task_root)
    if root.is_symlink():
        raise KpiPointPublishError("path_unsafe", "任务根路径不得是 symlink")
    try:
        resolved_root = root.resolve(strict=False)
    except OSError as exc:
        raise KpiPointPublishError("purge_io_failed", "任务根路径解析失败") from exc
    if resolved_root.exists() and not resolved_root.is_dir():
        raise KpiPointPublishError("path_unsafe", "任务根路径不是目录")

    candidate = resolved_root
    for part in pure.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise KpiPointPublishError("path_unsafe", "清理路径经过 symlink")
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise KpiPointPublishError("purge_io_failed", "清理路径解析失败") from exc
    if not resolved.is_relative_to(resolved_root):
        raise KpiPointPublishError("path_unsafe", "清理路径逃逸任务根")
    return resolved


def _resolve_base_path(base: Path, relative_path: PurePosixPath) -> Path:
    """把相对路径安全解析到显式根目录内，拒绝 symlink 与逃逸。"""
    root = Path(base)
    if root.is_symlink():
        raise KpiPointPublishError("path_unsafe", "清理根路径不得是 symlink")
    try:
        resolved_root = root.resolve(strict=False)
    except OSError as exc:
        raise KpiPointPublishError("purge_io_failed", "清理根路径解析失败") from exc
    if resolved_root.exists() and not resolved_root.is_dir():
        raise KpiPointPublishError("path_unsafe", "清理根路径不是目录")

    candidate = resolved_root
    for part in relative_path.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise KpiPointPublishError("path_unsafe", "清理路径经过 symlink")
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise KpiPointPublishError("purge_io_failed", "清理路径解析失败") from exc
    if not resolved.is_relative_to(resolved_root):
        raise KpiPointPublishError("path_unsafe", "清理路径逃逸根目录")
    return resolved


def _remove_path(resolved: Path, relative_path: str) -> None:
    """删除单个显式解析路径；文件或目录均可，绝不跟随 symlink。"""
    if resolved.is_symlink():
        raise KpiPointPublishError("path_unsafe", "拒绝删除 symlink")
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


def scope_key(task_id: str, network_element_type: str, source_rule_code: str) -> str:
    """生成稳定、定长、可安全用于文件名与数据库主键的 scope 标识。"""
    payload = json.dumps(
        [task_id, network_element_type, source_rule_code],
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _lock_dir(root: Path | None) -> Path:
    base = Path(root) if root is not None else settings.output
    return base / KPI_POINT_LOCK_DIR_NAME


@contextmanager
def scope_file_lock(scope: str, *, root: Path | None = None, timeout: float = 0.0) -> Iterator[None]:
    """跨进程 scope 文件锁；进程退出后由内核自动释放，非阻塞失败抛 ``lock_busy``。"""
    _validate_scope_key(scope)
    lock_path = _lock_dir(root) / f"kpi-publish-{scope}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    deadline = time.monotonic() + max(timeout, 0.0)
    locked = False
    try:
        while True:
            try:
                acquire_file_lock(fd)
                locked = True
                break
            except FileLockBusyError:
                if time.monotonic() >= deadline:
                    raise KpiPointPublishError("lock_busy", "scope 发布文件锁被占用") from None
                time.sleep(0.05)
        yield
    finally:
        try:
            if locked:
                release_file_lock(fd)
        finally:
            os.close(fd)


# ---------------------------------------------------------------------------
# TaskKpiPointGenerationLock
# ---------------------------------------------------------------------------


def _lock_from_row(row: TaskKpiPointGenerationLock) -> ScopeLock:
    return ScopeLock(
        scope_key=row.scope_key,
        owner_token=row.owner_token,
        acquired_at=_as_utc(row.acquired_at) or _utc_now(),
        heartbeat_at=_as_utc(row.heartbeat_at) or _utc_now(),
        expires_at=_as_utc(row.expires_at) or _utc_now(),
        task_id=row.task_id,
        network_element_type=row.network_element_type,
        source_rule_code=row.source_rule_code,
    )


def _lock_expired(row: TaskKpiPointGenerationLock, now: datetime) -> bool:
    expires = _as_utc(row.expires_at)
    return expires is None or expires <= now


def acquire_scope_lock(
    task_id: str,
    network_element_type: str,
    source_rule_code: str,
    *,
    owner_token: str | None = None,
    ttl: timedelta = KPI_POINT_LOCK_TTL,
    session: Session | None = None,
    now: datetime | None = None,
) -> ScopeLock:
    """CAS 获取 scope 发布锁；未过期被他人持有抛 ``scope_lock_busy``，过期可抢占。"""
    scope = scope_key(task_id, network_element_type, source_rule_code)
    token = owner_token or uuid.uuid4().hex
    ts = _as_utc(now) or _utc_now()
    expires = ts + ttl
    with _session_scope(session) as db:
        row = db.get(TaskKpiPointGenerationLock, scope)
        if row is None:
            row = TaskKpiPointGenerationLock(
                scope_key=scope,
                owner_token=token,
                acquired_at=ts,
                heartbeat_at=ts,
                expires_at=expires,
                task_id=task_id,
                network_element_type=network_element_type,
                source_rule_code=source_rule_code,
            )
            db.add(row)
            db.commit()
            return _lock_from_row(row)
        if row.owner_token == token:
            # 同一发布者重复获取等价于续约。
            row.heartbeat_at = ts
            row.expires_at = expires
            db.commit()
            return _lock_from_row(row)
        if _lock_expired(row, ts):
            # TTL 过期：抢占。
            row.owner_token = token
            row.acquired_at = ts
            row.heartbeat_at = ts
            row.expires_at = expires
            db.commit()
            return _lock_from_row(row)
        raise KpiPointPublishError("scope_lock_busy", "scope 发布锁被其他进程持有")


def heartbeat_scope_lock(
    scope: str,
    owner_token: str,
    *,
    ttl: timedelta = KPI_POINT_LOCK_TTL,
    session: Session | None = None,
    now: datetime | None = None,
) -> ScopeLock | None:
    """续约发布锁；锁不存在或 owner 不匹配返回 None（丢失锁）。"""
    ts = _as_utc(now) or _utc_now()
    with _session_scope(session) as db:
        row = db.get(TaskKpiPointGenerationLock, scope)
        if row is None or row.owner_token != owner_token:
            return None
        row.heartbeat_at = ts
        row.expires_at = ts + ttl
        db.commit()
        return _lock_from_row(row)


def release_scope_lock(
    scope: str,
    owner_token: str,
    *,
    session: Session | None = None,
) -> bool:
    """释放发布锁；仅 owner 匹配时删除，返回是否实际释放。"""
    with _session_scope(session) as db:
        row = db.get(TaskKpiPointGenerationLock, scope)
        if row is None or row.owner_token != owner_token:
            return False
        db.delete(row)
        db.commit()
        return True


# ---------------------------------------------------------------------------
# TaskKpiPointReadLease
# ---------------------------------------------------------------------------


def _lease_from_row(row: TaskKpiPointReadLease) -> ReadLease:
    return ReadLease(
        lease_id=row.lease_id,
        generation_id=row.generation_id,
        task_id=row.task_id,
        owner_token=row.owner_token,
        acquired_at=_as_utc(row.acquired_at) or _utc_now(),
        heartbeat_at=_as_utc(row.heartbeat_at) or _utc_now(),
        expires_at=_as_utc(row.expires_at) or _utc_now(),
    )


def acquire_read_lease(
    generation_id: str,
    task_id: str,
    *,
    owner_token: str | None = None,
    ttl: timedelta = KPI_POINT_LEASE_TTL,
    session: Session | None = None,
    now: datetime | None = None,
) -> ReadLease:
    """为证据读取插入租约；lease 活跃期间清理器不得删除该 generation 文件。"""
    ts = _as_utc(now) or _utc_now()
    token = owner_token or uuid.uuid4().hex
    with _session_scope(session) as db:
        row = TaskKpiPointReadLease(
            lease_id=uuid.uuid4().hex,
            generation_id=generation_id,
            task_id=task_id,
            owner_token=token,
            acquired_at=ts,
            heartbeat_at=ts,
            expires_at=ts + ttl,
        )
        db.add(row)
        db.commit()
        return _lease_from_row(row)


def heartbeat_read_lease(
    lease_id: str,
    owner_token: str,
    *,
    ttl: timedelta = KPI_POINT_LEASE_TTL,
    session: Session | None = None,
    now: datetime | None = None,
) -> ReadLease | None:
    """续约读租约；租约不存在或 owner 不匹配返回 None。"""
    ts = _as_utc(now) or _utc_now()
    with _session_scope(session) as db:
        row = db.get(TaskKpiPointReadLease, lease_id)
        if row is None or row.owner_token != owner_token:
            return None
        row.heartbeat_at = ts
        row.expires_at = ts + ttl
        db.commit()
        return _lease_from_row(row)


def release_read_lease(
    lease_id: str,
    owner_token: str,
    *,
    session: Session | None = None,
) -> bool:
    """释放读租约；仅 owner 匹配时删除，返回是否实际释放。"""
    with _session_scope(session) as db:
        row = db.get(TaskKpiPointReadLease, lease_id)
        if row is None or row.owner_token != owner_token:
            return False
        db.delete(row)
        db.commit()
        return True


def lease_expired(lease: ReadLease | Mapping[str, Any], *, now: datetime | None = None) -> bool:
    """过期判定；无时间戳视为已过期。"""
    if isinstance(lease, ReadLease):
        expires = lease.expires_at
    else:
        expires = lease.get("expires_at")
    expires_utc = _as_utc(expires)
    if expires_utc is None:
        return True
    return expires_utc <= (now or _utc_now())


# ---------------------------------------------------------------------------
# TaskDataPurgeJob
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
            raise KpiPointPublishError("purge_job_not_found", "清理任务不存在")
        if row.status != "running":
            raise KpiPointPublishError("purge_job_not_claimed", "清理任务必须先 claim")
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
        except KpiPointPublishError as exc:
            row.status = _PURGE_TERMINAL_FAILED
            row.error_code = exc.code
            row.next_retry_at = ts + KPI_POINT_PURGE_RETRY_DELAY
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
            row.next_retry_at = ts + KPI_POINT_PURGE_RETRY_DELAY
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
# staging 目录与崩溃恢复
# ---------------------------------------------------------------------------


def staging_dir_path(task_root: Path, generation_id: str) -> Path:
    """staging 目录固定为 ``kpi/points/.tmp-<generation_id>``，命名确定性、不枚举。"""
    return Path(task_root) / "kpi" / "points" / f"{KPI_POINT_STAGING_PREFIX}{generation_id}"


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        raise KpiPointPublishError("staging_fsync_failed", "staging 目录 fsync 失败") from exc
    try:
        os.fsync(fd)
    except OSError as exc:
        raise KpiPointPublishError("staging_fsync_failed", "staging 目录 fsync 失败") from exc
    finally:
        os.close(fd)


def create_staging_dir(task_root: Path, generation_id: str) -> Path:
    """创建唯一 staging 目录；已存在则失败，避免覆盖未清理现场。"""
    path = staging_dir_path(task_root, generation_id)
    if path.exists():
        raise KpiPointPublishError("staging_exists", "staging 目录已存在")
    try:
        path.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise KpiPointPublishError("staging_exists", "staging 目录已存在") from exc
    return path


def publish_staging_dir(task_root: Path, generation_id: str) -> Path:
    """fsync staging 目录后原子 rename 为最终 generation 目录；最终目录不可就地修改。"""
    staging = staging_dir_path(task_root, generation_id)
    final = Path(task_root) / "kpi" / "points" / generation_id
    if not staging.exists():
        raise KpiPointPublishError("staging_missing", "staging 目录不存在")
    if final.exists():
        raise KpiPointPublishError("staging_target_exists", "最终 generation 目录已存在")
    try:
        _fsync_dir(staging)
        os.replace(staging, final)
        _fsync_dir(final.parent)
    except OSError as exc:
        raise KpiPointPublishError("staging_rename_failed", "staging 原子 rename 失败") from exc
    return final


def remove_staging_dir(task_root: Path, generation_id: str) -> bool:
    """删除已知 generation 的 staging 目录；目录不存在幂等返回 False。"""
    staging = staging_dir_path(task_root, generation_id)
    if not staging.exists():
        return False
    shutil.rmtree(staging)
    return True


def cleanup_generation_files(
    generation_id: str,
    *,
    root: Path | None = None,
    session: Session | None = None,
    now: datetime | None = None,
) -> CleanupResult:
    """清理单个非 active generation 的文件。

    - 未过期 lease：返回 ``blocked``，不创建清理任务。
    - active 或不存在：返回 ``skipped``，绝不触碰。
    - 可清理：幂等入队 + 执行 purge，成功后把 generation 标记 ``cleaned``。
    只删除 manifest/文件索引中列出的相对路径与已知 staging 路径，不扫描目录。
    """
    ts = _as_utc(now) or _utc_now()
    with _session_scope(session) as db:
        gen = db.get(TaskKpiPointGeneration, generation_id)
        if gen is None:
            return CleanupResult(generation_id, "skipped", "generation_not_found")
        if gen.status == "active":
            return CleanupResult(generation_id, "skipped", "active_generation")
        leases = db.scalars(
            select(TaskKpiPointReadLease).where(TaskKpiPointReadLease.generation_id == generation_id)
        ).all()
        if any(not lease_expired(_lease_from_row(lease), now=ts) for lease in leases):
            return CleanupResult(generation_id, "blocked", "lease_active")

        files = db.scalars(select(TaskKpiPointFile).where(TaskKpiPointFile.generation_id == generation_id)).all()
        rel_paths = [gen.manifest_path]
        rel_paths.extend(file_row.relative_path for file_row in files)
        if gen.status in _STALE_PUBLISH_STATUSES:
            rel_paths.append(f"kpi/points/{KPI_POINT_STAGING_PREFIX}{generation_id}")

        scope = scope_key(gen.task_id, gen.network_element_type, gen.source_rule_code)
        job = enqueue_purge_job(
            gen.task_id,
            job_kind="generation_cleanup",
            paths=rel_paths,
            scope_key=scope,
            request_fingerprint=f"gen:{generation_id}",
            session=db,
            now=ts,
        )
        claimed = claim_purge_job(job.job_id, session=db, now=ts)
        if claimed is None:
            return CleanupResult(generation_id, "blocked", "purge_job_busy", job_id=job.job_id)
        result = run_purge_job(job.job_id, root=root, session=db, now=ts)
        if result.status == _PURGE_TERMINAL_SUCCESS:
            gen.status = "cleaned"
            gen.cleaned_at = ts
            db.commit()
            return CleanupResult(generation_id, "cleaned", "purged", job_id=job.job_id)
        return CleanupResult(generation_id, "failed", result.error_code or "purge_failed", job_id=job.job_id)


def recover_stale_generations(
    *,
    root: Path | None = None,
    session: Session | None = None,
    now: datetime | None = None,
) -> StaleRecoveryResult:
    """崩溃恢复：DB 驱动的 stale generation 清理，绝不扫描真实数据目录。

    - ``superseded``/``failed`` 始终可清理（仍受 lease 保护）。
    - ``building``/``validated`` 仅在其 scope 发布锁缺失或已过期时视为 stale；
      发布锁活跃说明发布者仍在工作，跳过。
    """
    ts = _as_utc(now) or _utc_now()
    cleaned: list[str] = []
    blocked: list[str] = []
    skipped: list[str] = []
    with _session_scope(session) as db:
        generations = db.scalars(
            select(TaskKpiPointGeneration)
            .where(TaskKpiPointGeneration.status.in_(_CLEANABLE_STATUSES | _STALE_PUBLISH_STATUSES))
            .order_by(TaskKpiPointGeneration.created_at, TaskKpiPointGeneration.generation_id)
        ).all()
        for gen in generations:
            if gen.status in _STALE_PUBLISH_STATUSES:
                lock_row = db.get(
                    TaskKpiPointGenerationLock,
                    scope_key(gen.task_id, gen.network_element_type, gen.source_rule_code),
                )
                if lock_row is not None and not _lock_expired(lock_row, ts):
                    skipped.append(gen.generation_id)
                    continue
            result = cleanup_generation_files(gen.generation_id, root=root, session=db, now=ts)
            if result.outcome == "cleaned":
                cleaned.append(gen.generation_id)
            elif result.outcome == "blocked":
                blocked.append(gen.generation_id)
            else:
                skipped.append(gen.generation_id)
    return StaleRecoveryResult(tuple(cleaned), tuple(blocked), tuple(skipped))
