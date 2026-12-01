"""KPI v7 旧表与旧符号清理契约测试。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.core.config import settings

ALLOWLIST = Path(__file__).resolve().parents[1] / "specs" / "044-kpi-base-management" / "legacy-cleanup-allowlist.json"
MIGRATION_ID = "044_drop_legacy_kpi_tables_v7"

EXPECTED_CLEANUP_NAMES = {
    "kpi_legacy_recovery_audits",
    "kpi_maintenance_operations",
    "kpi_measurement_bindings",
    "kpi_measurement_derived",
    "kpi_measurement_resources",
    "kpi_metric_maintenance_audits",
    "kpi_metric_maintenance_configs",
    "kpi_pending_attributions",
    "kpi_team_focus_items",
    "kpi_team_focus_revisions",
    "kpi_v6_measurement_bindings",
    "kpi_v6_measurement_derived",
    "kpi_v6_measurement_resources",
    "kpi_v6_measurement_units",
    "kpi_v6_metric_maintenance_configs",
    "task_kpi_metric_daily_aggregates_v6",
    "task_kpi_metric_results_v6",
    "task_kpi_point_files",
    "task_kpi_point_generation_locks",
    "task_kpi_point_generations",
    "task_kpi_point_read_leases",
    "task_kpi_points",
    "task_kpi_points_v6",
    "task_kpi_scope_items",
    "task_kpi_scope_snapshots",
}

EXPECTED_RETAINED_TABLES = {
    "tasks",
    "inventory_devices",
    "inventory_observations",
    "inventory_parse_results",
    "inventory_change_audits",
    "rule_states",
    "task_rule_scope_snapshots",
    "task_rule_scope_items",
    "task_data_purge_jobs",
    "kpi_v7_measurement_units",
    "kpi_v7_measurement_objects",
    "kpi_v7_metric_definitions",
    "kpi_v7_metric_bindings",
    "kpi_v7_tag_definitions",
    "kpi_v7_metric_tags",
    "kpi_v7_baselines",
    "kpi_v7_baseline_revisions",
    "kpi_v7_config_audits",
    "kpi_v7_idempotency_records",
    "kpi_v7_task_publication_states",
    "auth_users",
    "auth_sessions",
    "task_rule_results",
    "schema_migrations",
}

PROTECTED_PATHS = (
    "app/services/kpi_v7",
    "app/inspectors/kpi/measurement.py",
    "app/services/retention.py",
    "tests/test_retention.py",
    "tests/fixtures/make_real_package.py",
    "tests/test_kpi_v7_fixture.py",
)

LEGACY_FILES = (
    "app/services/kpi_daily_health.py",
    "app/services/kpi_daily_health_query.py",
    "app/services/kpi_daily_health_snapshot.py",
    "app/services/kpi_history.py",
    "app/services/kpi_measurement_scope.py",
    "app/services/kpi_metric_maintenance.py",
    "app/services/kpi_point_daily_aggregate.py",
    "app/services/kpi_point_migration.py",
    "app/services/kpi_point_publish.py",
    "app/services/kpi_point_store.py",
    "app/services/kpi_scope.py",
    "app/services/kpi_team_focus.py",
    "app/services/kpi_v6_migration.py",
    "app/services/kpi_v6_terminal_publish.py",
    "app/services/kpi_workbench.py",
    "tests/fixtures/kpi_v6_seed.py",
)


def _load_allowlist() -> dict[str, object]:
    with ALLOWLIST.open(encoding="utf-8") as file:
        return json.load(file)


def _isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from app.models import db as db_module

    path = tmp_path / "patrolx-legacy-cleanup.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    db_module._initialized_schema_signatures.clear()
    return path


def _create_legacy_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            """
            CREATE TABLE tasks (
                task_id VARCHAR(64) PRIMARY KEY,
                name VARCHAR(256) NOT NULL,
                mode VARCHAR(16) NOT NULL,
                status VARCHAR(16) NOT NULL,
                trigger VARCHAR(16) NOT NULL,
                package_file VARCHAR(512) NOT NULL,
                customer JSON NOT NULL,
                stats JSON NOT NULL,
                created_at DATETIME NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE schema_migrations (
                migration_id VARCHAR(64) PRIMARY KEY,
                version INTEGER NOT NULL,
                state VARCHAR(32) NOT NULL,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                owner_token VARCHAR(128),
                lease_expires_at DATETIME,
                before_inventory_counts JSON NOT NULL,
                before_inventory_digest VARCHAR(64),
                after_inventory_counts JSON NOT NULL,
                after_inventory_digest VARCHAR(64),
                database_bytes_before INTEGER,
                database_bytes_after INTEGER,
                freelist_count_before INTEGER,
                freelist_count_after INTEGER,
                last_error_code VARCHAR(64),
                started_at DATETIME,
                updated_at DATETIME NOT NULL,
                completed_at DATETIME
            )
            """
        )
        connection.execute(
            "INSERT INTO tasks VALUES "
            "('task-legacy', 'legacy', 'local', 'completed', 'cli', 'legacy.zip', '{}', '{}', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO schema_migrations VALUES "
            "('043_kpi_point_file_store_v1', 43, 'completed', 1, NULL, NULL, '{}', NULL, '{}', "
            "NULL, NULL, NULL, NULL, NULL, NULL, NULL, '2026-01-01', NULL)"
        )
        task_tables = {
            "task_kpi_metric_daily_aggregates_v6",
            "task_kpi_point_generation_locks",
            "task_kpi_point_generations",
            "task_kpi_scope_items",
            "task_kpi_scope_snapshots",
        }
        for name in sorted(EXPECTED_CLEANUP_NAMES):
            if name in task_tables:
                connection.execute(
                    f"CREATE TABLE {name} (id INTEGER PRIMARY KEY, task_id VARCHAR(64) REFERENCES tasks(task_id))"
                )
            else:
                connection.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY)")
        connection.commit()


def test_manifest_is_frozen_and_exact() -> None:
    allowlist = _load_allowlist()
    assert allowlist["migration_id"] == MIGRATION_ID
    cleanup = allowlist["cleanup_names"]
    assert len(cleanup) == 25
    names = [item["name"] for item in cleanup]
    assert len(names) == len(set(names))
    assert set(names) == EXPECTED_CLEANUP_NAMES
    assert all(item["disposition"] in {"drop_if_present", "no_op_if_missing"} for item in cleanup)
    assert allowlist["deletion_order"]["allow_name_expansion"] is False
    assert allowlist["deletion_order"]["dynamic_discovery"] is False
    confirmations = allowlist["requires_main_confirmation"]
    assert len(confirmations) == 20
    assert all(item["owner"] and item["decision_status"] == "planning_frozen" for item in confirmations)


def test_legacy_tables_are_dropped_once_and_v7_tables_are_retained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.models import db as db_module

    path = _isolated_db(tmp_path, monkeypatch)
    _create_legacy_database(path)

    db_module.init_db()
    db_module.init_db()
    db_module.Base.metadata.create_all(db_module._create_sqlite_engine(path))

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert not tables & EXPECTED_CLEANUP_NAMES
        assert EXPECTED_RETAINED_TABLES <= tables
        migrations = {
            row[0]: row[1] for row in connection.execute("SELECT migration_id, state FROM schema_migrations").fetchall()
        }
        assert migrations.get("043_kpi_point_file_store_v1") == "completed"
        assert sum(1 for row in migrations if row == MIGRATION_ID) == 1
        assert migrations.get(MIGRATION_ID) == "completed"
        foreign_key_violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        task_rows = connection.execute("SELECT COUNT(*) FROM tasks").fetchone()
    assert foreign_key_violations == []
    assert task_rows == (1,)


def test_retained_assets_and_v7_bootstrap_survive_cleanup() -> None:
    root = Path(__file__).resolve().parents[1]
    for relative_path in PROTECTED_PATHS:
        assert (root / relative_path).exists(), relative_path
    for relative_path in LEGACY_FILES:
        assert not (root / relative_path).exists(), relative_path


def test_old_initialization_entries_are_removed() -> None:
    root = Path(__file__).resolve().parents[1]
    forbidden = (
        "ensure_kpi_point_file_store_migration",
        "migrate_kpi_v6",
        "seed_kpi_v6_database",
        "clone_kpi_v6_seed",
        "KpiScopeResolver",
    )
    for path in root.glob("app/**/*.py"):
        source = path.read_text(encoding="utf-8")
        assert not any(symbol in source for symbol in forbidden), path


def test_kpi_v6_api_is_not_wired() -> None:
    root = Path(__file__).resolve().parents[1]
    router_source = (root / "app/api/router.py").read_text(encoding="utf-8")
    assert "app.api.kpi_v6" not in router_source
    assert not (root / "app/api/kpi_v6.py").exists()
