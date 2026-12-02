"""KPI v7 性能探针。

探针只观察带合成标记的目录，记录范围外 CSV 的 open/stat/hash/read、首屏
evidence 读取以及单个 CSV 的完整解析次数。任何计数缺失、事件日志不可读或
观测补丁未生效都必须 fail-closed，不能降级为“未发现问题”。

本模块只用于测试和性能门禁，禁止指向真实数据包。
"""

from __future__ import annotations

import atexit
import builtins
import csv
import hashlib
import io
import json
import os
import stat as stat_module
import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

PROBE_ENV_VAR = "PATROLX_KPI_V7_PROBE_CONFIG"
MARKER_NAME = ".patrolx-synthetic-fixture.json"
SCHEMA_VERSION = 1
_PROBE_NAME = "kpi_v7"
_BYTES_CACHE_LIMIT = 4096

COUNTER_NAMES: tuple[str, ...] = (
    "out_of_scope_csv_open",
    "out_of_scope_csv_stat",
    "out_of_scope_csv_hash",
    "out_of_scope_csv_read",
    "selected_csv_open",
    "selected_csv_stat",
    "selected_csv_hash",
    "selected_csv_read",
    "first_screen_evidence_open",
    "first_screen_evidence_stat",
    "first_screen_evidence_hash",
    "first_screen_evidence_read",
    "first_screen_manifest_reads",
    "first_screen_config_reads",
    "first_screen_csv_reads",
    "first_screen_evidence_reads",
    "csv_full_parse_max",
)

_COUNTER_GROUPS: dict[str, tuple[str, ...]] = {
    "open": (
        "out_of_scope_csv_open",
        "selected_csv_open",
        "first_screen_evidence_open",
    ),
    "stat": (
        "out_of_scope_csv_stat",
        "selected_csv_stat",
        "first_screen_evidence_stat",
    ),
    "hash": (
        "out_of_scope_csv_hash",
        "selected_csv_hash",
        "first_screen_evidence_hash",
    ),
    "read": (
        "out_of_scope_csv_read",
        "selected_csv_read",
        "first_screen_evidence_read",
        "first_screen_evidence_reads",
        "first_screen_manifest_reads",
        "first_screen_config_reads",
        "first_screen_csv_reads",
    ),
    "csv": ("csv_full_parse_max",),
}

_PATCH_GROUPS: tuple[str, ...] = ("open", "stat", "hash", "read", "csv")
_RAW_POINT_SUFFIXES = {".parquet", ".arrow", ".feather", ".pq", ".orc", ".avro"}
_HASH_CONSTRUCTOR_NAMES: tuple[str, ...] = (
    "md5",
    "sha1",
    "sha224",
    "sha256",
    "sha384",
    "sha512",
    "sha3_224",
    "sha3_256",
    "sha3_384",
    "sha3_512",
    "shake_128",
    "shake_256",
    "blake2b",
    "blake2s",
)


