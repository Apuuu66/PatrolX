"""043 破坏性迁移：旧点表删除、持久化进度与台账资产保护。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import inspect

import app.models.db as db_module
from app.core.config import settings

NOW = datetime(2026, 11, 17, 8, 0, tzinfo=UTC)
MIGRATION_ID = "043_kpi_point_file_store_v1"
LEDGER_TABLES = (
    "inventory_devices",
    "inventory_observations",
    "inventory_parse_results",
    "inventory_change_audits",
)


def _create_legacy_point_tables(path: Path) -> None:
    """按旧生产 DDL 的关键结构创建逐点表，不依赖已删除的 ORM 模型。"""
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_kpi_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id VARCHAR(64) NOT NULL,
                rule_code VARCHAR(128),
                measurement_unit_id VARCHAR(64),
                metric_resource_id VARCHAR(64),
                object_key VARCHAR(256),
                period_minutes INTEGER,
                measured_at DATETIME NOT NULL,
                value FLOAT,
                source_file VARCHAR(512),
                line_number INTEGER
            )
            """
        )
        connection.execute("CREATE INDEX IF NOT EXISTS ix_task_kpi_points_task_id ON task_kpi_points (task_id)")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_kpi_points_v6 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id VARCHAR(64) NOT NULL,
                network_element_type VARCHAR(32) NOT NULL,
                source_rule_code VARCHAR(128),
                measurement_unit_id VARCHAR(128) NOT NULL,
                metric_resource_id VARCHAR(128) NOT NULL,
                object_key VARCHAR(256) NOT NULL,
                period_minutes INTEGER,
                measured_at DATETIME NOT NULL,
                value FLOAT,
                source_file VARCHAR(512),
                line_number INTEGER,
                point_fingerprint VARCHAR(64) NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS ix_task_kpi_points_v6_task_net_measured_at "
            "ON task_kpi_points_v6 (task_id, network_element_type, measured_at)"
        )
        connection.executemany(
            "INSERT INTO task_kpi_points "
            "(task_id, measured_at, value, source_file, line_number) VALUES (?, ?, ?, ?, ?)",
            [("task-ledger", "2026-11-17 08:00:00", float(index), "legacy.csv", index) for index in range(20)],
        )
        connection.executemany(
            "INSERT INTO task_kpi_points_v6 "
            "(task_id, network_element_type, measurement_unit_id, metric_resource_id, object_key, "
            "measured_at, value, source_file, line_number, point_fingerprint) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "task-ledger",
                    "UMF",
                    "MU_CALL",
                    "ME_RATE",
                    "__all__",
                    "2026-11-17 08:00:00",
                    float(index),
                    "legacy-v6.csv",
                    index,
                    f"{index:064d}",
                )
                for index in range(20)
            ],
        )


