"""043 破坏性 KPI 点表迁移：删旧表、回收空间并保护四类台账。"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, inspect, text

from app.core.logging import get_logger
from app.models.db import SchemaMigration

logger = get_logger("patrolx.kpi_point_migration")

MIGRATION_ID = "043_kpi_point_file_store_v1"
MIGRATION_VERSION = 1
LEDGER_TABLES = (
    "inventory_devices",
    "inventory_observations",
    "inventory_parse_results",
    "inventory_change_audits",
)
LEGACY_POINT_TABLES = ("task_kpi_points", "task_kpi_points_v6")
LEGACY_POINT_INDEXES = (
    "ix_task_kpi_points_task_id",
    "ix_task_kpi_points_v6_task_net_measured_at",
    "ix_task_kpi_points_v6_scope_time",
)
_COMPLETED_STATE = "completed"
_STATE_CHECKPOINTED = "checkpointed"
_STATE_VACUUMED = "vacuumed"
_STATE_INVENTORY_VERIFIED_AFTER = "inventory_verified_after"
_FENCE_TTL = timedelta(hours=1)
_SQLITE_BUSY_TIMEOUT_SECONDS = 30


class KpiPointMigrationError(RuntimeError):
    """带稳定错误码的 KPI 点表迁移错误。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _database_lock_path(database_path: Path) -> Path:
    return database_path.with_name(f"{database_path.name}.kpi-point-maintenance.lock")


class _MaintenanceFileLock:
    """跨进程维护锁；进程退出后由内核自动释放。"""

    def __init__(self, database_path: Path, owner_token: str) -> None:
        self.path = _database_lock_path(database_path)
        self.owner_token = owner_token
        self._fd: int | None = None

    def __enter__(self) -> _MaintenanceFileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise KpiPointMigrationError(
                    "maintenance_lock_busy",
                    "已有进程正在执行 KPI 点表破坏性迁移",
                ) from exc
            os.ftruncate(fd, 0)
            os.write(fd, f"{self.owner_token}\n".encode("ascii"))
            os.fsync(fd)
        except Exception:
            os.close(fd)
            raise
        self._fd = fd
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._fd is None:
            return
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None


def _create_migration_table(engine: Engine) -> None:
    SchemaMigration.__table__.create(bind=engine, checkfirst=True)


def _row_value(row: Mapping[str, Any] | sqlite3.Row, key: str) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


def _decode_json_object(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if value in (None, ""):
        return {}
    try:
        decoded = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return {str(key): item for key, item in decoded.items()} if isinstance(decoded, Mapping) else {}


def _read_migration_row(engine: Engine) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = (
            connection.execute(
                text("SELECT * FROM schema_migrations WHERE migration_id = :migration_id"),
                {"migration_id": MIGRATION_ID},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    payload = {str(key): value for key, value in row.items()}
    payload["before_inventory_counts"] = _decode_json_object(payload.get("before_inventory_counts"))
    payload["after_inventory_counts"] = _decode_json_object(payload.get("after_inventory_counts"))
    return payload


def read_kpi_point_migration_state(engine: Engine) -> str | None:
    """读取持久化迁移状态；调用前需保证 schema_migrations 已存在。"""
    row = _read_migration_row(engine)
    return None if row is None else str(row.get("state") or "")


def _ensure_migration_row(engine: Engine) -> dict[str, Any]:
    now = _utc_now()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT OR IGNORE INTO schema_migrations "
                "(migration_id, version, state, attempt_count, before_inventory_counts, "
                "after_inventory_counts, updated_at, started_at) "
                "VALUES (:migration_id, :version, 'requested', 0, '{}', '{}', :updated_at, :started_at)"
            ),
            {
                "migration_id": MIGRATION_ID,
                "version": MIGRATION_VERSION,
                "updated_at": now,
                "started_at": now,
            },
        )
    row = _read_migration_row(engine)
    if row is None:
        raise KpiPointMigrationError("migration_state_missing", "无法创建 KPI 点表迁移状态")
    return row


def _set_fence(engine: Engine, owner_token: str) -> None:
    now = _utc_now()
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE schema_migrations SET owner_token = :owner_token, lease_expires_at = :lease_expires_at, "
                "attempt_count = attempt_count + 1, last_error_code = NULL, updated_at = :updated_at "
                "WHERE migration_id = :migration_id"
            ),
            {
                "owner_token": owner_token,
                "lease_expires_at": now + _FENCE_TTL,
                "updated_at": now,
                "migration_id": MIGRATION_ID,
            },
        )