class ProbeError(RuntimeError):
    """探针错误基类；``code`` 是机器可读错误码，``detail`` 是诊断上下文。"""

    def __init__(self, code: str, message: str, detail: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail: dict[str, object] = detail or {}


class ProbeObservationError(ProbeError):
    """计数缺失、事件不可读或观测补丁失效；必须 fail-closed。"""


class ProbeViolation(ProbeError):
    """已经观测到违规访问。"""


class SyntheticFixtureError(ProbeError):
    """目标目录不是可确认的合成数据现场。"""


@dataclass(frozen=True)
class _PathInfo:
    rel: str
    kind: str
    phase: str | None = None


@dataclass(frozen=True)
class SyntheticKpiV7Site:
    """可重复生成的 KPI v7 合成现场描述。"""

    data_dir: Path
    selected_rel: str
    container_rel: str
    out_of_scope_rel: str
    evidence_rel: str
    manifest_rel: str
    config_rel: str

    @property
    def selected_path(self) -> Path:
        return self.data_dir / self.selected_rel

    @property
    def container_path(self) -> Path:
        return self.data_dir / self.container_rel

    @property
    def out_of_scope_path(self) -> Path:
        return self.data_dir / self.out_of_scope_rel

    @property
    def evidence_path(self) -> Path:
        return self.data_dir / self.evidence_rel

    @property
    def manifest_path(self) -> Path:
        return self.data_dir / self.manifest_rel

    @property
    def config_path(self) -> Path:
        return self.data_dir / self.config_rel

    def make_probe(self, **overrides: object) -> KpiV7Probe:
        kwargs: dict[str, object] = {
            "data_dir": self.data_dir,
            "selected_csv_paths": {self.selected_rel},
            "run_id": "kpi_v7-site",
        }
        kwargs.update(overrides)
        return KpiV7Probe(**kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 原始入口与进程级状态
# ---------------------------------------------------------------------------

_ORIGINAL_BUILTINS_OPEN = builtins.open
_ORIGINAL_IO_OPEN = io.open
_ORIGINAL_OPEN = _ORIGINAL_BUILTINS_OPEN
_ORIGINAL_OS_OPEN = os.open
_ORIGINAL_OS_CLOSE = os.close
_ORIGINAL_OS_WRITE = os.write
_ORIGINAL_OS_STAT = os.stat
_ORIGINAL_OS_LSTAT = os.lstat
_ORIGINAL_OS_FSTAT = os.fstat
_ORIGINAL_OS_READ = os.read
_ORIGINAL_OS_PREAD = os.pread
_ORIGINAL_OS_PREADV = getattr(os, "preadv", None)
_ORIGINAL_OS_READV = getattr(os, "readv", None)
_ORIGINAL_CSV_READER = csv.reader
_ORIGINAL_HASHLIB_NEW = hashlib.new
_ORIGINAL_FILE_DIGEST = hashlib.file_digest
_ORIGINAL_HASH_CONSTRUCTORS: dict[str, Any] = {name: getattr(hashlib, name) for name in _HASH_CONSTRUCTOR_NAMES}

_STATE = threading.local()
_PROBE_STACK: list[KpiV7Probe] = []
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PROBE: KpiV7Probe | None = None


def _guard_active() -> bool:
    return bool(getattr(_STATE, "guard", False))


@contextmanager
def _internal_guard() -> Iterator[None]:
    """标记探针自身 I/O，避免把 marker、事件日志和枚举操作计入业务访问。"""

    previous = getattr(_STATE, "guard", False)
    _STATE.guard = True
    try:
        yield
    finally:
        _STATE.guard = previous


def _hash_suppressed() -> bool:
    return bool(getattr(_STATE, "hash_suppressed", False))


@contextmanager
def _suppress_hash() -> Iterator[None]:
    previous = getattr(_STATE, "hash_suppressed", False)
    _STATE.hash_suppressed = True
    try:
        yield
    finally:
        _STATE.hash_suppressed = previous


def _current_probe() -> KpiV7Probe | None:
    return _PROBE_STACK[-1] if _PROBE_STACK else None


# ---------------------------------------------------------------------------
# 文件代理
# ---------------------------------------------------------------------------


class _ProbeFile:
    """包装 open() 返回的文件对象，记录 read/readline/readinto/迭代。"""

    def __init__(self, stream: Any, info: _PathInfo, probe: KpiV7Probe) -> None:
        self._stream = stream
        self._info = info
        self._probe = probe
        self._fd: int | None = None
        try:
            fd = stream.fileno()
        except (OSError, ValueError, AttributeError):
            fd = None
        if isinstance(fd, int):
            self._fd = fd
            probe._register_fd(fd, info)

    def read(self, *args: object, **kwargs: object) -> object:
        result = self._stream.read(*args, **kwargs)
        self._probe._record_read(self._info, result)
        return result

    def readline(self, *args: object, **kwargs: object) -> object:
        result = self._stream.readline(*args, **kwargs)
        self._probe._record_read(self._info, result)
        return result

    def readlines(self, *args: object, **kwargs: object) -> object:
        result = self._stream.readlines(*args, **kwargs)
        self._probe._record_read(self._info, result)
        return result

    def readinto(self, buffer: Any) -> int:
        size = self._stream.readinto(buffer)
        if size:
            self._probe._record_read(self._info, buffer)
        else:
            self._probe._record_read(self._info, None)
        return size

    def readinto1(self, buffer: Any) -> int:
        size = self._stream.readinto1(buffer)
        if size:
            self._probe._record_read(self._info, buffer)
        else:
            self._probe._record_read(self._info, None)
        return size

    def read1(self, *args: object, **kwargs: object) -> object:
        result = self._stream.read1(*args, **kwargs)
        self._probe._record_read(self._info, result)
        return result

    def __iter__(self) -> _ProbeFile:
        return self

    def __next__(self) -> object:
        result = next(self._stream)
        self._probe._record_read(self._info, result)
        return result

    def fileno(self) -> int:
        return self._stream.fileno()

    def close(self) -> None:
        try:
            self._stream.close()
        finally:
            self._probe._unregister_fd(self._fd)

    def __enter__(self) -> _ProbeFile:
        return self

    def __exit__(self, *_exc: object) -> bool:
        self.close()
        return False

    def __getattr__(self, name: str) -> object:
        if name in {"_stream", "_info", "_probe", "_fd"}:
            raise AttributeError(name)
        return getattr(self._stream, name)


class _CsvReaderProxy:
    """包装 csv.reader，在迭代自然耗尽时记录一次完整解析。"""

    def __init__(self, reader: Any, probe: KpiV7Probe, rel: str) -> None:
        self._reader = reader
        self._probe = probe
        self._rel = rel
        self._completed = False

    def __iter__(self) -> _CsvReaderProxy:
        return self

    def __next__(self) -> object:
        try:
            return next(self._reader)
        except StopIteration:
            if not self._completed:
                self._completed = True
                self._probe._record_full_parse(self._rel)
            raise

    @property
    def line_num(self) -> int:
        return int(self._reader.line_num)

    @property
    def dialect(self) -> object:
        return self._reader.dialect

    def __getattr__(self, name: str) -> object:
        if name in {"_reader", "_probe", "_rel", "_completed"}:
            raise AttributeError(name)
        return getattr(self._reader, name)


class _DigestProxy:
    """包装 hashlib digest，按 bytes 身份把 update 归因到被读取的文件。"""

    def __init__(self, digest: Any, probe: KpiV7Probe) -> None:
        self._digest = digest
        self._probe = probe

    def update(self, data: object) -> None:
        if not _hash_suppressed() and isinstance(data, bytes | bytearray | memoryview):
            self._probe._record_hash_for_bytes(data)
        self._digest.update(data)

    def hexdigest(self, *args: object, **kwargs: object) -> str:
        return self._digest.hexdigest(*args, **kwargs)

    def digest(self, *args: object, **kwargs: object) -> bytes:
        return self._digest.digest(*args, **kwargs)

    def copy(self) -> _DigestProxy:
        return _DigestProxy(self._digest.copy(), self._probe)

    def __getattr__(self, name: str) -> object:
        if name in {"_digest", "_probe"}:
            raise AttributeError(name)
        return getattr(self._digest, name)


# ---------------------------------------------------------------------------
# 补丁入口
# ---------------------------------------------------------------------------


def _patched_open(
    file: object,
    mode: str = "r",
    buffering: int = -1,
    encoding: str | None = None,
    errors: str | None = None,
    newline: str | None = None,
    closefd: bool = True,
    opener: object | None = None,
) -> object:
    probe = _current_probe()
    if _guard_active() or probe is None:
        return _ORIGINAL_BUILTINS_OPEN(file, mode, buffering, encoding, errors, newline, closefd, opener)
    info = probe._classify_path_arg(file)
    if info is not None:
        probe._record_open(info)
    stream = _ORIGINAL_BUILTINS_OPEN(file, mode, buffering, encoding, errors, newline, closefd, opener)
    if info is not None:
        return _ProbeFile(stream, info, probe)
    return stream


def _patched_os_open(path: object, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
    probe = _current_probe()
    if _guard_active() or probe is None or dir_fd is not None:
        return _ORIGINAL_OS_OPEN(path, flags, mode, dir_fd=dir_fd)
    info = probe._classify_path_arg(path)
    if info is not None:
        probe._record_open(info)
    fd = _ORIGINAL_OS_OPEN(path, flags, mode)
    if info is not None:
        probe._register_fd(fd, info)
    return fd


def _patched_os_close(fd: int) -> None:
    probe = _current_probe()
    if probe is not None and not _guard_active():
        probe._unregister_fd(fd)
    _ORIGINAL_OS_CLOSE(fd)


def _patched_os_stat(path: object, *args: object, **kwargs: object) -> object:
    probe = _current_probe()
    dir_fd = kwargs.get("dir_fd")
    if _guard_active() or probe is None or dir_fd is not None:
        return _ORIGINAL_OS_STAT(path, *args, **kwargs)
    info = probe._classify_path_arg(path)
    if info is not None:
        probe._record_stat(info)
    return _ORIGINAL_OS_STAT(path, *args, **kwargs)


def _patched_os_lstat(path: object, *args: object, **kwargs: object) -> object:
    probe = _current_probe()
    dir_fd = kwargs.get("dir_fd")
    if _guard_active() or probe is None or dir_fd is not None:
        return _ORIGINAL_OS_LSTAT(path, *args, **kwargs)
    info = probe._classify_path_arg(path)
    if info is not None:
        probe._record_stat(info)
    return _ORIGINAL_OS_LSTAT(path, *args, **kwargs)


def _patched_os_fstat(fd: int, *args: object, **kwargs: object) -> object:
    probe = _current_probe()
    if _guard_active() or probe is None:
        return _ORIGINAL_OS_FSTAT(fd, *args, **kwargs)
    info = probe._classify_path_arg(fd)
    if info is not None:
        probe._record_stat(info)
    return _ORIGINAL_OS_FSTAT(fd, *args, **kwargs)


def _patched_os_read(fd: int, size: int) -> bytes:
    probe = _current_probe()
    if _guard_active() or probe is None:
        return _ORIGINAL_OS_READ(fd, size)
    info = probe._classify_path_arg(fd)
    result = _ORIGINAL_OS_READ(fd, size)
    if info is not None:
        probe._record_read(info, result)
    return result


def _patched_os_pread(fd: int, size: int, offset: int) -> bytes:
    probe = _current_probe()
    if _guard_active() or probe is None:
        return _ORIGINAL_OS_PREAD(fd, size, offset)
    info = probe._classify_path_arg(fd)
    result = _ORIGINAL_OS_PREAD(fd, size, offset)
    if info is not None:
        probe._record_read(info, result)
    return result


def _patched_os_preadv(fd: int, buffers: object, offset: int, *args: object, **kwargs: object) -> int:
    probe = _current_probe()
    if _guard_active() or probe is None or _ORIGINAL_OS_PREADV is None:
        if _ORIGINAL_OS_PREADV is None:
            raise OSError("os.preadv is unavailable")
        return _ORIGINAL_OS_PREADV(fd, buffers, offset, *args, **kwargs)
    info = probe._classify_path_arg(fd)
    result = _ORIGINAL_OS_PREADV(fd, buffers, offset, *args, **kwargs)
    if info is not None:
        probe._record_read(info, None)
        probe._register_buffers(buffers, info)
    return result


def _patched_os_readv(fd: int, buffers: object, *args: object, **kwargs: object) -> int:
    probe = _current_probe()
    if _guard_active() or probe is None or _ORIGINAL_OS_READV is None:
        if _ORIGINAL_OS_READV is None:
            raise OSError("os.readv is unavailable")
        return _ORIGINAL_OS_READV(fd, buffers, *args, **kwargs)
    info = probe._classify_path_arg(fd)
    result = _ORIGINAL_OS_READV(fd, buffers, *args, **kwargs)
    if info is not None:
        probe._record_read(info, None)
        probe._register_buffers(buffers, info)
    return result


def _patched_csv_reader(csvfile: object, *args: object, **kwargs: object) -> object:
    reader = _ORIGINAL_CSV_READER(csvfile, *args, **kwargs)
    probe = _current_probe()
    if _guard_active() or probe is None:
        return reader
    info = probe._info_for_fileobj(csvfile)
    if info is None or not info.rel.lower().endswith(".csv"):
        return reader
    return _CsvReaderProxy(reader, probe, info.rel)


def _make_hash_constructor(name: str) -> Any:
    original = _ORIGINAL_HASH_CONSTRUCTORS[name]

    def constructor(data: object = b"", **kwargs: object) -> object:
        probe = _current_probe()
        if _guard_active() or _hash_suppressed() or probe is None:
            return original(data, **kwargs)
        if isinstance(data, bytes | bytearray | memoryview):
            probe._record_hash_for_bytes(data)
        return _DigestProxy(original(data, **kwargs), probe)

    return constructor


def _patched_hashlib_new(name: str, data: object = b"", **kwargs: object) -> object:
    probe = _current_probe()
    if _guard_active() or _hash_suppressed() or probe is None:
        return _ORIGINAL_HASHLIB_NEW(name, data, **kwargs)
    if isinstance(data, bytes | bytearray | memoryview):
        probe._record_hash_for_bytes(data)
    return _DigestProxy(_ORIGINAL_HASHLIB_NEW(name, data, **kwargs), probe)


def _patched_file_digest(fileobj: object, digest: object, /, **kwargs: object) -> object:
    probe = _current_probe()
    if _guard_active() or _hash_suppressed() or probe is None:
        return _ORIGINAL_FILE_DIGEST(fileobj, digest, **kwargs)
    info = probe._info_for_fileobj(fileobj)
    if info is not None:
        probe._record_hash(info)
    with _suppress_hash():
        return _ORIGINAL_FILE_DIGEST(fileobj, digest, **kwargs)


# ---------------------------------------------------------------------------
# 探针
# ---------------------------------------------------------------------------


class KpiV7Probe:
    """KPI v7 读取边界探针。"""

    _probe_name = "kpi_v7"
    _counter_names = COUNTER_NAMES

    def __init__(
        self,
        data_dir: Path | str,
        selected_csv_paths: Iterable[str | os.PathLike[str]] = (),
        event_log_path: Path | str | None = None,
        run_id: str = "kpi_v7",
        probe_id: str = "kpi_v7",
        expected_marker_kind: str = "kpi_v7",
        marker_search_depth: int = 8,
    ) -> None:
        self._data_dir = os.path.realpath(os.path.abspath(os.fspath(data_dir)))
        self._selected_rels = self._normalize_selected_paths(selected_csv_paths)
        self._event_log_path = os.path.abspath(os.fspath(event_log_path)) if event_log_path is not None else None
        self._run_id = str(run_id)
        self._probe_id = str(probe_id)
        self._expected_marker_kind = expected_marker_kind
        self._marker_search_depth = max(0, int(marker_search_depth))
        self._lock = threading.RLock()
        self._events: list[dict[str, object]] = []
        self._owner_pid = os.getpid()
        self._instance_id = uuid.uuid4().hex
        self._event_seq = 0
        self._counters: dict[str, int] = {}
        self._first_screen_active = False
        self._first_screen_evidence_paths: set[str] = set()
        self._scope_phase_name: str | None = None
        self._full_parse_counts: dict[str, int] = {}
        self._fd_paths: dict[int, _PathInfo] = {}
        self._bytes_cache: OrderedDict[int, tuple[object, _PathInfo]] = OrderedDict()
        self._hash_seen: OrderedDict[int, _PathInfo] = OrderedDict()
        self._started = False
        self._ever_started = False
        self._ever_stopped = False
        self._ever_patched = False
        self._patch_status: dict[str, bool] = {group: False for group in _PATCH_GROUPS}
        self._discovered_csv_rels: set[str] = set()
        self._event_log_error: str | None = None
        self._marker_path = self._validate_marker()

    # -- 初始化与路径 -----------------------------------------------------

    @staticmethod
    def _normalize_selected_paths(paths: Iterable[str | os.PathLike[str]]) -> frozenset[str]:
        result: set[str] = set()
        for raw in paths:
            text = os.fspath(raw)
            pure = PurePosixPath(text)
            if pure.is_absolute() or ".." in pure.parts:
                raise ValueError(f"selected CSV path must be a normalized task-relative path: {text}")
            normalized = pure.as_posix()
            if normalized in {"", "."}:
                continue
            result.add(normalized)
        return frozenset(result)

    def _validate_marker(self) -> Path:
        current = Path(self._data_dir)
        candidates: list[Path] = [current]
        for _ in range(self._marker_search_depth):
            if current.parent == current:
                break
            current = current.parent
            candidates.append(current)

        for base in candidates:
            marker = base / MARKER_NAME
            try:
                mode = _ORIGINAL_OS_LSTAT(marker).st_mode
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise SyntheticFixtureError(
                    "synthetic_marker_invalid",
                    f"无法读取合成标记: {marker}",
                    {"path": str(marker), "error": str(exc)},
                ) from exc
            if not stat_module.S_ISREG(mode):
                raise SyntheticFixtureError(
                    "synthetic_marker_invalid",
                    f"合成标记必须是普通文件: {marker}",
                    {"path": str(marker), "reason": "not_regular_file"},
                )
            try:
                with _ORIGINAL_OPEN(marker, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise SyntheticFixtureError(
                    "synthetic_marker_invalid",
                    f"合成标记不是有效 JSON: {marker}",
                    {"path": str(marker), "error": str(exc)},
                ) from exc
            if not isinstance(payload, dict) or payload.get("synthetic") is not True:
                raise SyntheticFixtureError(
                    "synthetic_marker_invalid",
                    f"合成标记未声明 synthetic=true: {marker}",
                    {"path": str(marker)},
                )
            if payload.get("kind") != self._expected_marker_kind:
                raise SyntheticFixtureError(
                    "synthetic_marker_kind_mismatch",
                    f"合成标记 kind 不匹配: {marker}",
                    {
                        "path": str(marker),
                        "expected": self._expected_marker_kind,
                        "actual": payload.get("kind"),
                    },
                )
            return marker

        raise SyntheticFixtureError(
            "synthetic_marker_missing",
            "未找到合成数据标记，拒绝观测可能的真实数据",
            {
                "data_dir": self._data_dir,
                "marker_name": MARKER_NAME,
                "search_depth": self._marker_search_depth,
            },
        )

    def _discover_csv(self) -> None:
        discovered: set[str] = set()
        if os.path.isdir(self._data_dir):
            for root, _dirs, files in os.walk(self._data_dir):
                for name in files:
                    if not name.lower().endswith(".csv"):
                        continue
                    rel = self._rel_from_absolute(os.path.join(root, name))
                    if rel is not None:
                        discovered.add(rel)
        self._discovered_csv_rels = discovered

    @staticmethod
    def _normalize_rel_text(rel: str) -> str | None:
        normalized = rel.replace(os.sep, "/")
        if normalized in {"", "."}:
            return None
        if normalized == ".." or normalized.startswith("../"):
            return None
        return normalized

    def _rel_from_absolute(self, absolute: str) -> str | None:
        try:
            if os.path.commonpath([self._data_dir, absolute]) != self._data_dir:
                return None
            rel = os.path.relpath(absolute, self._data_dir)
        except ValueError:
            return None
        return self._normalize_rel_text(rel)

    def _rel_for_path(self, path: str) -> str | None:
        try:
            if not os.path.isabs(path):
                path = os.path.join(os.getcwd(), path)
            absolute = os.path.normpath(path)
        except (OSError, ValueError):
            return None
        rel = self._rel_from_absolute(absolute)
        if rel is not None:
            return rel
        try:
            with _internal_guard():
                real_absolute = os.path.realpath(absolute)
        except (OSError, ValueError):
            return None
        if real_absolute == absolute:
            return None
        return self._rel_from_absolute(real_absolute)

    def _classify_rel(self, rel: str) -> _PathInfo | None:
        pure = PurePosixPath(rel)
        suffix = pure.suffix.lower()
        parts = pure.parts
        if suffix == ".csv":
            kind = "selected_csv" if rel in self._selected_rels else "out_of_scope_csv"
            return _PathInfo(rel=rel, kind=kind, phase=self._scope_phase_name)
        if suffix in _RAW_POINT_SUFFIXES:
            return _PathInfo(rel=rel, kind="raw_point")
        if "evidence" in parts[:-1]:
            return _PathInfo(rel=rel, kind="evidence")
        if parts and parts[-1] == "manifest.json":
            return _PathInfo(rel=rel, kind="manifest")
        if parts and parts[-1] == "config-snapshot.json":
            return _PathInfo(rel=rel, kind="config")
        return None

    def _classify_path_arg(self, path: object) -> _PathInfo | None:
        if isinstance(path, int):
            return self._fd_paths.get(path)
        try:
            raw = os.fspath(path)
        except TypeError:
            return None
        if isinstance(raw, bytes):
            text = os.fsdecode(raw)
        elif isinstance(raw, str):
            text = raw
        else:
            return None
        rel = self._rel_for_path(text)
        if rel is None:
            return None
        return self._classify_rel(rel)

    def _info_for_fileobj(self, fileobj: object) -> _PathInfo | None:
        if isinstance(fileobj, _ProbeFile):
            return fileobj._info
        if isinstance(fileobj, int):
            return self._fd_paths.get(fileobj)
        name = getattr(fileobj, "name", None)
        if isinstance(name, str | bytes | os.PathLike):
            return self._classify_path_arg(name)
        return None

    # -- 生命周期 ---------------------------------------------------------

    def start(self) -> None:
        if self._started:
            return
        if self._ever_started:
            raise ProbeObservationError(
                "probe_restart_not_supported",
                "探针不支持重新启动，请为新一轮运行创建新探针",
            )
        if _PROBE_STACK:
            raise ProbeObservationError(
                "probe_already_active",
                "当前进程已有活动探针，拒绝叠加补丁",
            )
        self._discover_csv()
        self._install_patches()
        self._started = True
        _PROBE_STACK.append(self)
        try:
            self._emit("probe_started")
        except Exception:
            self._started = False
            if self in _PROBE_STACK:
                _PROBE_STACK.remove(self)
            self._restore_patches()
            self._patch_status = {group: False for group in _PATCH_GROUPS}
            raise
        self._ever_started = True
        self._ever_patched = True

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        try:
            self._emit("probe_stopped")
        finally:
            self._restore_patches()
            if self in _PROBE_STACK:
                _PROBE_STACK.remove(self)
            self._ever_stopped = True

    def _install_patches(self) -> None:
        try:
            builtins.open = _patched_open
            io.open = _patched_open
            os.open = _patched_os_open
            os.close = _patched_os_close
            os.stat = _patched_os_stat
            os.lstat = _patched_os_lstat
            os.fstat = _patched_os_fstat
            os.read = _patched_os_read
            os.pread = _patched_os_pread
            if _ORIGINAL_OS_PREADV is not None:
                os.preadv = _patched_os_preadv
            if _ORIGINAL_OS_READV is not None:
                os.readv = _patched_os_readv
            csv.reader = _patched_csv_reader
            for name in _HASH_CONSTRUCTOR_NAMES:
                setattr(hashlib, name, _make_hash_constructor(name))
            hashlib.new = _patched_hashlib_new
            hashlib.file_digest = _patched_file_digest
        except Exception as exc:
            self._restore_patches()
            self._patch_status = {group: False for group in _PATCH_GROUPS}
            raise ProbeObservationError(
                "probe_patch_failed",
                "性能探针补丁安装失败",
                {"error": str(exc)},
            ) from exc

        self._patch_status = {
            "open": (
                builtins.open is _patched_open
                and io.open is _patched_open
                and os.open is _patched_os_open
                and os.close is _patched_os_close
            ),
            "stat": (os.stat is _patched_os_stat and os.lstat is _patched_os_lstat and os.fstat is _patched_os_fstat),
            "hash": (
                hashlib.sha256 is not _ORIGINAL_HASH_CONSTRUCTORS["sha256"]
                and hashlib.new is _patched_hashlib_new
                and hashlib.file_digest is _patched_file_digest
            ),
            "read": (
                os.read is _patched_os_read
                and os.pread is _patched_os_pread
                and (_ORIGINAL_OS_PREADV is None or os.preadv is _patched_os_preadv)
                and (_ORIGINAL_OS_READV is None or os.readv is _patched_os_readv)
            ),
            "csv": csv.reader is _patched_csv_reader,
        }

    def _restore_patches(self) -> None:
        builtins.open = _ORIGINAL_BUILTINS_OPEN
        io.open = _ORIGINAL_IO_OPEN
        os.open = _ORIGINAL_OS_OPEN
        os.close = _ORIGINAL_OS_CLOSE
        os.stat = _ORIGINAL_OS_STAT
        os.lstat = _ORIGINAL_OS_LSTAT
        os.fstat = _ORIGINAL_OS_FSTAT
        os.read = _ORIGINAL_OS_READ
        os.pread = _ORIGINAL_OS_PREAD
        if _ORIGINAL_OS_PREADV is not None:
            os.preadv = _ORIGINAL_OS_PREADV
        if _ORIGINAL_OS_READV is not None:
            os.readv = _ORIGINAL_OS_READV
        csv.reader = _ORIGINAL_CSV_READER
        for name, original in _ORIGINAL_HASH_CONSTRUCTORS.items():
            setattr(hashlib, name, original)
        hashlib.new = _ORIGINAL_HASHLIB_NEW
        hashlib.file_digest = _ORIGINAL_FILE_DIGEST

    # -- 事件 -------------------------------------------------------------

    def _emit(self, counter: str, *, path: str | None = None, phase: str | None = None) -> None:
        with self._lock:
            pid = os.getpid()
            if pid != self._owner_pid:
                self._owner_pid = pid
                self._instance_id = uuid.uuid4().hex
                self._event_seq = 0
            self._event_seq += 1
            event: dict[str, object] = {
                "schema_version": SCHEMA_VERSION,
                "probe": self._probe_name,
                "run_id": self._run_id,
                "probe_id": self._probe_id,
                "pid": pid,
                "instance_id": self._instance_id,
                "seq": self._event_seq,
                "counter": counter,
                "path": path,
                "phase": phase
                if phase is not None
                else ("first_screen" if self._first_screen_active else self._scope_phase_name or "task"),
                "ts": datetime.now(UTC).isoformat(),
            }
            self._events.append(event)
            if self._event_log_path is not None:
                self._write_event(event)

    def _write_event(self, event: dict[str, object]) -> None:
        assert self._event_log_path is not None
        line = (json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        try:
            fd = _ORIGINAL_OS_OPEN(
                self._event_log_path,
                os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                0o644,
            )
        except OSError as exc:
            raise ProbeObservationError(
                "event_log_write_failed",
                "性能探针事件日志不可写",
                {"path": self._event_log_path, "error": str(exc)},
            ) from exc
        try:
            view = memoryview(line)
            while view:
                written = _ORIGINAL_OS_WRITE(fd, view)
                if written <= 0:
                    raise OSError("short write")
                view = view[written:]
        except OSError as exc:
            raise ProbeObservationError(
                "event_log_write_failed",
                "性能探针事件日志写入失败",
                {"path": self._event_log_path, "error": str(exc)},
            ) from exc
        finally:
            _ORIGINAL_OS_CLOSE(fd)

    def _read_event_log(self) -> tuple[list[dict[str, object]], str | None]:
        if self._event_log_path is None:
            return list(self._events), None
        try:
            _ORIGINAL_OS_STAT(self._event_log_path)
        except FileNotFoundError:
            return [], None if not self._ever_started else "event_log_missing"
        except OSError as exc:
            return [], f"event_log_unreadable: {exc}"
        try:
            with _ORIGINAL_OPEN(self._event_log_path, "r", encoding="utf-8") as handle:
                lines = handle.readlines()
        except (OSError, UnicodeDecodeError) as exc:
            return [], f"event_log_unreadable: {exc}"

        events: list[dict[str, object]] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                return events, "event_log_corrupt"
            if not isinstance(payload, dict):
                return events, "event_log_corrupt"
            if payload.get("schema_version") != SCHEMA_VERSION:
                continue
            if payload.get("probe") != self._probe_name:
                continue
            if payload.get("run_id") != self._run_id:
                continue
            events.append(payload)

        if self._ever_started and not any(event.get("counter") == "probe_started" for event in events):
            return events, "event_log_missing_probe_started"
        return events, None

    # -- 计数 -------------------------------------------------------------

    def _register_fd(self, fd: int, info: _PathInfo) -> None:
        with self._lock:
            self._fd_paths[fd] = info

    def _unregister_fd(self, fd: int | None) -> None:
        if fd is None:
            return
        with self._lock:
            self._fd_paths.pop(fd, None)

    def _increment(
        self,
        counter: str,
        info: _PathInfo | None = None,
        *,
        phase: str | None = None,
    ) -> None:
        with self._lock:
            self._counters[counter] = self._counters.get(counter, 0) + 1
        self._emit(counter, path=info.rel if info is not None else None, phase=phase)

    def _record_open(self, info: _PathInfo) -> None:
        if info.kind == "out_of_scope_csv":
            self._increment("out_of_scope_csv_open", info)
        elif info.kind == "selected_csv":
            self._increment("selected_csv_open", info)
        elif info.kind == "evidence":
            self._increment("evidence_open", info)
            if self._first_screen_active:
                self._increment("first_screen_evidence_open", info)
        elif info.kind == "manifest":
            self._increment("manifest_open", info)
            if self._first_screen_active:
                self._increment("first_screen_manifest_open", info)
        elif info.kind == "config":
            self._increment("config_open", info)
            if self._first_screen_active:
                self._increment("first_screen_config_open", info)

    def _record_stat(self, info: _PathInfo) -> None:
        if info.kind == "out_of_scope_csv":
            self._increment("out_of_scope_csv_stat", info)
        elif info.kind == "selected_csv":
            self._increment("selected_csv_stat", info)
        elif info.kind == "evidence":
            self._increment("evidence_stat", info)
            if self._first_screen_active:
                self._increment("first_screen_evidence_stat", info)
        elif info.kind == "manifest":
            self._increment("manifest_stat", info)
            if self._first_screen_active:
                self._increment("first_screen_manifest_stat", info)
        elif info.kind == "config":
            self._increment("config_stat", info)
            if self._first_screen_active:
                self._increment("first_screen_config_stat", info)

    def _record_hash(self, info: _PathInfo) -> None:
        if info.kind == "out_of_scope_csv":
            self._increment("out_of_scope_csv_hash", info, phase=info.phase or "task")
        elif info.kind == "selected_csv":
            self._increment("selected_csv_hash", info)
        elif info.kind == "evidence":
            self._increment("evidence_hash", info)
            if self._first_screen_active:
                self._increment("first_screen_evidence_hash", info)
        elif info.kind == "manifest":
            self._increment("manifest_hash", info)
            if self._first_screen_active:
                self._increment("first_screen_manifest_hash", info)
        elif info.kind == "config":
            self._increment("config_hash", info)
            if self._first_screen_active:
                self._increment("first_screen_config_hash", info)

    def _record_read(self, info: _PathInfo, result: object) -> None:
        if info.kind == "out_of_scope_csv":
            self._increment("out_of_scope_csv_read", info)
        elif info.kind == "selected_csv":
            self._increment("selected_csv_read", info)
        elif info.kind == "evidence":
            self._increment("evidence_read", info)
            if self._first_screen_active:
                with self._lock:
                    self._first_screen_evidence_paths.add(info.rel)
                self._increment("first_screen_evidence_read", info)
        elif info.kind == "manifest":
            self._increment("manifest_read", info)
            if self._first_screen_active:
                self._increment("first_screen_manifest_reads", info)
        elif info.kind == "config":
            self._increment("config_read", info)
            if self._first_screen_active:
                self._increment("first_screen_config_reads", info)
        elif info.kind == "raw_point":
            self._increment("raw_point_read", info)
            if self._first_screen_active:
                self._increment("first_screen_raw_point_reads", info)

        if self._first_screen_active and info.kind in {"out_of_scope_csv", "selected_csv"}:
            self._increment("first_screen_csv_reads", info)

        if isinstance(result, bytes | bytearray | memoryview):
            self._register_bytes(result, info)

    def _register_bytes(self, data: object, info: _PathInfo) -> None:
        if not isinstance(data, bytes | bytearray | memoryview):
            return
        key = id(data)
        with self._lock:
            existing = self._bytes_cache.get(key)
            if existing is not None and existing[0] is data:
                return
            self._bytes_cache[key] = (data, info)
            self._bytes_cache.move_to_end(key)
            while len(self._bytes_cache) > _BYTES_CACHE_LIMIT:
                self._bytes_cache.popitem(last=False)

    def _register_buffers(self, buffers: object, info: _PathInfo) -> None:
        if isinstance(buffers, bytes | bytearray | memoryview):
            self._register_bytes(buffers, info)
            return
        if isinstance(buffers, Iterable):
            for buffer in buffers:
                self._register_bytes(buffer, info)

    def _remember_hash(self, key: int, info: _PathInfo) -> None:
        self._hash_seen[key] = info
        self._hash_seen.move_to_end(key)
        while len(self._hash_seen) > _BYTES_CACHE_LIMIT:
            self._hash_seen.popitem(last=False)

    def _record_hash_for_bytes(self, data: object) -> None:
        if not isinstance(data, bytes | bytearray | memoryview):
            return
        key = id(data)
        info: _PathInfo | None = None
        with self._lock:
            entry = self._bytes_cache.get(key)
            if entry is not None:
                cached, entry_info = entry
                if cached is data:
                    info = entry_info
                    self._bytes_cache.move_to_end(key)
                    self._remember_hash(key, info)
                else:
                    del self._bytes_cache[key]
            if info is None:
                info = self._hash_seen.get(key)
                if info is not None:
                    self._hash_seen.move_to_end(key)
        if info is not None:
            self._record_hash(info)

    def _record_full_parse(self, rel: str) -> None:
        with self._lock:
            self._full_parse_counts[rel] = self._full_parse_counts.get(rel, 0) + 1
        self._emit("csv_full_parse", path=rel)

    # -- 公共观测接口 -----------------------------------------------------

    def begin_phase(self, name: str) -> None:
        """标记一个可门禁的业务阶段；阶段外访问不参与该阶段断言。"""
        if not self._started:
            raise ProbeObservationError("probe_not_started", "探针未启动，无法开始业务阶段")
        if self._scope_phase_name is not None or self._first_screen_active:
            raise ProbeObservationError("phase_already_active", "当前已有活动观测阶段")
        self._scope_phase_name = name
        self._emit("phase_begin", phase=name)

    def end_phase(self, name: str) -> None:
        """结束业务阶段；未开始或名称不一致都必须 fail-closed。"""
        if not self._started:
            raise ProbeObservationError("probe_not_started", "探针未启动，无法结束业务阶段")
        if self._scope_phase_name is None:
            raise ProbeObservationError("phase_not_active", "业务阶段尚未开始")
        if self._scope_phase_name != name:
            raise ProbeObservationError("phase_name_mismatch", "业务阶段结束名称不一致")
        self._emit("phase_end", phase=name)
        self._scope_phase_name = None

    def discover_csv(self) -> None:
        """任务目录晚于探针启动创建时，在门禁前重新发现 CSV。"""
        self._discover_csv()

    def begin_first_screen(self) -> None:
        if not self._started:
            raise ProbeObservationError("probe_not_started", "探针未启动，无法开始首屏阶段")
        if self._first_screen_active:
            raise ProbeObservationError("first_screen_phase_already_active", "首屏阶段已经开始")
        self._first_screen_active = True
        self._emit("first_screen_begin", phase="first_screen")

    def end_first_screen(self) -> None:
        if not self._started:
            raise ProbeObservationError("probe_not_started", "探针未启动，无法结束首屏阶段")
        if not self._first_screen_active:
            raise ProbeObservationError("first_screen_phase_not_active", "首屏阶段尚未开始")
        self._first_screen_active = False
        self._emit("first_screen_end", phase="first_screen")

    def record_full_parse(self, path: Path | str) -> bool:
        text = os.fspath(path)
        rel: str | None
        if not os.path.isabs(text):
            candidate = self._normalize_rel_text(text)
            if candidate is not None and (candidate in self._selected_rels or candidate in self._discovered_csv_rels):
                rel = candidate
            else:
                rel = self._rel_for_path(text)
        else:
            rel = self._rel_for_path(text)
        if rel is None or not rel.lower().endswith(".csv"):
            return False
        self._record_full_parse(rel)
        return True

    def snapshot(self) -> dict[str, object]:
        events, event_log_error = self._read_event_log()
        if self._event_log_path is not None:
            self._event_log_error = event_log_error
        else:
            self._event_log_error = None

        (
            counters,
            full_parse_counts,
            evidence_paths,
            phase_started,
            phase_completed,
            started,
            stopped,
            pids,
            event_gaps,
        ) = self._aggregate(events)

        counts = dict(full_parse_counts)
        for rel in self._selected_rels:
            counts.setdefault(rel, 0)
        max_count = max(counts.values()) if counts else 0
        counters["csv_full_parse_max"] = max_count
        counters["first_screen_evidence_reads"] = len(evidence_paths)

        missing: list[str] = []
        if not started:
            missing.append("probe_started")
        if event_log_error is not None:
            missing.append("event_log")
        if not self._discovered_csv_rels:
            missing.append("csv_discovery")
        if not self._selected_rels:
            missing.append("csv_selection")
        if event_gaps:
            missing.append("event_sequence")
        patch_status = dict(self._patch_status)
        if started and not self._ever_started:
            # 事件日志读取进程自身不需要安装观测补丁；worker 的 started
            # 事件已经证明补丁安装成功，父进程只负责校验其事件序列。
            patch_status = dict.fromkeys(_PATCH_GROUPS, True)
        for group, names in _COUNTER_GROUPS.items():
            if not patch_status.get(group, False):
                missing.extend(f"counter:{name}" for name in names)

        first_screen: dict[str, object] = {
            "phase_started": phase_started,
            "phase_completed": phase_completed,
            "evidence_reads": len(evidence_paths),
            "evidence_read": counters["first_screen_evidence_read"],
            "evidence_paths": sorted(evidence_paths),
            "manifest_reads": counters["first_screen_manifest_reads"],
            "config_reads": counters["first_screen_config_reads"],
            "csv_reads": counters["first_screen_csv_reads"],
            "raw_point_reads": counters.get("first_screen_raw_point_reads", 0),
            "evidence_open": counters["first_screen_evidence_open"],
            "evidence_stat": counters["first_screen_evidence_stat"],
            "evidence_hash": counters["first_screen_evidence_hash"],
        }
        csv_full_parse: dict[str, object] = {
            "counts": counts,
            "max": max_count,
            "unparsed_selected_paths": sorted(rel for rel in self._selected_rels if counts.get(rel, 0) == 0),
        }

        return {
            "schema_version": SCHEMA_VERSION,
            "probe": self._probe_name,
            "run_id": self._run_id,
            "probe_id": self._probe_id,
            "pid": os.getpid(),
            "synthetic": True,
            "data_dir": self._data_dir,
            "selected_csv_paths": sorted(self._selected_rels),
            "discovered_csv_paths": sorted(self._discovered_csv_rels),
            "counters": counters,
            "counter_names": list(self._counter_names),
            "csv_full_parse": csv_full_parse,
            "first_screen": first_screen,
            "worker_pids": sorted(pid for pid in pids if pid != os.getpid()),
            "event_gaps": event_gaps,
            "started": started,
            "stopped": stopped,
            "patched": self._ever_patched,
            "patch_status": patch_status,
            "event_log": {
                "path": self._event_log_path,
                "readable": event_log_error is None,
                "error": event_log_error,
            },
            "complete": not missing,
            "missing": missing,
        }

    def _aggregate(
        self, events: Sequence[dict[str, object]]
    ) -> tuple[
        dict[str, int],
        dict[str, int],
        set[str],
        bool,
        bool,
        bool,
        bool,
        set[int],
        list[dict[str, object]],
    ]:
        counters = {name: 0 for name in self._counter_names}
        full_parse_counts: dict[str, int] = {}
        evidence_paths: set[str] = set()
        phase_started = False
        phase_completed = False
        started = False
        stopped = False
        pids: set[int] = set()
        seq_by_instance: dict[tuple[int, str], int] = {}
        event_gaps: list[dict[str, object]] = []

        for event in events:
            pid = event.get("pid")
            instance_id = event.get("instance_id")
            seq = event.get("seq")
            if isinstance(pid, int) and isinstance(instance_id, str) and isinstance(seq, int):
                key = (pid, instance_id)
                expected = seq_by_instance.get(key, 0) + 1
                if seq != expected:
                    event_gaps.append({"pid": pid, "instance_id": instance_id, "expected": expected, "actual": seq})
                seq_by_instance[key] = max(seq_by_instance.get(key, 0), seq)

            counter = event.get("counter")
            if not isinstance(counter, str):
                continue
            if counter in counters:
                counters[counter] += 1
            if counter == "probe_started":
                started = True
                pid = event.get("pid")
                if isinstance(pid, int):
                    pids.add(pid)
            elif counter == "probe_stopped":
                stopped = True
            elif counter == "first_screen_begin":
                phase_started = True
            elif counter == "first_screen_end":
                phase_completed = True
            elif counter == "csv_full_parse":
                path = event.get("path")
                if isinstance(path, str):
                    full_parse_counts[path] = full_parse_counts.get(path, 0) + 1
            elif counter == "first_screen_evidence_read":
                path = event.get("path")
                if isinstance(path, str):
                    evidence_paths.add(path)

        return (
            counters,
            full_parse_counts,
            evidence_paths,
            phase_started,
            phase_completed,
            started,
            stopped,
            pids,
            event_gaps,
        )

    # -- fail-closed 断言 -------------------------------------------------

    @classmethod
    def _phase_observation(cls, events: list[dict[str, object]], phase: str) -> dict[str, object]:
        counters: dict[str, int] = {name: 0 for name in cls._counter_names}
        full_parse_counts: dict[str, int] = {}
        phase_started = False
        phase_completed = False

        for event in events:
            if event.get("phase") != phase:
                continue
            counter = event.get("counter")
            if counter == "phase_begin":
                phase_started = True
                continue
            if counter == "phase_end":
                phase_completed = True
                continue
            if not isinstance(counter, str):
                continue
            if counter == "csv_full_parse":
                path = event.get("path")
                if isinstance(path, str):
                    full_parse_counts[path] = full_parse_counts.get(path, 0) + 1
                continue
            if counter in counters:
                counters[counter] += 1

        return {
            "name": phase,
            "started": phase_started,
            "completed": phase_completed,
            "counters": counters,
            "csv_full_parse": full_parse_counts,
        }

    def _snapshot_for_gate(self) -> dict[str, object]:
        snapshot = self.snapshot()
        event_log = snapshot["event_log"]
        assert isinstance(event_log, dict)
        if event_log.get("error") is not None:
            raise ProbeObservationError(
                "event_log_unreadable",
                "性能探针事件日志不可读",
                {"event_log": event_log, "missing": snapshot["missing"]},
            )
        if snapshot.get("event_gaps"):
            raise ProbeObservationError(
                "event_log_sequence_gap",
                "性能探针事件序列不完整",
                {"event_gaps": snapshot["event_gaps"], "missing": snapshot["missing"]},
            )
        if not snapshot["started"]:
            raise ProbeObservationError(
                "probe_not_started",
                "性能探针未启动或缺少 probe_started 事件",
                {"missing": snapshot["missing"]},
            )
        return snapshot

    def require_out_of_scope_csv_zero(self, *, phase: str | None = None) -> dict[str, object]:
        snapshot = self._snapshot_for_gate()
        missing = snapshot["missing"]
        assert isinstance(missing, list)
        if "csv_discovery" in missing:
            raise ProbeObservationError(
                "csv_not_discovered",
                "未发现任何 CSV，无法证明范围外访问计数可观测",
                {"missing": missing},
            )
        names = (
            "out_of_scope_csv_open",
            "out_of_scope_csv_stat",
            "out_of_scope_csv_hash",
            "out_of_scope_csv_read",
        )
        if phase is None:
            counters = snapshot["counters"]
        else:
            events, event_log_error = self._read_event_log()
            if event_log_error is not None:
                raise ProbeObservationError(
                    "event_log_unreadable",
                    "性能探针事件日志不可读",
                    {"event_log": snapshot["event_log"], "missing": missing},
                )
            phase_info = self._phase_observation(events, phase)
            if not phase_info["started"] or not phase_info["completed"]:
                raise ProbeObservationError(
                    "scope_phase_not_observed",
                    "未观测到完整业务阶段",
                    {"scope_phase": phase_info, "missing": missing},
                )
            counters = phase_info["counters"]
            snapshot["scope_phase"] = {key: phase_info[key] for key in ("name", "started", "completed")}
        assert isinstance(counters, dict)
        counter_missing = [f"counter:{name}" for name in names if f"counter:{name}" in missing]
        if counter_missing:
            raise ProbeObservationError(
                "csv_counter_missing",
                "范围外 CSV 访问计数不可观测",
                {"counters": counter_missing, "missing": missing},
            )
        violations = {name: int(counters.get(name, 0)) for name in names if int(counters.get(name, 0)) != 0}
        if violations:
            raise ProbeViolation(
                "out_of_scope_csv_access",
                "观测到范围外 CSV 访问",
                {"counters": violations, "missing": missing},
            )
        return snapshot

    def require_first_screen_clean(self) -> dict[str, object]:
        snapshot = self._snapshot_for_gate()
        first_screen = snapshot["first_screen"]
        assert isinstance(first_screen, dict)
        if not first_screen.get("phase_started") or not first_screen.get("phase_completed"):
            raise ProbeObservationError(
                "first_screen_phase_not_observed",
                "未观测到完整首屏阶段",
                {"first_screen": first_screen, "missing": snapshot["missing"]},
            )
        missing = snapshot["missing"]
        assert isinstance(missing, list)
        required_counters = {name for group in ("open", "stat", "hash", "read") for name in _COUNTER_GROUPS[group]}
        counter_missing = sorted(name for name in required_counters if f"counter:{name}" in missing)
        if counter_missing:
            raise ProbeObservationError(
                "first_screen_counter_missing",
                "首屏读取计数不可观测",
                {"counters": counter_missing, "missing": missing},
            )
        forbidden = {
            "evidence_reads": int(first_screen.get("evidence_reads", 0)),
            "evidence_read": int(first_screen.get("evidence_read", 0)),
            "evidence_open": int(first_screen.get("evidence_open", 0)),
            "evidence_stat": int(first_screen.get("evidence_stat", 0)),
            "evidence_hash": int(first_screen.get("evidence_hash", 0)),
            "manifest_reads": int(first_screen.get("manifest_reads", 0)),
            "config_reads": int(first_screen.get("config_reads", 0)),
            "csv_reads": int(first_screen.get("csv_reads", 0)),
            "raw_point_reads": int(first_screen.get("raw_point_reads", 0)),
        }
        if any(value != 0 for value in forbidden.values()):
            raise ProbeViolation(
                "first_screen_forbidden_read",
                "首屏阶段观测到禁止读取",
                {"first_screen": forbidden, "missing": snapshot["missing"]},
            )
        return snapshot

    def require_full_parse_counts(self, limit: int = 1) -> dict[str, object]:
        snapshot = self._snapshot_for_gate()
        missing = snapshot["missing"]
        assert isinstance(missing, list)
        if "csv_discovery" in missing:
            raise ProbeObservationError(
                "csv_not_discovered",
                "未发现任何 CSV，无法观测完整解析次数",
                {"missing": missing},
            )
        if "csv_selection" in missing:
            raise ProbeObservationError(
                "csv_not_selected",
                "未选择任何 CSV，无法观测完整解析次数",
                {"missing": missing},
            )
        if "counter:csv_full_parse_max" in missing:
            raise ProbeObservationError(
                "csv_counter_missing",
                "CSV 完整解析计数不可观测",
                {"missing": missing},
            )
        parse = snapshot["csv_full_parse"]
        assert isinstance(parse, dict)
        if int(parse.get("max", 0)) > int(limit):
            raise ProbeViolation(
                "csv_full_parse_exceeded",
                "单个 CSV 完整解析次数超过上限",
                {"csv_full_parse": parse, "limit": limit},
            )
        unparsed = parse.get("unparsed_selected_paths")
        assert isinstance(unparsed, list)
        if unparsed:
            raise ProbeObservationError(
                "csv_full_parse_count_missing",
                "选中 CSV 缺少完整解析计数",
                {"csv_full_parse": parse, "limit": limit},
            )
        return snapshot


def write_synthetic_marker(root: Path | str, *, kind: str = "kpi_v7") -> Path:
    """写入合成数据标记；拒绝覆盖无法确认为合成的既有标记。"""

    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    marker = root_path / MARKER_NAME
    payload = {
        "schema_version": SCHEMA_VERSION,
        "synthetic": True,
        "kind": kind,
    }
    try:
        mode = _ORIGINAL_OS_LSTAT(marker).st_mode
    except FileNotFoundError:
        mode = None
    except OSError as exc:
        raise SyntheticFixtureError(
            "synthetic_marker_invalid",
            f"无法读取既有标记: {marker}",
            {"path": str(marker), "error": str(exc)},
        ) from exc
    if mode is not None:
        if not stat_module.S_ISREG(mode):
            raise SyntheticFixtureError(
                "synthetic_marker_invalid",
                f"既有标记必须是普通文件: {marker}",
                {"path": str(marker), "reason": "not_regular_file"},
            )
        try:
            with _ORIGINAL_OPEN(marker, "r", encoding="utf-8") as handle:
                existing = json.load(handle)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SyntheticFixtureError(
                "synthetic_marker_invalid",
                f"既有标记不是有效 JSON: {marker}",
                {"path": str(marker), "error": str(exc)},
            ) from exc
        if not isinstance(existing, dict) or existing.get("synthetic") is not True:
            raise SyntheticFixtureError(
                "synthetic_marker_invalid",
                f"拒绝覆盖非合成标记: {marker}",
                {"path": str(marker)},
            )
        if existing.get("kind") != kind:
            raise SyntheticFixtureError(
                "synthetic_marker_kind_mismatch",
                f"拒绝覆盖不同 kind 的合成标记: {marker}",
                {"path": str(marker), "expected": kind, "actual": existing.get("kind")},
            )
    with _ORIGINAL_OPEN(marker, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    return marker


def install_from_environment() -> KpiV7Probe | None:
    """从 ``PROBE_ENV_VAR`` 指向的 JSON 配置安装 worker 探针。

    同一进程重复调用时复用已启动的探针，避免 fork/sitecustomize 场景重复
    安装补丁。配置缺失或不可读时抛错，由调用方 fail-closed。
    """

    global _ACTIVE_PROBE

    config_path = os.environ.get(PROBE_ENV_VAR)
    if not config_path:
        return None
    try:
        with _ORIGINAL_OPEN(config_path, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProbeObservationError(
            "probe_config_unreadable",
            "性能探针配置不可读",
            {"path": config_path, "error": str(exc)},
        ) from exc
    if not isinstance(config, dict):
        raise ProbeObservationError("probe_config_invalid", "性能探针配置必须是 JSON 对象", {"path": config_path})

    data_dir = config.get("data_dir")
    if not isinstance(data_dir, str) or not data_dir:
        raise ProbeObservationError("probe_config_invalid", "性能探针配置缺少 data_dir", {"path": config_path})
    selected = config.get("selected_csv_paths", [])
    if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
        raise ProbeObservationError(
            "probe_config_invalid",
            "性能探针配置 selected_csv_paths 必须是字符串数组",
            {"path": config_path},
        )
    event_log_path = config.get("event_log_path")
    if event_log_path is not None and not isinstance(event_log_path, str):
        raise ProbeObservationError(
            "probe_config_invalid",
            "性能探针配置 event_log_path 必须是字符串",
            {"path": config_path},
        )
    run_id = str(config.get("run_id") or "kpi_v7")
    probe_id = str(config.get("probe_id") or "kpi_v7")

    with _ACTIVE_LOCK:
        active = _ACTIVE_PROBE
        if active is not None and active._started:
            same_site = active._data_dir == os.path.realpath(os.path.abspath(data_dir))
            same_log = active._event_log_path == (os.path.abspath(event_log_path) if event_log_path else None)
            if same_site and same_log and active._run_id == run_id:
                return active
            active.stop()
        _ACTIVE_PROBE = None
        probe = KpiV7Probe(
            data_dir=Path(data_dir),
            selected_csv_paths=selected,
            event_log_path=Path(event_log_path) if event_log_path else None,
            run_id=run_id,
            probe_id=probe_id,
        )
        probe.start()
        _ACTIVE_PROBE = probe
        atexit.register(probe.stop)
        return probe