def _seed_inventory(path: Path) -> None:
    """通过当前 ORM 写四类台账，确保测试只保护资产而不依赖旧点模型。"""
    from app.models.db import (
        InventoryChangeAudit,
        InventoryDevice,
        InventoryObservation,
        InventoryParseResult,
        session_factory,
    )

    with session_factory() as session:
        session.add(
            InventoryDevice(
                device_id="device-001",
                device_key="device-key-001",
                province="广东",
                current_device_name="gNB-001",
                current_site_key="site-001",
                current_operator="移动",
                current_version_raw="V1",
                current_version_observed_at=NOW,
                current_version_task_id="task-ledger",
                current_observation_id="observation-001",
                first_seen_at=NOW,
                last_seen_at=NOW,
                latest_task_id="task-ledger",
                latest_status="active",
                observation_count=1,
                site_change_count=0,
                has_site_conflict=False,
                remark="资产不可变",
                created_by="tester",
                updated_by="tester",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            InventoryObservation(
                observation_id="observation-001",
                task_id="task-ledger",
                device_id="device-001",
                province="广东",
                operator="移动",
                site_key="site-001",
                observed_at=NOW,
                time_source="task",
                time_source_reason=None,
                task_status="completed",
                device_name="gNB-001",
                identity_status="ok",
                version_status="ok",
                raw_version="V1",
                version_key="v1",
                version_source_files=["ledger.csv"],
                device_snapshot={"name": "gNB-001"},
                status="active",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            InventoryParseResult(
                task_id="task-ledger",
                package_kind="inspection",
                status="completed",
                parser_id="inventory",
                parser_version="1",
                schema_version=1,
                site_status="ok",
                site_source="config",
                site_key="site-001",
                province="广东",
                operator="移动",
                device_status="ok",
                version_status="ok",
                source_files=["ledger.csv"],
                conflicts=[],
                errors=[],
                snapshot={"devices": 1},
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            InventoryChangeAudit(
                audit_id="audit-001",
                task_id="task-ledger",
                device_id="device-001",
                observation_id="observation-001",
                action="created",
                before_snapshot=None,
                after_snapshot={"name": "gNB-001"},
                changed_at=NOW,
            )
        )
        session.commit()


def _ledger_digest(path: Path, tables: Iterable[str] = LEDGER_TABLES) -> tuple[dict[str, int], str]:
    """对台账全部列做稳定排序后的 canonical 摘要。"""
    counts: dict[str, int] = {}
    digest = hashlib.sha256()
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        for table in tables:
            columns = [row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()]
            order = ", ".join(columns)
            rows = connection.execute(f"SELECT {order} FROM {table} ORDER BY {order}").fetchall()
            counts[table] = len(rows)
            digest.update(table.encode("utf-8"))
            for row in rows:
                payload = [row[column] for column in columns]
                digest.update(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
                )
    return counts, digest.hexdigest()


def _bootstrap_current_schema(path: Path) -> None:
    engine = db_module._create_sqlite_engine(path)
    try:
        db_module.Base.metadata.create_all(engine)
    finally:
        engine.dispose()


def test_legacy_point_tables_are_dropped_and_ledger_assets_are_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """启动迁移直接删除两张旧点表，台账行与内容摘要完全不变。"""
    path = tmp_path / "legacy-kpi.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    _bootstrap_current_schema(path)
    _seed_inventory(path)
    _create_legacy_point_tables(path)
    before = _ledger_digest(path)

    db_module.init_db()

    engine = db_module._create_sqlite_engine(path)
    try:
        tables = set(inspect(engine).get_table_names())
        assert "task_kpi_points" not in tables
        assert "task_kpi_points_v6" not in tables
        indexes = {
            row[1]
            for table in ("task_kpi_points", "task_kpi_points_v6")
            if table in tables
            for row in engine.connect().exec_driver_sql(f"PRAGMA index_list({table})")
        }
        assert "ix_task_kpi_points_v6_task_net_measured_at" not in indexes
    finally:
        engine.dispose()

    assert _ledger_digest(path) == before
    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        assert migration.state == "completed"
        assert migration.completed_at is not None
        assert migration.before_inventory_counts == before[0]
        assert migration.after_inventory_counts == before[0]
        assert migration.before_inventory_digest == before[1]
        assert migration.after_inventory_digest == before[1]


def test_completed_migration_allows_lightweight_second_start_without_vacuum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """第二次启动只校验持久化完成态，不重复 VACUUM，也不会复活旧表。"""
    path = tmp_path / "second-start.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    db_module.init_db()

    import app.services.kpi_point_migration as point_migration

    vacuum_calls: list[Path] = []
    monkeypatch.setattr(
        point_migration,
        "_vacuum_database",
        lambda database_path: vacuum_calls.append(database_path),
    )
    db_module.init_db()

    assert vacuum_calls == []
    engine = db_module._create_sqlite_engine(path)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert "task_kpi_points" not in tables
    assert "task_kpi_points_v6" not in tables


def test_fresh_database_completes_migration_without_vacuum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """全新库没有旧点表可回收时，不应为迁移执行无意义的 VACUUM。"""
    path = tmp_path / "fresh-start.db"
    monkeypatch.setattr(settings, "sqlite_path", path)

    import app.services.kpi_point_migration as point_migration

    vacuum_calls: list[Path] = []
    monkeypatch.setattr(
        point_migration,
        "_vacuum_database",
        lambda database_path: vacuum_calls.append(database_path),
    )

    db_module.init_db()

    assert vacuum_calls == []
    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        assert migration.state == "completed"
        assert migration.completed_at is not None


def test_incomplete_migration_is_rechecked_even_when_schema_signature_is_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """持久化状态未完成时不得走进程内 schema signature 快路径。"""
    path = tmp_path / "incomplete-migration.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    db_module.init_db()

    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        migration.state = "dropped"
        migration.completed_at = None
        session.commit()

    # 伪造“本进程刚完成初始化”的快路径，验证持久化状态优先于缓存。
    engine = db_module._create_sqlite_engine(path)
    try:
        db_module._initialized_schema_signatures[path] = db_module._sqlite_schema_signature(path, engine)
    finally:
        engine.dispose()

    import app.services.kpi_point_migration as point_migration

    calls: list[str] = []
    original = point_migration.ensure_kpi_point_file_store_migration

    def track(engine, database_path, *, lightweight_only=False):  # type: ignore[no-untyped-def]
        calls.append("called")
        return original(engine, database_path, lightweight_only=lightweight_only)

    monkeypatch.setattr(point_migration, "ensure_kpi_point_file_store_migration", track)
    monkeypatch.setattr(db_module, "ensure_kpi_point_file_store_migration", track, raising=False)
    db_module.init_db()

    assert calls
    with db_module.session_factory() as session:
        assert session.get(db_module.SchemaMigration, MIGRATION_ID).state == "completed"


def test_init_db_no_longer_runs_jsonl_backfill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """043 启动路径不得导入或执行旧 JSONL 回填。"""
    path = tmp_path / "no-backfill.db"
    monkeypatch.setattr(settings, "sqlite_path", path)

    import app.services.task_db as task_db

    calls: list[str] = []
    monkeypatch.setattr(task_db, "ensure_backfilled", lambda: calls.append("backfill"))

    db_module.init_db()

    assert calls == []
    assert not hasattr(db_module, "TaskKpiPoint")
    assert not hasattr(db_module, "TaskKpiPointV6")
    assert not hasattr(db_module, "_ensure_kpi_point_indexes")


def _seed_active_generation_lock(path: Path) -> None:
    """写入未过期发布锁，模拟维护窗口无法安全收敛。"""
    from app.models.db import (
        TaskKpiPointGenerationLock,
        TaskRecord,
        session_factory,
    )

    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id="task-running",
                name="running",
                mode="local",
                status="running",
                trigger="api",
                package_file="running.zip",
                customer={},
                package_kind="inspection",
                stats={},
                created_at=NOW,
            )
        )
        session.add(
            TaskKpiPointGenerationLock(
                scope_key="scope-running",
                owner_token="owner-running",
                acquired_at=NOW,
                heartbeat_at=NOW,
                expires_at=datetime(2099, 1, 1, tzinfo=UTC),
                task_id="task-running",
                network_element_type="UMF",
                source_rule_code="kpi.measurement_units",
            )
        )
        session.commit()


def test_active_generation_lock_fails_closed_without_dropping_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未收敛发布锁时不得删旧表，并持久化稳定错误码。"""
    from app.services.kpi_point_migration import KpiPointMigrationError

    path = tmp_path / "locked-kpi.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    _bootstrap_current_schema(path)
    _seed_inventory(path)
    _create_legacy_point_tables(path)
    _seed_active_generation_lock(path)

    with pytest.raises(KpiPointMigrationError) as caught:
        db_module.init_db()

    assert caught.value.code == "maintenance_active"
    engine = db_module._create_sqlite_engine(path)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert "task_kpi_points" in tables
    assert "task_kpi_points_v6" in tables
    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        assert migration.state != "completed"
        assert migration.last_error_code == "maintenance_active"


def test_checkpoint_busy_keeps_last_safe_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """WAL checkpoint busy 时停在 dropped，下次启动可续跑。"""
    import app.services.kpi_point_migration as point_migration

    path = tmp_path / "checkpoint-busy.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    _bootstrap_current_schema(path)
    _seed_inventory(path)
    _create_legacy_point_tables(path)

    def busy(_: Path) -> tuple[int, int, int]:
        raise point_migration.KpiPointMigrationError("wal_checkpoint_busy", "checkpoint busy")

    monkeypatch.setattr(point_migration, "_checkpoint_database", busy)

    with pytest.raises(point_migration.KpiPointMigrationError):
        db_module.init_db()

    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        assert migration.state == "dropped"
        assert migration.last_error_code == "wal_checkpoint_busy"


def test_vacuum_failure_keeps_checkpointed_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """VACUUM 失败时保留 checkpointed，不标记 completed。"""
    import app.services.kpi_point_migration as point_migration

    path = tmp_path / "vacuum-fails.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    _bootstrap_current_schema(path)
    _seed_inventory(path)
    _create_legacy_point_tables(path)

    def fail(_: Path) -> None:
        raise point_migration.KpiPointMigrationError("vacuum_failed", "vacuum failed")

    monkeypatch.setattr(point_migration, "_vacuum_database", fail)

    with pytest.raises(point_migration.KpiPointMigrationError):
        db_module.init_db()

    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        assert migration.state == "checkpointed"
        assert migration.last_error_code == "vacuum_failed"


def test_ledger_change_during_vacuum_blocks_completion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """空间回收期间台账被改写时禁止 completed，并保留稳定错误码。"""
    import app.services.kpi_point_migration as point_migration

    path = tmp_path / "ledger-changed.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    _bootstrap_current_schema(path)
    _seed_inventory(path)
    _create_legacy_point_tables(path)
    original = point_migration._vacuum_database

    def mutate(path_value: Path) -> None:
        original(path_value)
        with sqlite3.connect(path_value) as connection:
            connection.execute("UPDATE inventory_devices SET remark = 'changed' WHERE device_id = 'device-001'")

    monkeypatch.setattr(point_migration, "_vacuum_database", mutate)

    with pytest.raises(point_migration.KpiPointMigrationError) as caught:
        db_module.init_db()

    assert caught.value.code == "ledger_changed"
    with db_module.session_factory() as session:
        migration = session.get(db_module.SchemaMigration, MIGRATION_ID)
        assert migration is not None
        assert migration.state == "vacuumed"
        assert migration.last_error_code == "ledger_changed"
        assert migration.completed_at is None
