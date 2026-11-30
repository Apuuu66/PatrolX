"""KPI v7 任务结果文件锁。

锁文件固定为 ``output/<task_id>/.kpi-result.lock``，位于 ``kpi/`` 清理边界之外。
summary/metrics/evidence 读取使用共享锁；publish、generation GC 与 KPI purge 使用
独占锁。锁文件在任务存续期间不得 unlink、rename 或 replace。

POSIX 使用 ``fcntl.flock`` advisory lock，进程崩溃由操作系统释放。锁状态不能
通过文件是否存在、mtime 或 PID 文本推测；超时统一返回 ``kpi_result_busy``。
"""

from __future__ import annotations

import errno
import os
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":  # pragma: no cover - Windows 仅做降级支持
    import msvcrt
else:
    import fcntl

READER_TIMEOUT_SECONDS = 2.0
WRITER_TIMEOUT_SECONDS = 30.0
LOCK_FILE_NAME = ".kpi-result.lock"
_POLL_INTERVAL_SECONDS = 0.01


class KpiResultBusyError(RuntimeError):
    """任务结果锁在限定时间内不可用。"""

    code = "kpi_result_busy"

    def __init__(self, message: str = "KPI 结果正被其他进程使用") -> None:
        super().__init__(message)
        self.message = message


def lock_file_path(task_root: Path | str) -> Path:
    """返回任务结果锁的唯一稳定路径。"""

    return Path(task_root) / LOCK_FILE_NAME


def _open_lock_file(task_root: Path) -> int:
    task_root.mkdir(parents=True, exist_ok=True)
    path = lock_file_path(task_root)
    if path.is_symlink():
        raise KpiResultBusyError("KPI 结果锁文件不得是符号链接")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.EMLINK}:
            raise KpiResultBusyError("KPI 结果锁文件不得是符号链接") from exc
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise KpiResultBusyError("KPI 结果锁文件必须是普通文件")
    return fd


def _try_acquire(fd: int, *, exclusive: bool) -> bool:
    try:
        if os.name == "nt":  # pragma: no cover - Windows 仅做降级支持
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            return False
        raise
    return True


def _release(fd: int) -> None:
    if os.name == "nt":  # pragma: no cover - Windows 仅做降级支持
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def task_result_lock(
    task_root: Path | str,
    *,
    exclusive: bool,
    timeout: float | None = None,
) -> Iterator[None]:
    """获取任务结果锁；``exclusive=False`` 为共享读锁，``True`` 为独占写锁。

    读取默认最多等待 2 秒，写入默认最多等待 30 秒；超时抛出
    :class:`KpiResultBusyError`。锁文件只创建不删除。
    """

    wait = WRITER_TIMEOUT_SECONDS if exclusive else READER_TIMEOUT_SECONDS
    if timeout is not None:
        if timeout < 0:
            raise ValueError("timeout 不得为负数")
        wait = timeout
    fd = _open_lock_file(Path(task_root))
    deadline = time.monotonic() + wait
    try:
        while not _try_acquire(fd, exclusive=exclusive):
            if time.monotonic() >= deadline:
                raise KpiResultBusyError("获取 KPI 结果锁超时")
            time.sleep(_POLL_INTERVAL_SECONDS)
        try:
            yield
        finally:
            _release(fd)
    finally:
        os.close(fd)


def shared_task_lock(task_root: Path | str, *, timeout: float | None = None) -> Iterator[None]:
    """共享读锁上下文管理器。"""

    return task_result_lock(task_root, exclusive=False, timeout=timeout)


def exclusive_task_lock(task_root: Path | str, *, timeout: float | None = None) -> Iterator[None]:
    """独占写锁上下文管理器。"""

    return task_result_lock(task_root, exclusive=True, timeout=timeout)


__all__ = [
    "LOCK_FILE_NAME",
    "READER_TIMEOUT_SECONDS",
    "WRITER_TIMEOUT_SECONDS",
    "KpiResultBusyError",
    "exclusive_task_lock",
    "lock_file_path",
    "shared_task_lock",
    "task_result_lock",
]