def _clear_fence(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE schema_migrations SET owner_token = NULL, lease_expires_at = NULL, updated_at = :updated_at "
                "WHERE migration_id = :migration_id"
            ),
            {"updated_at": _utc_now(), "migration_id": MIGRATION_ID},
        )


def _renew_fence(engine: Engine, owner_token: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE schema_migrations SET lease_expires_at = :lease_expires_at, updated_at = :updated_at "
                "WHERE migration_id = :migration_id AND owner_token = :owner_token"
            ),
            {
                "lease_expires_at": _utc_now() + _FENCE_TTL,
                "updated_at": _utc_now(),
                "migration_id": MIGRATION_ID,
                "owner_token": owner_token,
            },
        )


def _update_state(
    engine: Engine,
    state: str,
    *,
    last_error_code: str | None = None,
    **fields: object,
) -> None:
    values: dict[str, object] = {
        "migration_id": MIGRATION_ID,
        "state": state,
        "updated_at": _utc_now(),
        "last_error_code": last_error_code,
    }
    assignments = ["state = :state", "updated_at = :updated_at", "last_error_code = :last_error_code"]
    json_fields = {"before_inventory_counts", "after_inventory_counts"}
    for key, value in fields.items():
        if key not in {
            "before_inventory_counts",
            "before_inventory_digest",
            "after_inventory_counts",
            "after_inventory_digest",
            "database_bytes_before",
            "database_bytes_after",
            "freelist_count_before",
            "freelist_count_after",
            "completed_at",
        }:
            raise ValueError(f"未知迁移字段: {key}")
        values[key] = json.dumps(value, ensure_ascii=False, sort_keys=True) if key in json_fields else value
        assignments.append(f"{key} = :{key}")
    with engine.begin() as connection:
        connection.execute(
            text(f"UPDATE schema_migrations SET {', '.join(assignments)} WHERE migration_id = :migration_id"),
            values,
        )


def _record_error(engine: Engine, code: str) -> None:
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE schema_migrations SET last_error_code = :code, updated_at = :updated_at "
                    "WHERE migration_id = :migration_id"
                ),
                {"code": code, "updated_at": _utc_now(), "migration_id": MIGRATION_ID},
            )
    except Exception:
        logger.exception(
            "kpi_point_migration_error_state_write_failed",
            migration_id=MIGRATION_ID,
            error_code=code,
        )


def inventory_ledger_digest(path: Path) -> tuple[dict[str, int], str]:
    """对四类台账全部列生成稳定 canonical 摘要。"""
    counts: dict[str, int] = {}
    digest = hashlib.sha256()
    try:
        with sqlite3.connect(path, timeout=_SQLITE_BUSY_TIMEOUT_SECONDS) as connection:
            connection.row_factory = sqlite3.Row
            for table in LEDGER_TABLES:
                columns = [str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})").fetchall()]
                if not columns:
                    counts[table] = 0
                    digest.update(table.encode("utf-8"))
                    continue
                order = ", ".join(columns)
                rows = connection.execute(f"SELECT {order} FROM {table} ORDER BY {order}").fetchall()
                counts[table] = len(rows)
                digest.update(table.encode("utf-8"))
                for row in rows:
                    payload = [row[column] for column in columns]
                    digest.update(
                        json.dumps(
                            payload,
                            ensure_ascii=False,
                            separators=(",", ":"),
                            default=str,
                        ).encode("utf-8")
                    )
    except (OSError, sqlite3.Error) as exc:
        raise KpiPointMigrationError("ledger_read_failed", "四类台账摘要读取失败") from exc
    return counts, digest.hexdigest()


