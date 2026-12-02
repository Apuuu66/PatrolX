"""KPI v7 长期表、bootstrap、DAO 与发布 CAS 边界测试。"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.models.db import (
    InventoryDevice,
    KpiRuleAssignmentState,
    KpiRuleNetworkAssignment,
    KpiV7ConfigAudit,
    KpiV7IdempotencyRecord,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    KpiV7TaskPublicationState,
    RuleState,
    TaskRecord,
    ensure_kpi_v7_schema,
    init_db,
    session_factory,
)
from app.services import task_db

V7_TABLES = {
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
}


def _sqlite_tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'kpi_v7%'")
        }


def _engine(path: Path):
    from sqlalchemy import create_engine

    return create_engine(f"sqlite:///{path}")


def _seed_retained_assets() -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id="task-retained",
                name="保留任务",
                mode="local",
                status="completed",
                trigger="manual",
                package_file="uploads/task-retained.zip",
                customer={"province": "合成"},
                package_kind="inspection",
                created_at=now,
            )
        )
        session.add(RuleState(rule_code="rule.retained", enabled=True, updated_at=now))
        session.add(
            KpiRuleAssignmentState(
                rule_code="rule.retained", revision=1, assignment_state="assigned", updated_by="tester", updated_at=now
            )
        )
        session.add(
            KpiRuleNetworkAssignment(
                rule_code="rule.retained",
                network_element_type="CSP",
                rule_revision=1,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            InventoryDevice(
                device_id="device-retained",
                device_key="device-retained",
                province="合成",
                current_device_name="保留设备",
                current_site_key="site",
                current_operator="operator",
                first_seen_at=now,
                last_seen_at=now,
                latest_task_id="task-retained",
                latest_status="archived",
                observation_count=1,
                site_change_count=0,
                has_site_conflict=False,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def _snapshot_retained_assets() -> dict[str, list[tuple]]:
    with sqlite3.connect(_sqlite_path()) as connection:
        return {
            "tasks": list(connection.execute("SELECT * FROM tasks ORDER BY task_id")),
            "rule_states": list(connection.execute("SELECT * FROM rule_states ORDER BY rule_code")),
            "kpi_rule_assignment_states": list(
                connection.execute("SELECT * FROM kpi_rule_assignment_states ORDER BY rule_code")
            ),
            "kpi_rule_network_assignments": list(
                connection.execute("SELECT * FROM kpi_rule_network_assignments ORDER BY id")
            ),
            "inventory_devices": list(connection.execute("SELECT * FROM inventory_devices ORDER BY device_id")),
        }


def _sqlite_path() -> Path:
    from app.core.config import settings

    return settings.resolved(settings.sqlite_path)


def test_v7_schema_contains_exactly_11_tables(isolated_db: Path) -> None:
    assert _sqlite_tables(isolated_db) == V7_TABLES


def test_bootstrap_is_idempotent_and_fixed_units_only(isolated_db: Path) -> None:
    ensure_kpi_v7_schema(_engine(isolated_db))
    ensure_kpi_v7_schema(_engine(isolated_db))
    with sqlite3.connect(isolated_db) as connection:
        units = list(
            connection.execute("SELECT measurement_unit_id, unit_type FROM kpi_v7_measurement_units ORDER BY 1")
        )
        tags = list(connection.execute("SELECT tag_id, tag_code FROM kpi_v7_tag_definitions ORDER BY sort_order"))
    assert units == [
        ("call_session_api_statistics", "CALL"),
        ("container_metric_unit", "CONTAINER"),
        ("pod_metric_unit", "POD"),
    ]
    assert [row[1] for row in tags] == ["team_focus", "media", "core_metric", "on_call"]


def test_fixed_measurement_unit_duplicates_and_mismatch_rejected(isolated_db: Path) -> None:
    with sqlite3.connect(isolated_db) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO kpi_v7_measurement_units "
            "(measurement_unit_id, unit_type, name_zh, name_en, inspection_enabled, revision, created_at, updated_at) "
            "VALUES ('third_unit','POD','x','x',1,0,'2026-01-01','2026-01-01')"
        )
    with sqlite3.connect(isolated_db) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO kpi_v7_measurement_units "
            "(measurement_unit_id, unit_type, name_zh, name_en, inspection_enabled, revision, created_at, updated_at) "
            "VALUES ('pod_metric_unit','CONTAINER','x','x',1,0,'2026-01-01','2026-01-01')"
        )


def _seed_binding_prerequisites() -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                display_name="Pod A",
                source="discovered",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-cpu",
                metric_id="CPU",
                name_zh="CPU 使用率",
                name_en="CPU Usage",
                unit_code="percent",
                primary_behavior="cpu_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def _binding(binding_id: str, state: str, metric_definition_id: str | None = "metric-cpu"):
    now = datetime.now(UTC)
    return KpiV7MeasurementBinding(
        binding_id=binding_id,
        measurement_unit_id="pod_metric_unit",
        object_key="pod-a",
        metric_definition_id=metric_definition_id,  # type: ignore[arg-type]
        source_column="CPU",
        source_column_key="cpu",
        source_path_patterns=["**/*.csv"],
        state=state,
        source="discovered",
        revision=0,
        created_at=now,
        updated_at=now,
    )


def test_binding_rejects_null_metric_definition_id(isolated_db: Path) -> None:
    _seed_binding_prerequisites()
    with session_factory() as session, pytest.raises(IntegrityError):
        session.add(_binding("binding-null", "candidate", metric_definition_id=None))
        session.commit()


def test_confirmed_identity_is_unique_while_candidate_may_repeat(isolated_db: Path) -> None:
    _seed_binding_prerequisites()
    with session_factory() as session:
        session.add(_binding("binding-confirmed", "confirmed"))
        session.add(_binding("binding-candidate-a", "candidate"))
        session.add(_binding("binding-candidate-b", "candidate"))
        session.commit()
    with session_factory() as session, pytest.raises(IntegrityError):
        session.add(_binding("binding-confirmed-2", "confirmed"))
        session.commit()
    with sqlite3.connect(isolated_db) as connection:
        index_sql = list(
            connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name='uq_kpi_v7_confirmed_identity'"
            )
        )
    assert index_sql and "state = 'confirmed'" in index_sql[0][0]


def test_binding_foreign_keys_declared(isolated_db: Path) -> None:
    with sqlite3.connect(isolated_db) as connection:
        fks = list(connection.execute("PRAGMA foreign_key_list(kpi_v7_metric_bindings)"))
    targets = {(row[2], row[3], row[4]) for row in fks}
    assert ("kpi_v7_measurement_objects", "measurement_unit_id", "measurement_unit_id") in targets
    assert ("kpi_v7_measurement_objects", "object_key", "object_key") in targets
    assert ("kpi_v7_metric_definitions", "metric_definition_id", "metric_definition_id") in targets


def test_idempotency_scope_unique_and_expiry(isolated_db: Path) -> None:
    assert task_db.put_kpi_v7_idempotency_response(
        "actor-a",
        "kpi_imports",
        "key-1",
        request_fingerprint="fp-1",
        response_status=201,
        response_snapshot={"ok": True},
    )
    assert task_db.get_kpi_v7_idempotency_response("actor-a", "kpi_imports", "key-1") == (201, {"ok": True})
    # 同键同指纹复用，同键异指纹返回冲突。
    assert task_db.put_kpi_v7_idempotency_response(
        "actor-a",
        "kpi_imports",
        "key-1",
        request_fingerprint="fp-1",
        response_status=201,
        response_snapshot={"ok": True},
    )
    assert not task_db.put_kpi_v7_idempotency_response(
        "actor-a",
        "kpi_imports",
        "key-1",
        request_fingerprint="fp-2",
        response_status=201,
        response_snapshot={"ok": True},
    )
    with sqlite3.connect(isolated_db) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO kpi_v7_idempotency_records "
            "(actor, idempotency_operation, idempotency_key, request_fingerprint, response_status, "
            "response_snapshot, created_at, expires_at) VALUES "
            "('actor-a','kpi_imports','key-1','fp-x',201,'{}','2026-01-01','2027-01-01')"
        )
    with session_factory() as session:
        row = session.get(KpiV7IdempotencyRecord, ("actor-a", "kpi_imports", "key-1"))
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    assert task_db.get_kpi_v7_idempotency_response("actor-a", "kpi_imports", "key-1") is None


def test_publication_cas_requires_full_key_and_rejects_old_epoch(isolated_db: Path) -> None:
    task_db.create_kpi_v7_publication_state(
        "task-pub",
        transaction_id="txn-1",
        current_generation_id="gen-1",
        publish_epoch=1,
        publish_state="prepared",
    )
    # 旧 epoch/旧事务/旧 generation 均不得覆盖。
    assert not task_db.cas_kpi_v7_publication(
        "task-pub",
        publish_epoch=0,
        transaction_id="txn-1",
        current_generation_id="gen-1",
        last_publish_commit_marker="marker",
    )
    assert not task_db.cas_kpi_v7_publication(
        "task-pub",
        publish_epoch=1,
        transaction_id="txn-old",
        current_generation_id="gen-1",
        last_publish_commit_marker="marker",
    )
    assert not task_db.cas_kpi_v7_publication(
        "task-pub",
        publish_epoch=1,
        transaction_id="txn-1",
        current_generation_id="gen-old",
        last_publish_commit_marker="marker",
    )
    state = task_db.get_kpi_v7_publication_state("task-pub")
    assert state is not None
    assert state["publish_state"] == "prepared"
    # 新 run 已推进 epoch/generation，旧 run 延迟提交必须 no-op。
    with session_factory() as session:
        row = session.get(KpiV7TaskPublicationState, "task-pub")
        assert row is not None
        row.publish_epoch = 2
        row.transaction_id = "txn-2"
        row.current_generation_id = "gen-2"
        row.publish_state = "publishing"
        session.commit()
    assert not task_db.cas_kpi_v7_publication(
        "task-pub",
        publish_epoch=1,
        transaction_id="txn-1",
        current_generation_id="gen-1",
        last_publish_commit_marker="stale-marker",
    )
    assert task_db.get_kpi_v7_publication_state("task-pub")["current_generation_id"] == "gen-2"
    assert task_db.cas_kpi_v7_publication(
        "task-pub",
        publish_epoch=2,
        transaction_id="txn-2",
        current_generation_id="gen-2",
        last_publish_commit_marker="marker-2",
    )
    state = task_db.get_kpi_v7_publication_state("task-pub")
    assert state is not None
    assert state["publish_state"] == "completed"
    assert state["last_publish_commit_marker"] == "marker-2"


def test_completed_purge_fence_requires_exact_run_identity(isolated_db: Path) -> None:
    task_db.mark_kpi_v7_purge_completed(
        "task-fence",
        job_id="job-1",
        run_id="run-1",
        run_epoch=3,
        request_fingerprint="fp",
    )
    assert task_db.has_kpi_v7_purge_fence("task-fence", run_id="run-1", run_epoch=3)
    assert not task_db.has_kpi_v7_purge_fence("task-fence", run_id="run-2", run_epoch=3)
    assert not task_db.has_kpi_v7_purge_fence("task-fence", run_id="run-1", run_epoch=4)
    # pending、其他 job_kind 或 completed_at 为空都不是 fence。
    with sqlite3.connect(isolated_db) as connection:
        connection.execute(
            "INSERT INTO task_data_purge_jobs "
            "(job_id, task_id, scope_key, job_kind, status, attempt_count, requested_at, started_at, "
            "completed_at, request_fingerprint, paths, run_id, run_epoch) VALUES "
            "('job-2','task-fence','kpi_v7','kpi_v7','running',1,'2026-01-01','2026-01-01',NULL,'fp','[]','run-9',9)"
        )
        connection.execute(
            "INSERT INTO task_data_purge_jobs "
            "(job_id, task_id, scope_key, job_kind, status, attempt_count, requested_at, started_at, "
            "completed_at, request_fingerprint, paths, run_id, run_epoch) VALUES "
            "('job-3','task-fence','task','task_data','completed',1,'2026-01-01','2026-01-01','2026-01-01','fp','[]','run-1',3)"
        )
        connection.execute(
            "INSERT INTO task_data_purge_jobs "
            "(job_id, task_id, scope_key, job_kind, status, attempt_count, requested_at, started_at, "
            "completed_at, request_fingerprint, paths, run_id, run_epoch) VALUES "
            "('job-4','task-fence','kpi_v7','kpi_v7','completed',1,'2026-01-01','2026-01-01',NULL,'fp','[]','run-5',5)"
        )
    assert not task_db.has_kpi_v7_purge_fence("task-fence", run_id="run-9", run_epoch=9)
    assert not task_db.has_kpi_v7_purge_fence("task-fence", run_id="run-5", run_epoch=5)


def test_bootstrap_preserves_retained_assets(isolated_db: Path) -> None:
    _seed_retained_assets()
    before = _snapshot_retained_assets()
    init_db()
    ensure_kpi_v7_schema(_engine(isolated_db))
    assert _snapshot_retained_assets() == before


def test_publication_state_orm_and_audit_bootstrap(isolated_db: Path) -> None:
    inspector = inspect(_engine(isolated_db))
    assert inspector.has_table("kpi_v7_task_publication_states")
    assert {"task_id", "publish_epoch", "transaction_id", "current_generation_id", "publish_state"} <= {
        column["name"] for column in inspector.get_columns("kpi_v7_task_publication_states")
    }
    assert inspector.has_table("kpi_v7_config_audits")
    with session_factory() as session:
        now = datetime.now(UTC)
        session.add(
            KpiV7ConfigAudit(
                audit_id="audit-1",
                entity_type="import",
                entity_id="import-1",
                action="create",
                actor="tester",
                source="manual",
                request_id="req-1",
                idempotency_operation="kpi_imports",
                request_fingerprint="fp",
                created_at=now,
            )
        )
        session.commit()
        row = session.get(KpiV7ConfigAudit, "audit-1")
        assert row is not None
        assert row.actor == "tester"
