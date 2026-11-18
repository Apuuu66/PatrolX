"""043 T003：KPI 点 generation 相关 ORM 生命周期契约（RED 测试）。

本轮只写失败测试，不写生产实现。覆盖 T007 将新增的七个 ORM 模型：
SchemaMigration、TaskKpiPointGeneration、TaskKpiPointFile、
TaskKpiMetricDailyAggregateV6、TaskKpiPointGenerationLock、
TaskKpiPointReadLease、TaskDataPurgeJob。

契约点：
- 各模型字段存在性、可空性、主键与默认值，及关键列类型/长度；
- generation 状态 CHECK（building/validated/active/superseded/failed/cleaned）；
- 每 scope（task_id, network_element_type, source_rule_code）至多一个 active；
- 文件 relative_path 在 generation scope 内唯一；
- 日聚合空周期双部分唯一索引（period_minutes NULL / NOT NULL 互不冲突）；
- 任务删除 DB 级联：generation/file/aggregate/lock/lease 全部清理；
- 四类台账不设置指向 tasks 的外键。

T016/T021 将在同文件继续补充状态机（building→validated→active→superseded→cleaned）
与锁/lease/purge 并发契约；本文件保留 T003 模型契约，并暴露可复用的构造 helper
（_add_task/_add_generation/_add_file/_add_aggregate/_add_lock/_add_lease）供后续扩展。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import Boolean, Date, create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

_NOW = datetime(2026, 11, 17, 8, 0, tzinfo=UTC)
_DATA_DATE = date(2026, 11, 17)
_TASK_ID = "task-kpi-point-models"
_NETWORK_TYPE = "UMF"
_RULE_CODE = "kpi.measurement_units"


def _point_models() -> SimpleNamespace:
    """惰性导入 043 新 ORM 模型；模型缺失时每个用例单独 RED。"""
    from app.models.db import (
        SchemaMigration,
        TaskDataPurgeJob,
        TaskKpiMetricDailyAggregateV6,
        TaskKpiPointFile,
        TaskKpiPointGeneration,
        TaskKpiPointGenerationLock,
        TaskKpiPointReadLease,
    )

    return SimpleNamespace(
        SchemaMigration=SchemaMigration,
        TaskKpiPointGeneration=TaskKpiPointGeneration,
        TaskKpiPointFile=TaskKpiPointFile,
        TaskKpiMetricDailyAggregateV6=TaskKpiMetricDailyAggregateV6,
        TaskKpiPointGenerationLock=TaskKpiPointGenerationLock,
        TaskKpiPointReadLease=TaskKpiPointReadLease,
        TaskDataPurgeJob=TaskDataPurgeJob,
    )


def _create_test_engine(path: Path) -> Engine:
    """独立临时 SQLite 引擎，连接级开启外键以验证 ON DELETE CASCADE。"""
    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


@pytest.fixture
def point_db(tmp_path: Path) -> Iterator[tuple[SimpleNamespace, Engine]]:
    """按当前 ORM 元数据建表，返回（模型命名空间, 引擎）。"""
    from app.models.db import Base

    models = _point_models()
    engine = _create_test_engine(tmp_path / "kpi-point-models.db")
    Base.metadata.create_all(engine)
    yield models, engine
    engine.dispose()


def _add_task(session: Session, task_id: str = _TASK_ID) -> None:
    from app.models.db import TaskRecord

    session.add(
        TaskRecord(
            task_id=task_id,
            name=task_id,
            mode="local",
            status="completed",
            trigger="api",
            package_file=f"{task_id}.zip",
            customer={},
            package_kind="inspection",
            stats={},
            created_at=_NOW,
        )
    )


def _add_generation(
    session: Session,
    models: SimpleNamespace,
    *,
    task_id: str = _TASK_ID,
    network_element_type: str = _NETWORK_TYPE,
    source_rule_code: str = _RULE_CODE,
    generation_id: str = "gen-0001",
    generation_seq: int = 1,
    status: str = "building",
    rule_version: str = "1.0.0",
) -> None:
    session.add(
        models.TaskKpiPointGeneration(
            generation_id=generation_id,
            task_id=task_id,
            network_element_type=network_element_type,
            source_rule_code=source_rule_code,
            owner_key=f"rule:{source_rule_code}",
            rule_version=rule_version,
            generation_seq=generation_seq,
            status=status,
            manifest_path=f"kpi/points/{generation_id}/manifest.json",
            manifest_digest="a" * 64,
            schema_version=1,
            created_at=_NOW,
        )
    )


def _add_file(
    session: Session,
    models: SimpleNamespace,
    *,
    generation_id: str,
    file_id: str = "file-0001",
    relative_path: str | None = None,
    task_id: str = _TASK_ID,
    network_element_type: str = _NETWORK_TYPE,
    source_rule_code: str = _RULE_CODE,
    measurement_unit_id: str = "MU-1",
    metric_resource_id: str = "ME-SUCCESS-RATE",
    data_date: date = _DATA_DATE,
) -> None:
    if relative_path is None:
        relative_path = f"kpi/points/{generation_id}/{file_id}/data_date={data_date.isoformat()}/part-00000.parquet"
    session.add(
        models.TaskKpiPointFile(
            file_id=file_id,
            generation_id=generation_id,
            task_id=task_id,
            network_element_type=network_element_type,
            source_rule_code=source_rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            partition_key=f"{measurement_unit_id}:{metric_resource_id}:{data_date.isoformat()}",
            data_date=data_date,
            relative_path=relative_path,
            sha256="b" * 64,
            byte_count=1024,
            row_count=128,
            row_group_count=1,
            created_at=_NOW,
        )
    )


def _add_aggregate(
    session: Session,
    models: SimpleNamespace,
    *,
    task_id: str = _TASK_ID,
    network_element_type: str = _NETWORK_TYPE,
    source_rule_code: str = _RULE_CODE,
    measurement_unit_id: str = "MU-1",
    metric_resource_id: str = "ME-SUCCESS-RATE",
    object_key: str = "__all__",
    period_minutes: int | None = 5,
    data_date: date = _DATA_DATE,
) -> None:
    session.add(
        models.TaskKpiMetricDailyAggregateV6(
            task_id=task_id,
            network_element_type=network_element_type,
            source_rule_code=source_rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            object_key=object_key,
            period_minutes=period_minutes,
            data_date=data_date,
            created_at=_NOW,
            updated_at=_NOW,
        )
    )


def _add_lock(
    session: Session,
    models: SimpleNamespace,
    *,
    task_id: str = _TASK_ID,
    network_element_type: str = _NETWORK_TYPE,
    source_rule_code: str = _RULE_CODE,
    scope_key: str = "lock-0001",
    owner_token: str = "owner-0001",
) -> None:
    session.add(
        models.TaskKpiPointGenerationLock(
            scope_key=scope_key,
            owner_token=owner_token,
            acquired_at=_NOW,
            heartbeat_at=_NOW,
            expires_at=datetime(2026, 11, 17, 9, 0, tzinfo=UTC),
            task_id=task_id,
            network_element_type=network_element_type,
            source_rule_code=source_rule_code,
        )
    )


def _add_lease(
    session: Session,
    models: SimpleNamespace,
    *,
    generation_id: str,
    lease_id: str = "lease-0001",
    task_id: str = _TASK_ID,
    owner_token: str = "reader-0001",
) -> None:
    session.add(
        models.TaskKpiPointReadLease(
            lease_id=lease_id,
            generation_id=generation_id,
            task_id=task_id,
            owner_token=owner_token,
            acquired_at=_NOW,
            heartbeat_at=_NOW,
            expires_at=datetime(2026, 11, 17, 9, 0, tzinfo=UTC),
        )
    )


# (字段, nullable, primary_key, has_default|None)
_MODEL_FIELD_CONTRACTS: dict[str, list[tuple[str, bool, bool, bool | None]]] = {
    "SchemaMigration": [
        ("migration_id", False, True, None),
        ("version", False, False, None),
        ("state", False, False, None),
        ("attempt_count", False, False, True),
        ("owner_token", True, False, None),
        ("lease_expires_at", True, False, None),
        ("before_inventory_counts", False, False, True),
        ("before_inventory_digest", True, False, None),
        ("after_inventory_counts", False, False, True),
        ("after_inventory_digest", True, False, None),
        ("database_bytes_before", True, False, None),
        ("database_bytes_after", True, False, None),
        ("freelist_count_before", True, False, None),
        ("freelist_count_after", True, False, None),
        ("last_error_code", True, False, None),
        ("started_at", True, False, None),
        ("updated_at", False, False, None),
        ("completed_at", True, False, None),
    ],
    "TaskKpiPointGeneration": [
        ("generation_id", False, True, None),
        ("task_id", False, False, None),
        ("network_element_type", False, False, None),
        ("source_rule_code", False, False, None),
        ("owner_key", False, False, None),
        ("rule_version", False, False, None),
        ("generation_seq", False, False, None),
        ("status", False, False, None),
        ("manifest_path", False, False, None),
        ("manifest_digest", False, False, None),
        ("schema_version", False, False, None),
        ("file_count", False, False, True),
        ("point_count", False, False, True),
        ("byte_count", False, False, True),
        ("min_measured_at", True, False, None),
        ("max_measured_at", True, False, None),
        ("failure_reason", True, False, None),
        ("files_purged_at", True, False, None),
        ("created_at", False, False, None),
        ("validated_at", True, False, None),
        ("activated_at", True, False, None),
        ("superseded_at", True, False, None),
        ("cleaned_at", True, False, None),
    ],
    "TaskKpiPointFile": [
        ("file_id", False, True, None),
        ("generation_id", False, False, None),
        ("task_id", False, False, None),
        ("network_element_type", False, False, None),
        ("source_rule_code", False, False, None),
        ("measurement_unit_id", False, False, None),
        ("metric_resource_id", False, False, None),
        ("partition_key", False, False, None),
        ("data_date", False, False, None),
        ("relative_path", False, False, None),
        ("sha256", False, False, None),
        ("byte_count", False, False, None),
        ("row_count", False, False, None),
        ("row_group_count", False, False, None),
        ("min_measured_at", True, False, None),
        ("max_measured_at", True, False, None),
        ("min_object_key", True, False, None),
        ("max_object_key", True, False, None),
        ("created_at", False, False, None),
        ("purged_at", True, False, None),
    ],
    "TaskKpiMetricDailyAggregateV6": [
        ("id", False, True, None),
        ("task_id", False, False, None),
        ("network_element_type", False, False, None),
        ("source_rule_code", False, False, None),
        ("measurement_unit_id", False, False, None),
        ("metric_resource_id", False, False, None),
        ("object_key", False, False, True),
        ("period_minutes", True, False, None),
        ("data_date", False, False, None),
        ("raw_row_count", False, False, True),
        ("point_count", False, False, True),
        ("valid_count", False, False, True),
        ("zero_value_count", False, False, True),
        ("empty_count", False, False, True),
        ("not_applicable_count", False, False, True),
        ("parse_error_count", False, False, True),
        ("non_finite_count", False, False, True),
        ("invalid_time_count", False, False, True),
        ("unreadable_count", False, False, True),
        ("has_unreadable", False, False, True),
        ("value_sum", True, False, None),
        ("value_min", True, False, None),
        ("value_max", True, False, None),
        ("value_latest", True, False, None),
        ("latest_point_order", True, False, None),
        ("first_valid_at", True, False, None),
        ("last_valid_at", True, False, None),
        ("numerator_sum", True, False, None),
        ("denominator_sum", True, False, None),
        ("numerator_count", False, False, True),
        ("denominator_count", False, False, True),
        ("paired_count", False, False, True),
        ("zero_denominator_count", False, False, True),
        ("both_zero_count", False, False, True),
        ("raw_value_sum", True, False, None),
        ("raw_value_weight_sum", True, False, None),
        ("raw_pair_count", False, False, True),
        ("source_files", False, False, True),
        ("primary_source_file", True, False, None),
        ("created_at", False, False, None),
        ("updated_at", False, False, None),
    ],
    "TaskKpiPointGenerationLock": [
        ("scope_key", False, True, None),
        ("owner_token", False, False, None),
        ("acquired_at", False, False, None),
        ("heartbeat_at", False, False, None),
        ("expires_at", False, False, None),
        ("task_id", False, False, None),
        ("network_element_type", False, False, None),
        ("source_rule_code", False, False, None),
    ],
    "TaskKpiPointReadLease": [
        ("lease_id", False, True, None),
        ("generation_id", False, False, None),
        ("task_id", False, False, None),
        ("owner_token", False, False, None),
        ("acquired_at", False, False, None),
        ("heartbeat_at", False, False, None),
        ("expires_at", False, False, None),
    ],
    "TaskDataPurgeJob": [
        ("job_id", False, True, None),
        ("task_id", False, False, None),
        ("scope_key", True, False, None),
        ("job_kind", False, False, None),
        ("status", False, False, None),
        ("attempt_count", False, False, True),
        ("requested_at", False, False, None),
        ("started_at", True, False, None),
        ("completed_at", True, False, None),
        ("next_retry_at", True, False, None),
        ("error_code", True, False, None),
        ("request_fingerprint", False, False, None),
        ("paths", False, False, True),
    ],
}

_MODEL_TABLE_NAMES = {
    "SchemaMigration": "schema_migrations",
    "TaskKpiPointGeneration": "task_kpi_point_generations",
    "TaskKpiPointFile": "task_kpi_point_files",
    "TaskKpiMetricDailyAggregateV6": "task_kpi_metric_daily_aggregates_v6",
    "TaskKpiPointGenerationLock": "task_kpi_point_generation_locks",
    "TaskKpiPointReadLease": "task_kpi_point_read_leases",
    "TaskDataPurgeJob": "task_data_purge_jobs",
}

# (模型名, 外键列, 被引用表)；锁表通过 task_id FK 直接级联，lease 经 generation 传递级联。
_FK_CASCADE_CONTRACTS = (
    ("TaskKpiPointGeneration", "task_id", "tasks"),
    ("TaskKpiPointFile", "generation_id", "task_kpi_point_generations"),
    ("TaskKpiMetricDailyAggregateV6", "task_id", "tasks"),
    ("TaskKpiPointGenerationLock", "task_id", "tasks"),
    ("TaskKpiPointReadLease", "generation_id", "task_kpi_point_generations"),
)


@pytest.mark.parametrize("model_name", list(_MODEL_FIELD_CONTRACTS))
def test_model_field_contract(point_db, model_name: str) -> None:
    """每个模型必须落在契约表名，且字段的可空性/主键/默认值符合数据模型。"""
    models, _engine = point_db
    model = getattr(models, model_name)
    assert model.__tablename__ == _MODEL_TABLE_NAMES[model_name]
    table = model.__table__
    for field, nullable, primary_key, has_default in _MODEL_FIELD_CONTRACTS[model_name]:
        column = table.c[field]
        assert column.nullable is nullable, f"{model_name}.{field} nullable={column.nullable}"
        assert bool(column.primary_key) is primary_key, f"{model_name}.{field} primary_key={column.primary_key}"
        if has_default is not None:
            assert (column.default is not None) is has_default, f"{model_name}.{field} default"


def test_critical_column_types_and_lengths(point_db) -> None:
    """摘要/指纹必须是 64 位定长文本；日期与布尔字段类型固定。"""
    models, _engine = point_db
    migration_table = models.SchemaMigration.__table__
    assert migration_table.c.before_inventory_digest.type.length == 64
    assert migration_table.c.after_inventory_digest.type.length == 64

    generation_table = models.TaskKpiPointGeneration.__table__
    assert generation_table.c.manifest_digest.type.length == 64

    file_table = models.TaskKpiPointFile.__table__
    assert file_table.c.sha256.type.length == 64

    job_table = models.TaskDataPurgeJob.__table__
    assert job_table.c.request_fingerprint.type.length == 64

    aggregate_table = models.TaskKpiMetricDailyAggregateV6.__table__
    assert isinstance(aggregate_table.c.data_date.type, Date)
    assert isinstance(aggregate_table.c.has_unreadable.type, Boolean)


@pytest.mark.parametrize("model_name,column_name,referred_table", _FK_CASCADE_CONTRACTS)
def test_foreign_key_cascade_contract(point_db, model_name: str, column_name: str, referred_table: str) -> None:
    """任务派生表必须声明 ON DELETE CASCADE，保证任务删除 DB 级联成立。"""
    models, _engine = point_db
    model = getattr(models, model_name)
    foreign_keys = list(model.__table__.c[column_name].foreign_keys)
    assert len(foreign_keys) == 1, f"{model_name}.{column_name} 应恰好有一个外键"
    foreign_key = foreign_keys[0]
    assert foreign_key.column.table.name == referred_table
    assert foreign_key.ondelete == "CASCADE"


def test_schema_migration_state_check_and_defaults(point_db) -> None:
    """schema_migrations.state 必须受 CHECK 约束，且默认计数/JSON 字段落库。"""
    models, engine = point_db
    with Session(bind=engine) as session:
        session.add(
            models.SchemaMigration(
                migration_id="043_kpi_point_file_store_v1",
                version=1,
                state="requested",
                updated_at=_NOW,
            )
        )
        session.commit()
        row = session.get(models.SchemaMigration, "043_kpi_point_file_store_v1")
        assert row.attempt_count == 0
        assert row.before_inventory_counts == {}
        assert row.after_inventory_counts == {}
        assert row.started_at is None
        assert row.completed_at is None

    with Session(bind=engine) as session:
        session.add(
            models.SchemaMigration(
                migration_id="043_kpi_point_file_store_v1",
                version=1,
                state="bogus",
                updated_at=_NOW,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_generation_status_check_rejects_unknown_status(point_db) -> None:
    """generation.status 只允许六个状态值之一，未知值触发 CHECK。"""
    models, engine = point_db
    with Session(bind=engine) as session:
        _add_task(session)
        session.flush()
        _add_generation(session, models, status="bogus")
        with pytest.raises(IntegrityError):
            session.commit()


def test_one_active_generation_per_scope(point_db) -> None:
    """同一 scope（task, 网元类型, 来源规则）最多一个 active generation。"""
    models, engine = point_db
    with Session(bind=engine) as session:
        _add_task(session)
        session.flush()
        _add_generation(session, models, generation_id="gen-1", generation_seq=1, status="active")
        session.commit()

    with Session(bind=engine) as session:
        _add_generation(session, models, generation_id="gen-2", generation_seq=2, status="active")
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # 不同 scope（网元类型不同）可并行 active
    with Session(bind=engine) as session:
        _add_generation(
            session,
            models,
            generation_id="gen-3",
            generation_seq=1,
            network_element_type="CSP",
            status="active",
        )
        session.commit()

    # 正常替换路径：旧 active 置 superseded 后新 generation 才能激活
    with Session(bind=engine) as session:
        gen1 = session.get(models.TaskKpiPointGeneration, "gen-1")
        gen1.status = "superseded"
        gen1.superseded_at = _NOW
        session.commit()

    with Session(bind=engine) as session:
        _add_generation(session, models, generation_id="gen-2", generation_seq=2, status="active")
        session.commit()


def test_file_relative_path_unique_within_generation_scope(point_db) -> None:
    """同一 generation 内 relative_path 唯一；跨 generation 允许重复路径。"""
    models, engine = point_db
    duplicate_path = f"kpi/points/gen-1/file-1/data_date={_DATA_DATE.isoformat()}/part-00000.parquet"

    # 任务与 generation 先独立提交，避免后续失败事务回滚带走父行
    with Session(bind=engine) as session:
        _add_task(session)
        session.flush()
        _add_generation(session, models, generation_id="gen-1", status="active")
        session.commit()

    with Session(bind=engine) as session:
        _add_file(session, models, generation_id="gen-1", file_id="file-1", relative_path=duplicate_path)
        _add_file(session, models, generation_id="gen-1", file_id="file-2", relative_path=duplicate_path)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # 同一路径出现在不同 generation 下合法
    with Session(bind=engine) as session:
        _add_generation(session, models, generation_id="gen-2", generation_seq=2, status="validated")
        session.flush()
        _add_file(session, models, generation_id="gen-2", file_id="file-1", relative_path=duplicate_path)
        session.commit()


def test_daily_aggregate_uniqueness_with_null_and_not_null_period(point_db) -> None:
    """日聚合按任务×网元×规则×单元×指标×对象×日期唯一，空周期与非空周期互不冲突。"""
    models, engine = point_db
    with Session(bind=engine) as session:
        _add_task(session)
        session.flush()
        _add_aggregate(session, models, period_minutes=5)
        session.commit()

    with Session(bind=engine) as session:
        _add_aggregate(session, models, period_minutes=5)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # 同一键下 period_minutes=NULL 与 NOT NULL 可共存
    with Session(bind=engine) as session:
        _add_aggregate(session, models, period_minutes=None)
        session.commit()

    with Session(bind=engine) as session:
        _add_aggregate(session, models, period_minutes=None)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    with Session(bind=engine) as session:
        rows = session.query(models.TaskKpiMetricDailyAggregateV6).all()
        assert len(rows) == 2
        assert {row.period_minutes for row in rows} == {5, None}


def test_task_delete_cascades_all_derived_kpi_rows(point_db) -> None:
    """删除任务必须级联清空 generation/file/aggregate/lock/lease；台账行不受影响。"""
    models, engine = point_db
    from app.models.db import InventoryParseResult, TaskRecord

    with Session(bind=engine) as session:
        _add_task(session, task_id="task-a")
        _add_task(session, task_id="task-b")
        session.flush()
        _add_generation(session, models, task_id="task-a", generation_id="gen-a1", status="active")
        _add_generation(session, models, task_id="task-b", generation_id="gen-b1", status="active")
        session.flush()
        _add_file(session, models, task_id="task-a", generation_id="gen-a1", file_id="file-a1")
        _add_aggregate(session, models, task_id="task-a")
        _add_lock(session, models, task_id="task-a", scope_key="lock-a")
        _add_lease(session, models, task_id="task-a", generation_id="gen-a1", lease_id="lease-a1")
        session.add(
            InventoryParseResult(
                task_id="task-a",
                package_kind="inspection",
                status="ok",
                parser_id="parser-1",
                parser_version="1",
                schema_version=1,
                site_status="ok",
                site_source="package",
                province="P",
                operator="O",
                device_status="ok",
                version_status="ok",
                source_files=[],
                conflicts=[],
                errors=[],
                snapshot={},
                created_at=_NOW,
                updated_at=_NOW,
            )
        )
        session.commit()

        task_a = session.get(TaskRecord, "task-a")
        session.delete(task_a)
        session.commit()

        # task-a 的派生数据全部消失
        assert session.get(models.TaskKpiPointGeneration, "gen-a1") is None
        assert session.get(models.TaskKpiPointFile, "file-a1") is None
        assert session.get(models.TaskKpiPointGenerationLock, "lock-a") is None
        assert session.get(models.TaskKpiPointReadLease, "lease-a1") is None
        assert session.query(models.TaskKpiMetricDailyAggregateV6).filter_by(task_id="task-a").count() == 0

        # task-b 不受影响；台账行保留
        assert session.get(models.TaskKpiPointGeneration, "gen-b1") is not None
        assert session.get(InventoryParseResult, "task-a") is not None


def test_inventory_tables_have_no_foreign_key_to_tasks(point_db) -> None:
    """四类台账的 task_id 只是普通字符串，不得建立指向 tasks 的外键。"""
    _models, engine = point_db
    inspector = inspect(engine)
    for table in (
        "inventory_devices",
        "inventory_observations",
        "inventory_parse_results",
        "inventory_change_audits",
    ):
        for foreign_key in inspector.get_foreign_keys(table):
            assert foreign_key["referred_table"] != "tasks", f"{table} 不应引用 tasks"


def test_task_data_purge_job_minimal_insert_applies_defaults(point_db) -> None:
    """purge job 最小插入即可落库，计数/路径/错误码保持默认。"""
    models, engine = point_db
    with Session(bind=engine) as session:
        session.add(
            models.TaskDataPurgeJob(
                job_id="job-0001",
                task_id=_TASK_ID,
                job_kind="task_data",
                status="pending",
                requested_at=_NOW,
                request_fingerprint="c" * 64,
            )
        )
        session.commit()
        job = session.get(models.TaskDataPurgeJob, "job-0001")
        assert job.attempt_count == 0
        assert job.paths == []
        assert job.scope_key is None
        assert job.started_at is None
        assert job.completed_at is None
        assert job.error_code is None