def _table_names(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _legacy_tables_present(engine: Engine) -> bool:
    tables = _table_names(engine)
    return any(table in tables for table in LEGACY_POINT_TABLES)


def _assert_lightweight_completed(engine: Engine) -> None:
    tables = _table_names(engine)
    present = [table for table in LEGACY_POINT_TABLES if table in tables]
    if present:
        raise KpiPointMigrationError(
            "legacy_point_table_present",
            f"迁移已完成但旧点表重新出现: {', '.join(present)}",
        )
    indexes: set[str] = set()
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'")).all()
        indexes = {str(row[0]) for row in rows if row and row[0]}
    present_indexes = [name for name in LEGACY_POINT_INDEXES if name in indexes]
    if present_indexes:
        raise KpiPointMigrationError(
            "legacy_point_index_present",
            f"迁移已完成但旧点索引重新出现: {', '.join(present_indexes)}",
        )


def _active_generation_objects(engine: Engine) -> int:
    """以 SQL 逐表查询，避免依赖未注册的 SQLite 自定义函数。"""
    tables = _table_names(engine)
    total = 0
    with engine.connect() as connection:
        if "task_kpi_point_generation_locks" in tables:
            rows = connection.execute(text("SELECT expires_at FROM task_kpi_point_generation_locks")).all()
            now = _utc_now()
            for row in rows:
                expires_at = row[0]
                if isinstance(expires_at, datetime):
                    normalized = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
                else:
                    text_value = str(expires_at or "").strip()
                    if not text_value:
                        continue
                    normalized = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
                    if normalized.tzinfo is None:
                        normalized = normalized.replace(tzinfo=UTC)
                if normalized > now:
                    total += 1
        if "task_kpi_point_read_leases" in tables:
            rows = connection.execute(text("SELECT expires_at FROM task_kpi_point_read_leases")).all()
            now = _utc_now()
            for row in rows:
                expires_at = row[0]
                if isinstance(expires_at, datetime):
                    normalized = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
                else:
                    text_value = str(expires_at or "").strip()
                    if not text_value:
                        continue
                    normalized = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
                    if normalized.tzinfo is None:
                        normalized = normalized.replace(tzinfo=UTC)
                if normalized > now:
                    total += 1
    return total


def _wait_for_maintenance_convergence(engine: Engine) -> None:
    if _active_generation_objects(engine) > 0:
        raise KpiPointMigrationError("maintenance_active", "仍存在未过期 KPI 发布锁或读取租约")


def _checkpoint_database(database_path: Path) -> tuple[int, int, int]:
    """执行 TRUNCATE checkpoint；busy 非零时 fail closed。"""
    try:
        with sqlite3.connect(
            database_path,
            timeout=_SQLITE_BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
        ) as connection:
            connection.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
            row = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    except sqlite3.Error as exc:
        raise KpiPointMigrationError("wal_checkpoint_failed", "WAL checkpoint 执行失败") from exc
    if row is None:
        raise KpiPointMigrationError("wal_checkpoint_failed", "WAL checkpoint 未返回结果")
    busy, log_frames, checkpointed_frames = (int(row[0]), int(row[1]), int(row[2]))
    if busy != 0:
        raise KpiPointMigrationError("wal_checkpoint_busy", "WAL checkpoint 仍有活动连接")
    return busy, log_frames, checkpointed_frames


def _vacuum_database(database_path: Path) -> None:
    """事务外执行 VACUUM；失败保留上一安全状态。"""
    try:
        with sqlite3.connect(
            database_path,
            timeout=_SQLITE_BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
        ) as connection:
            connection.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
            connection.execute("VACUUM")
    except sqlite3.Error as exc:
        raise KpiPointMigrationError("vacuum_failed", "SQLite VACUUM 执行失败") from exc


def _database_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _freelist_count(path: Path) -> int:
    try:
        with sqlite3.connect(path, timeout=_SQLITE_BUSY_TIMEOUT_SECONDS) as connection:
            row = connection.execute("PRAGMA freelist_count").fetchone()
    except sqlite3.Error as exc:
        raise KpiPointMigrationError("freelist_read_failed", "freelist_count 读取失败") from exc
    return int(row[0]) if row else 0


def _assert_integrity(engine: Engine) -> None:
    with engine.connect() as connection:
        integrity = connection.execute(text("PRAGMA integrity_check")).scalar_one()
        if str(integrity).lower() != "ok":
            raise KpiPointMigrationError("integrity_check_failed", "SQLite integrity_check 失败")
        foreign_key_rows = connection.execute(text("PRAGMA foreign_key_check")).all()
        if foreign_key_rows:
            raise KpiPointMigrationError("foreign_key_check_failed", "SQLite foreign_key_check 失败")


def _drop_legacy_tables(engine: Engine) -> None:
    try:
        with engine.begin() as connection:
            for index in LEGACY_POINT_INDEXES:
                connection.execute(text(f"DROP INDEX IF EXISTS {index}"))
            for table in LEGACY_POINT_TABLES:
                connection.execute(text(f"DROP TABLE IF EXISTS {table}"))
    except sqlite3.Error as exc:
        raise KpiPointMigrationError("legacy_table_drop_failed", "旧 KPI 点表删除失败") from exc


def _verify_ledger_unchanged(path: Path, expected_digest: str, expected_counts: Mapping[str, int]) -> None:
    counts, digest = inventory_ledger_digest(path)
    if dict(expected_counts) != counts or expected_digest != digest:
        raise KpiPointMigrationError("ledger_changed", "四类台账在迁移期间发生变化")


def _log_space(stage: str, path: Path, *, error_code: str | None = None) -> None:
    logger.info(
        "kpi_point_migration_space",
        migration_id=MIGRATION_ID,
        stage=stage,
        database_bytes=_database_size(path),
        freelist_count=_freelist_count(path),
        error_code=error_code,
    )


def _run_state_machine(engine: Engine, database_path: Path, owner_token: str) -> None:
    row = _ensure_migration_row(engine)
    state = str(row["state"])
    before_counts = dict(row["before_inventory_counts"])
    before_digest = row.get("before_inventory_digest")

    if state == "requested":
        _renew_fence(engine, owner_token)
        counts, digest = inventory_ledger_digest(database_path)
        _assert_integrity(engine)
        if not _legacy_tables_present(engine):
            now = _utc_now()
            database_bytes = _database_size(database_path)
            freelist_count = _freelist_count(database_path)
            _update_state(
                engine,
                _COMPLETED_STATE,
                before_inventory_counts=counts,
                before_inventory_digest=digest,
                after_inventory_counts=counts,
                after_inventory_digest=digest,
                database_bytes_before=database_bytes,
                freelist_count_before=freelist_count,
                database_bytes_after=database_bytes,
                freelist_count_after=freelist_count,
                completed_at=now,
            )
            _clear_fence(engine)
            logger.info(
                "kpi_point_migration_stage",
                migration_id=MIGRATION_ID,
                stage=_COMPLETED_STATE,
                inventory_counts=counts,
                inventory_digest=digest,
                skipped_space_reclaim=True,
            )
            _log_space("completed", database_path)
            return
        _update_state(
            engine,
            "inventory_verified_before",
            before_inventory_counts=counts,
            before_inventory_digest=digest,
            database_bytes_before=_database_size(database_path),
            freelist_count_before=_freelist_count(database_path),
        )
        state = "inventory_verified_before"
        before_counts = counts
        before_digest = digest
        logger.info(
            "kpi_point_migration_stage",
            migration_id=MIGRATION_ID,
            stage=state,
            inventory_counts=counts,
            inventory_digest=digest,
        )

    if state == "inventory_verified_before":
        _renew_fence(engine, owner_token)
        _drop_legacy_tables(engine)
        _update_state(engine, "dropped")
        state = "dropped"
        logger.info("kpi_point_migration_stage", migration_id=MIGRATION_ID, stage=state)

    if state == "dropped":
        _renew_fence(engine, owner_token)
        engine.dispose()
        _checkpoint_database(database_path)
        if not before_digest:
            raise KpiPointMigrationError("migration_state_corrupt", "缺少迁移前台账摘要")
        _verify_ledger_unchanged(database_path, str(before_digest), before_counts)
        _assert_integrity(engine)
        _update_state(engine, _STATE_CHECKPOINTED)
        state = _STATE_CHECKPOINTED
        logger.info("kpi_point_migration_stage", migration_id=MIGRATION_ID, stage=state)

    if state == _STATE_CHECKPOINTED:
        _renew_fence(engine, owner_token)
        engine.dispose()
        _vacuum_database(database_path)
        _update_state(engine, _STATE_VACUUMED)
        state = _STATE_VACUUMED
        _log_space("vacuumed", database_path)
        logger.info("kpi_point_migration_stage", migration_id=MIGRATION_ID, stage=state)

    if state == _STATE_VACUUMED:
        _renew_fence(engine, owner_token)
        engine.dispose()
        checkpoint = _checkpoint_database(database_path)
        if not before_digest:
            raise KpiPointMigrationError("migration_state_corrupt", "缺少迁移前台账摘要")
        _verify_ledger_unchanged(database_path, str(before_digest), before_counts)
        _assert_integrity(engine)
        counts, digest = inventory_ledger_digest(database_path)
        _update_state(
            engine,
            _STATE_INVENTORY_VERIFIED_AFTER,
            after_inventory_counts=counts,
            after_inventory_digest=digest,
            database_bytes_after=_database_size(database_path),
            freelist_count_after=_freelist_count(database_path),
        )
        logger.info(
            "kpi_point_migration_stage",
            migration_id=MIGRATION_ID,
            stage=_STATE_INVENTORY_VERIFIED_AFTER,
            checkpoint=checkpoint,
            inventory_counts=counts,
            inventory_digest=digest,
        )
        state = _STATE_INVENTORY_VERIFIED_AFTER

    if state == _STATE_INVENTORY_VERIFIED_AFTER:
        _renew_fence(engine, owner_token)
        if _legacy_tables_present(engine):
            raise KpiPointMigrationError("legacy_point_table_present", "旧 KPI 点表仍然存在")
        if not before_digest:
            raise KpiPointMigrationError("migration_state_corrupt", "缺少迁移前台账摘要")
        _verify_ledger_unchanged(database_path, str(before_digest), before_counts)
        _update_state(
            engine,
            _COMPLETED_STATE,
            completed_at=_utc_now(),
            database_bytes_after=_database_size(database_path),
            freelist_count_after=_freelist_count(database_path),
        )
        _clear_fence(engine)
        _log_space("completed", database_path)
        logger.info("kpi_point_migration_stage", migration_id=MIGRATION_ID, stage=_COMPLETED_STATE)


def ensure_kpi_point_file_store_migration(
    engine: Engine,
    database_path: Path,
    *,
    lightweight_only: bool = False,
) -> None:
    """确保 043 迁移完成；completed 后仅做轻量结构校验。"""
    _create_migration_table(engine)
    if lightweight_only:
        state = read_kpi_point_migration_state(engine)
        if state is None:
            raise KpiPointMigrationError("migration_state_missing", "KPI 点表迁移尚未初始化")
        if state != _COMPLETED_STATE:
            return
        _assert_lightweight_completed(engine)
        return

    state = read_kpi_point_migration_state(engine)
    if state == _COMPLETED_STATE:
        _assert_lightweight_completed(engine)
        logger.info("kpi_point_migration_lightweight_check", migration_id=MIGRATION_ID)
        return

    owner_token = uuid.uuid4().hex
    row = _ensure_migration_row(engine)
    try:
        with _MaintenanceFileLock(database_path, owner_token):
            _set_fence(engine, owner_token)
            _wait_for_maintenance_convergence(engine)
            _run_state_machine(engine, database_path, owner_token)
    except KpiPointMigrationError as exc:
        _record_error(engine, exc.code)
        logger.error(
            "kpi_point_migration_failed",
            migration_id=MIGRATION_ID,
            state=read_kpi_point_migration_state(engine) or str(row.get("state") or ""),
            error_code=exc.code,
            message=exc.message,
        )
        raise
    except Exception as exc:
        _record_error(engine, "migration_internal_error")
        logger.exception(
            "kpi_point_migration_internal_error",
            migration_id=MIGRATION_ID,
            state=read_kpi_point_migration_state(engine) or str(row.get("state") or ""),
        )
        raise KpiPointMigrationError("migration_internal_error", "KPI 点表迁移内部错误") from exc
