"""仓库外进程级独占运行锁。

T003A 约定：

- 锁文件必须位于仓库外；
- 获取必须非阻塞且 fail-closed，第二个实例立即失败；
- 父进程持锁，通过环境变量向子进程传递令牌与文件描述符；
- 子进程只校验并复用继承的锁，禁止重新建锁形成自锁。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType

from app.core.file_lock import FileLockBusyError, acquire_file_lock, release_file_lock

RUN_LOCK_FD_ENV = "PATROLX_RUN_LOCK_FD"
RUN_LOCK_TOKEN_ENV = "PATROLX_RUN_LOCK_TOKEN"
RUN_LOCK_PATH_ENV = "PATROLX_RUN_LOCK_PATH"
RUN_LOCK_DIR_ENV = "PATROLX_RUN_LOCK_DIR"

_TOKEN_PATTERN = re.compile(r"[0-9a-f]{64}")
_LOCK_FILE_MAX_BYTES = 64 * 1024


class RunLockError(RuntimeError):
    """运行锁配置、获取或继承校验失败。"""


class RunLockBusyError(RunLockError):
    """运行锁已被其他进程持有。"""


@dataclass
class RunLockHandle:
    """已获取或已继承的运行锁句柄。"""

    fd: int
    token: str
    path: Path
    inherited: bool = False
    _released: bool = field(default=False, repr=False, compare=False)

    def env(self) -> dict[str, str]:
        """返回应写入子进程环境的令牌、FD 与锁路径。"""
        return {
            RUN_LOCK_FD_ENV: str(self.fd),
            RUN_LOCK_TOKEN_ENV: self.token,
            RUN_LOCK_PATH_ENV: str(self.path),
        }

    def __enter__(self) -> RunLockHandle:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()

    def release(self) -> None:
        """释放自持锁；继承句柄不得释放父进程锁。"""
        if self.inherited or self._released:
            return
        self._released = True
        try:
            release_file_lock(self.fd)
        finally:
            os.close(self.fd)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _user_key() -> str:
    getuid = getattr(os, "getuid", None)
    if getuid is not None:
        return str(getuid())
    return "user"


def _default_lock_dir() -> Path:
    return Path(tempfile.gettempdir()) / f"patrolx-run-{_user_key()}"


def _validate_lock_path(path: Path, root: Path) -> None:
    resolved = path.resolve()
    root_resolved = root.resolve()
    if resolved == root_resolved or root_resolved in resolved.parents:
        raise RunLockError(f"运行锁必须位于仓库外: {resolved}")
    if resolved == root_resolved / "requirements-lock.txt":
        raise RunLockError("运行锁不得复用依赖安装锁 requirements-lock.txt")


def run_lock_path(root: Path | None = None) -> Path:
    """计算仓库外运行锁路径；同一仓库路径稳定复用同一把锁。"""
    root_path = Path(root).resolve() if root is not None else _repo_root()
    override = os.environ.get(RUN_LOCK_DIR_ENV, "").strip()
    base = Path(override).expanduser() if override else _default_lock_dir()
    repo_key = hashlib.sha256(str(root_path).encode("utf-8")).hexdigest()[:16]
    path = base / f"run-{repo_key}.lock"
    _validate_lock_path(path, root_path)
    return path


def _read_fd_content(fd: int) -> bytes:
    if hasattr(os, "pread"):
        chunks: list[bytes] = []
        offset = 0
        while True:
            chunk = os.pread(fd, 4096, offset)
            if not chunk:
                break
            chunks.append(chunk)
            offset += len(chunk)
            if offset > _LOCK_FILE_MAX_BYTES:
                raise RunLockError("运行锁文件过大")
        return b"".join(chunks)

    os.lseek(fd, 0, os.SEEK_SET)
    data = b""
    while True:
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        data += chunk
        if len(data) > _LOCK_FILE_MAX_BYTES:
            raise RunLockError("运行锁文件过大")
    os.lseek(fd, 0, os.SEEK_SET)
    return data


def _token_from_content(data: bytes) -> str:
    try:
        payload = json.loads(data.decode("utf-8"))
        token = str(payload["token"])
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RunLockError("运行锁文件内容无效") from exc
    if not _TOKEN_PATTERN.fullmatch(token):
        raise RunLockError("运行锁令牌格式无效")
    return token


def _write_token(fd: int, token: str, path: Path) -> None:
    payload = json.dumps({"token": token, "pid": os.getpid(), "path": str(path)}, ensure_ascii=False) + "\n"
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, payload.encode("utf-8"))
        os.fsync(fd)
        os.lseek(fd, 0, os.SEEK_SET)
    except OSError as exc:
        raise RunLockError(f"运行锁写入失败: {exc}") from exc


def acquire_run_lock(root: Path | None = None) -> RunLockHandle:
    """以非阻塞方式获取运行锁；任何失败都立即抛出。"""
    path = run_lock_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise RunLockError(f"无法打开运行锁文件: {exc}") from exc

    try:
        os.set_inheritable(fd, True)
    except OSError as exc:
        os.close(fd)
        raise RunLockError(f"运行锁 FD 继承设置失败: {exc}") from exc
    token = secrets.token_hex(32)
    try:
        acquire_file_lock(fd)
    except FileLockBusyError as exc:
        os.close(fd)
        raise RunLockBusyError(f"运行锁已被其他进程持有: {path}") from exc
    except OSError as exc:
        os.close(fd)
        raise RunLockError(f"运行锁加锁失败: {exc}") from exc

    try:
        _write_token(fd, token, path)
    except RunLockError:
        release_file_lock(fd)
        os.close(fd)
        raise
    return RunLockHandle(fd=fd, token=token, path=path, inherited=False)


def _inherited_env_values() -> tuple[str, str, str]:
    return (
        os.environ.get(RUN_LOCK_FD_ENV, "").strip(),
        os.environ.get(RUN_LOCK_TOKEN_ENV, "").strip(),
        os.environ.get(RUN_LOCK_PATH_ENV, "").strip(),
    )


def _has_inherited_env() -> bool:
    values = _inherited_env_values()
    if all(values):
        return True
    if any(values):
        raise RunLockError("运行锁继承环境不完整")
    return False


def validate_inherited_run_lock(root: Path | None = None) -> RunLockHandle:
    """校验父进程继承的令牌与 FD；任何不一致都 fail-closed。"""
    fd_raw, token, path_raw = _inherited_env_values()
    if not fd_raw or not token or not path_raw:
        raise RunLockError("缺少继承的运行锁令牌/FD")
    if not fd_raw.isdigit():
        raise RunLockError("继承的运行锁 FD 无效")
    if not _TOKEN_PATTERN.fullmatch(token):
        raise RunLockError("继承的运行锁令牌格式无效")

    fd = int(fd_raw)
    expected_path = run_lock_path(root)
    try:
        inherited_path = Path(path_raw).resolve()
    except OSError as exc:
        raise RunLockError("继承的运行锁路径无效") from exc
    expected_resolved = expected_path.resolve()
    if inherited_path != expected_resolved:
        raise RunLockError(f"继承的运行锁路径不匹配: {inherited_path} != {expected_resolved}")

    try:
        fd_stat = os.fstat(fd)
    except OSError as exc:
        raise RunLockError("继承的运行锁 FD 无效") from exc
    if not stat.S_ISREG(fd_stat.st_mode):
        raise RunLockError("继承的运行锁 FD 不是普通文件")

    try:
        check_fd = os.open(expected_path, os.O_RDWR)
    except OSError as exc:
        raise RunLockError("无法打开继承的运行锁文件") from exc
    try:
        check_stat = os.fstat(check_fd)
        if (fd_stat.st_dev, fd_stat.st_ino) != (check_stat.st_dev, check_stat.st_ino):
            raise RunLockError("继承的运行锁 FD 与路径不一致")
        try:
            acquire_file_lock(check_fd)
        except FileLockBusyError:
            pass
        except OSError as exc:
            raise RunLockError("无法确认运行锁持有状态") from exc
        else:
            try:
                release_file_lock(check_fd)
            except OSError:
                pass
            raise RunLockError("继承的运行锁 FD 未持有运行锁")
    finally:
        os.close(check_fd)

    try:
        file_token = _token_from_content(_read_fd_content(fd))
    except OSError as exc:
        raise RunLockError("读取继承的运行锁令牌失败") from exc
    if not hmac.compare_digest(file_token, token):
        raise RunLockError("继承的运行锁令牌不匹配")
    return RunLockHandle(fd=fd, token=token, path=expected_path, inherited=True)


@contextmanager
def _exported_env(handle: RunLockHandle) -> Iterator[None]:
    keys = (RUN_LOCK_FD_ENV, RUN_LOCK_TOKEN_ENV, RUN_LOCK_PATH_ENV)
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(handle.env())
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextmanager
def run_lock(root: Path | None = None, *, export_env: bool = True) -> Iterator[RunLockHandle]:
    """获取运行锁；存在继承环境时只校验并复用，绝不重新建锁。"""
    if _has_inherited_env():
        handle = validate_inherited_run_lock(root)
        if export_env:
            with _exported_env(handle):
                yield handle
        else:
            yield handle
        return

    handle = acquire_run_lock(root)
    try:
        if export_env:
            with _exported_env(handle):
                yield handle
        else:
            yield handle
    finally:
        handle.release()
