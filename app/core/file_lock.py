"""跨平台非阻塞独占文件锁。

POSIX 使用 ``fcntl.flock``，Windows 使用 ``msvcrt.locking``。``fcntl`` 是
Unix 专用标准库模块，不能通过 pip 安装，因此平台差异必须在此处隔离。
"""

from __future__ import annotations

import errno
import os

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_BUSY_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EDEADLK})
_WINDOWS_LOCK_VIOLATION = 33


class FileLockBusyError(BlockingIOError):
    """文件锁已被其他进程持有。"""


def _raise_if_busy(exc: OSError) -> None:
    if exc.errno in _BUSY_ERRNOS or getattr(exc, "winerror", None) == _WINDOWS_LOCK_VIOLATION:
        raise FileLockBusyError(exc.errno or errno.EACCES, "file lock is busy") from None
    raise exc


def acquire_file_lock(fd: int) -> None:
    """以非阻塞方式锁定文件描述符的首字节。"""
    try:
        if os.name == "nt":
            # Windows 字节锁可以落在 EOF 之后，无需修改锁文件内容。
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        _raise_if_busy(exc)


def release_file_lock(fd: int) -> None:
    """释放由 :func:`acquire_file_lock` 获取的首字节锁。"""
    if os.name == "nt":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
