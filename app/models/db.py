"""SQLAlchemy 任务元数据模型（在线模式；结果数据仍在 output/ 文件）。"""

from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from app.core.config import settings

SQLITE_BUSY_TIMEOUT_SECONDS = 30

_initialized_schema_signatures: dict[Path, tuple[int, int, int]] = {}
_init_db_lock = Lock()


class Base(DeclarativeBase):
    pass


class TaskRecord(Base):
    __tablename__ = "tasks"

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    trigger: Mapped[str] = mapped_column(String(16))
    package_file: Mapped[str] = mapped_column(String(512))
    customer: Mapped[dict] = mapped_column(JSON, default=dict)
    package_kind: Mapped[str] = mapped_column(String(32), default="inspection", index=True)
    rule_network_element_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    package_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preparation: Mapped[dict | None] = mapped_column(JSON, nullable=True)


def _sqlite_path() -> Path:
    """返回按项目根解析后的 SQLite 路径。"""
    return settings.resolved(settings.sqlite_path)


def _create_sqlite_engine(path: Path) -> Engine:
    """创建统一配置的 SQLite 引擎，避免并发写短暂重叠时立即失败。"""
    return create_engine(
        f"sqlite:///{path}",
        connect_args={
            "check_same_thread": False,
            "timeout": SQLITE_BUSY_TIMEOUT_SECONDS,
        },
    )


def _sqlite_schema_signature(path: Path, engine: Engine) -> tuple[int, int, int]:
    """返回用于判断同一数据库是否已完整初始化的轻量签名。"""
    stat = path.stat()
    with engine.connect() as connection:
        schema_version = int(connection.execute(text("PRAGMA schema_version")).scalar_one())
    return stat.st_dev, stat.st_ino, schema_version


def session_factory() -> Session:
    """按当前 settings 创建会话，保证测试环境切换 SQLite 生效。"""
    engine = _create_sqlite_engine(_sqlite_path())
    return Session(bind=engine, autoflush=False, expire_on_commit=False)


def runtime_sqlite_engine() -> Engine:
    """按当前运行配置创建统一参数的 SQLite 引擎。"""
    return _create_sqlite_engine(_sqlite_path())


def init_db() -> None:
    """初始化当前 v7 schema，并按固定 manifest 幂等清理旧 KPI 表。"""
    path = _sqlite_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _init_db_lock:
        engine = _create_sqlite_engine(path)
        try:
            schema_initialized = False
            if path.is_file():
                signature = _sqlite_schema_signature(path, engine)
                if _initialized_schema_signatures.get(path) == signature:
                    schema_initialized = True
            if not schema_initialized:
                with engine.begin() as connection:
                    connection.execute(text("PRAGMA journal_mode=WAL"))
                _rebuild_legacy_task_table(engine)
                _rebuild_legacy_inventory_tables(engine)
                Base.metadata.create_all(engine)
                _ensure_task_columns(engine)
                _ensure_inventory_device_columns(engine)
                _ensure_inventory_observation_columns(engine)
                _initialized_schema_signatures[path] = _sqlite_schema_signature(path, engine)

            # 044 是旧 KPI 破坏性清理；快路径后仍需查询迁移状态并幂等续跑。
            _drop_legacy_kpi_tables(engine)
            ensure_kpi_v7_schema(engine)
            ensure_kpi_v8_schema(engine)
            _initialized_schema_signatures[path] = _sqlite_schema_signature(path, engine)
        except Exception:
            _initialized_schema_signatures.pop(path, None)
            raise
        finally:
            engine.dispose()


_LEGACY_KPI_DROP_GROUPS = (
    ("task_kpi_point_files", "task_kpi_point_read_leases"),
    ("task_kpi_point_generation_locks", "task_kpi_point_generations"),
    (
        "task_kpi_metric_daily_aggregates_v6",
        "task_kpi_metric_results_v6",
        "task_kpi_scope_items",
        "task_kpi_scope_snapshots",
    ),
    (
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
    ),
    (
        "kpi_v6_measurement_bindings",
        "kpi_v6_measurement_derived",
        "kpi_v6_measurement_resources",
        "kpi_v6_measurement_units",
        "kpi_v6_metric_maintenance_configs",
    ),
    ("task_kpi_points", "task_kpi_points_v6"),
)


def _drop_legacy_kpi_tables(engine: Engine) -> None:
    """只按 25 个固定名称清理旧表；禁止动态匹配，迁移记录幂等。"""
    inspector = inspect(engine)
    if not inspector.has_table("schema_migrations"):
        SchemaMigration.__table__.create(bind=engine, checkfirst=True)

    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.commit()
        connection.execute(text("BEGIN IMMEDIATE"))
        try:
            for group in _LEGACY_KPI_DROP_GROUPS:
                for table_name in group:
                    if inspector.has_table(table_name):
                        connection.execute(text(f'DROP TABLE IF EXISTS "{table_name}"'))
            foreign_key_violations = connection.execute(text("PRAGMA foreign_key_check")).fetchall()
            if foreign_key_violations:
                raise RuntimeError(f"foreign_key_check_failed: {foreign_key_violations}")
            connection.execute(
                text(
                    "INSERT OR IGNORE INTO schema_migrations "
                    "(migration_id, version, state, attempt_count, "
                    "before_inventory_counts, after_inventory_counts, updated_at) "
                    "VALUES (:migration_id, 44, 'completed', 0, '{}', '{}', :updated_at)"
                ),
                {"migration_id": "044_drop_legacy_kpi_tables_v7", "updated_at": datetime.now(UTC)},
            )
            connection.execute(
                text(
                    "UPDATE schema_migrations "
                    "SET state = 'completed', completed_at = :completed_at, updated_at = :updated_at "
                    "WHERE migration_id = :migration_id AND state <> 'completed'"
                ),
                {
                    "migration_id": "044_drop_legacy_kpi_tables_v7",
                    "completed_at": datetime.now(UTC),
                    "updated_at": datetime.now(UTC),
                },
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise


def ensure_kpi_v7_schema(engine: Engine) -> None:
    """创建 v7 长期表并幂等写入固定测量单元/附加标签。"""
    from app.models.db import (  # local import keeps module initialization order simple
        KpiV7Baseline,
        KpiV7BaselineRevision,
        KpiV7ConfigAudit,
        KpiV7IdempotencyRecord,
        KpiV7MeasurementBinding,
        KpiV7MeasurementObject,
        KpiV7MeasurementUnit,
        KpiV7MetricDefinition,
        KpiV7MetricTag,
        KpiV7TagDefinition,
        KpiV7TaskPublicationState,
    )

    v7_tables = [
        KpiV7MeasurementUnit.__table__,
        KpiV7MeasurementObject.__table__,
        KpiV7MetricDefinition.__table__,
        KpiV7MeasurementBinding.__table__,
        KpiV7TagDefinition.__table__,
        KpiV7MetricTag.__table__,
        KpiV7Baseline.__table__,
        KpiV7BaselineRevision.__table__,
        KpiV7ConfigAudit.__table__,
        KpiV7IdempotencyRecord.__table__,
        KpiV7TaskPublicationState.__table__,
    ]
    Base.metadata.create_all(engine, tables=v7_tables)
    _ensure_task_data_purge_v7_columns(engine)
    _ensure_kpi_v7_call_unit_constraints(engine)
    now = datetime.now(UTC)
    with Session(bind=engine) as session:
        for unit_id, unit_type, name_zh, name_en in (
            ("pod_metric_unit", "POD", "Pod 指标测量单元", "Pod Metric Unit"),
            ("container_metric_unit", "CONTAINER", "Container 指标测量单元", "Container Metric Unit"),
            (
                "call_session_api_statistics",
                "CALL",
                "呼叫会话 API 测量单元",
                "Call Session API Metric Unit",
            ),
        ):
            if session.get(KpiV7MeasurementUnit, unit_id) is None:
                session.add(
                    KpiV7MeasurementUnit(
                        measurement_unit_id=unit_id,
                        unit_type=unit_type,
                        name_zh=name_zh,
                        name_en=name_en,
                        inspection_enabled=True,
                        revision=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
        tags = (
            ("tag_team_focus", "team_focus", "团队关注", "团队重点关注指标", "#1677FF", 10),
            ("tag_media", "media", "媒体", "媒体相关指标", "#13C2C2", 20),
            ("tag_core_metric", "core_metric", "核心指标", "核心指标", "#722ED1", 30),
            ("tag_on_call", "on_call", "值班关注", "值班关注指标", "#FA8C16", 40),
        )
        for tag_id, code, name, description, color, order in tags:
            if session.get(KpiV7TagDefinition, tag_id) is None:
                session.add(
                    KpiV7TagDefinition(
                        tag_id=tag_id,
                        tag_code=code,
                        name=name,
                        description=description,
                        color=color,
                        state="active",
                        system_seeded=True,
                        sort_order=order,
                        revision=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
        session.commit()

    from app.services.kpi_v7.call_metrics import ensure_call_session_metrics

    ensure_call_session_metrics(engine)


def _ensure_kpi_v7_call_unit_constraints(engine: Engine) -> None:
    """旧库测量单元约束只支持两单元时，按新模型重建并保留既有配置。"""

    inspector = inspect(engine)
    if not inspector.has_table(KpiV7MeasurementUnit.__tablename__):
        return
    rows = inspector.get_check_constraints(KpiV7MeasurementUnit.__tablename__)
    constraints = {str(item["name"]): str(item.get("sql") or "") for item in rows}
    old_unit_id = constraints.get("ck_kpi_v7_unit_id", "")
    old_unit_type = constraints.get("ck_kpi_v7_unit_type", "")
    old_unit_pair = constraints.get("ck_kpi_v7_unit_pair", "")
    needs_rebuild = (
        "call_session_api_statistics" not in old_unit_id
        or "CALL" not in old_unit_type
        or "call_session_api_statistics" not in old_unit_pair
    )
    if needs_rebuild:
        _rebuild_kpi_v7_measurement_unit_table(engine)


def _rebuild_kpi_v7_measurement_unit_table(engine: Engine) -> None:
    """按新约束重建测量单元表；保留子表外键指向原表名。"""

    table_name = KpiV7MeasurementUnit.__tablename__
    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=OFF"))
        connection.execute(text("PRAGMA legacy_alter_table=ON"))
        connection.commit()
        connection.execute(text(f"DROP TABLE IF EXISTS {table_name}_legacy"))
        connection.execute(text(f"ALTER TABLE {table_name} RENAME TO {table_name}_legacy"))

    KpiV7MeasurementUnit.__table__.create(engine)
    legacy_columns = {column["name"] for column in inspect(engine).get_columns(f"{table_name}_legacy")}
    columns = [name for name in KpiV7MeasurementUnit.__table__.columns.keys() if name in legacy_columns]
    names = ", ".join(columns)
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO {table_name} ({names}) SELECT {names} FROM {table_name}_legacy"))
        connection.execute(text(f"DROP TABLE {table_name}_legacy"))
        connection.execute(text("PRAGMA legacy_alter_table=OFF"))
        connection.execute(text("PRAGMA foreign_keys=ON"))


def _ensure_task_data_purge_v7_columns(engine: Engine) -> None:
    """为清理任务表补充 v7 run 栅栏字段。"""
    inspector = inspect(engine)
    if not inspector.has_table(TaskDataPurgeJob.__tablename__):
        return
    existing = {column["name"] for column in inspector.get_columns(TaskDataPurgeJob.__tablename__)}
    with engine.begin() as connection:
        if "run_id" not in existing:
            connection.execute(text("ALTER TABLE task_data_purge_jobs ADD COLUMN run_id VARCHAR(64)"))
        if "run_epoch" not in existing:
            connection.execute(text("ALTER TABLE task_data_purge_jobs ADD COLUMN run_epoch INTEGER DEFAULT 0"))


def _rebuild_legacy_task_table(engine: Engine) -> None:
    """旧任务表包含 system_id 时，按当前模型重建并保留交集字段。"""
    inspector = inspect(engine)
    table_name = TaskRecord.__tablename__
    if not inspector.has_table(table_name):
        return
    if "system_id" not in {column["name"] for column in inspector.get_columns(table_name)}:
        return
    _ensure_task_columns(engine)
    _rebuild_table(engine, TaskRecord)


def _rebuild_legacy_inventory_tables(engine: Engine) -> None:
    """重建旧台账表，解决观测 task_id 唯一约束和审计可空字段迁移。"""
    inspector = inspect(engine)
    observation_table = InventoryObservation.__tablename__
    audit_table = InventoryChangeAudit.__tablename__
    rebuild_observation = False
    if inspector.has_table(observation_table):
        indexes = inspector.get_indexes(observation_table)
        rebuild_observation = any(index.get("unique") and index.get("column_names") == ["task_id"] for index in indexes)

    rebuild_audit = False
    if inspector.has_table(audit_table):
        columns = {column["name"]: column for column in inspector.get_columns(audit_table)}
        rebuild_audit = any(not columns.get(name, {}).get("nullable", True) for name in ("task_id", "observation_id"))

    if rebuild_observation:
        _rebuild_table(engine, InventoryObservation)
        inspector = inspect(engine)
    if rebuild_audit:
        _rebuild_table(engine, InventoryChangeAudit)


def _rebuild_table(engine: Engine, model: type[Base]) -> None:  # type: ignore[type-arg]
    """按当前模型重建一张 SQLite 表并复制交集字段。"""
    table_name = model.__tablename__
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table_name} RENAME TO {table_name}_legacy"))
        for index in inspect(connection).get_indexes(f"{table_name}_legacy"):
            name = str(index["name"])
            if not name.startswith("sqlite_autoindex_"):
                connection.execute(text(f"DROP INDEX IF EXISTS {name}"))

    model.__table__.create(engine)
    legacy_columns = {column["name"] for column in inspect(engine).get_columns(f"{table_name}_legacy")}
    columns = [name for name in model.__table__.columns.keys() if name in legacy_columns]
    names = ", ".join(columns)
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO {table_name} ({names}) SELECT {names} FROM {table_name}_legacy"))
        connection.execute(text(f"DROP TABLE {table_name}_legacy"))


def _ensure_inventory_device_columns(engine: Engine) -> None:
    """为旧设备表补充台账维护字段。"""
    table = InventoryDevice.__tablename__
    if not inspect(engine).has_table(table):
        return
    existing = {column["name"] for column in inspect(engine).get_columns(table)}
    wanted = {
        "remark": "TEXT",
        "created_by": "VARCHAR(64)",
        "updated_by": "VARCHAR(64)",
    }
    with engine.begin() as connection:
        for name, ddl in wanted.items():
            if name not in existing:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _ensure_inventory_observation_columns(engine: Engine) -> None:
    """为旧观测表补充执行时间来源列；旧行按任务完成时间语义取值。"""
    table = InventoryObservation.__tablename__
    if not inspect(engine).has_table(table):
        return
    existing = {column["name"] for column in inspect(engine).get_columns(table)}
    wanted = {
        "time_source": "VARCHAR(16) NOT NULL DEFAULT 'task'",
        "time_source_reason": "VARCHAR(32)",
    }
    with engine.begin() as connection:
        for name, ddl in wanted.items():
            if name not in existing:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _ensure_task_columns(engine: Engine) -> None:
    """为旧任务表补充台账包类型与运行留存字段；旧行新列保持 NULL。"""
    if not inspect(engine).has_table(TaskRecord.__tablename__):
        return
    existing = {column["name"] for column in inspect(engine).get_columns(TaskRecord.__tablename__)}
    wanted = {
        "package_kind": "VARCHAR(32) NOT NULL DEFAULT 'inspection'",
        "rule_network_element_type": "VARCHAR(32)",
        "last_run_at": "DATETIME",
        "duration_ms": "INTEGER",
        "package_checksum": "VARCHAR(64)",
        "preparation": "JSON",
    }
    with engine.begin() as connection:
        for name, ddl in wanted.items():
            if name not in existing:
                connection.execute(text(f"ALTER TABLE {TaskRecord.__tablename__} ADD COLUMN {name} {ddl}"))


class InventoryDevice(Base):
    """局点设备台账当前状态；设备身份由省份和规范化设备名确定。"""

    __tablename__ = "inventory_devices"
    __table_args__ = (UniqueConstraint("province", "device_key", name="uq_inventory_device_province_key"),)

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    device_key: Mapped[str] = mapped_column(String(64), index=True)
    province: Mapped[str] = mapped_column(String(64), index=True)
    current_device_name: Mapped[str] = mapped_column(String(256))
    current_site_key: Mapped[str] = mapped_column(String(160), index=True)
    current_operator: Mapped[str] = mapped_column(String(64))
    current_version_raw: Mapped[str | None] = mapped_column(String(256), nullable=True)
    current_version_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_version_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    current_observation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    latest_task_id: Mapped[str] = mapped_column(String(64))
    latest_status: Mapped[str] = mapped_column(String(32), default="archived")
    observation_count: Mapped[int] = mapped_column(Integer, default=0)
    site_change_count: Mapped[int] = mapped_column(Integer, default=0)
    has_site_conflict: Mapped[bool] = mapped_column(Boolean, default=False)
    remark: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InventoryObservation(Base):
    """一次任务对一台设备的当前生效观测；重跑覆盖并保留审计。"""

    __tablename__ = "inventory_observations"

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("inventory_devices.device_id"), index=True)
    province: Mapped[str] = mapped_column(String(64), index=True)
    operator: Mapped[str] = mapped_column(String(64), index=True)
    site_key: Mapped[str] = mapped_column(String(160), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    time_source: Mapped[str] = mapped_column(String(16), default="task", index=True)
    time_source_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    task_status: Mapped[str] = mapped_column(String(32), default="completed")
    device_name: Mapped[str] = mapped_column(String(256))
    identity_status: Mapped[str] = mapped_column(String(32), default="ok")
    version_status: Mapped[str] = mapped_column(String(32), index=True)
    raw_version: Mapped[str | None] = mapped_column(String(256), nullable=True)
    version_key: Mapped[str | None] = mapped_column(String(256), nullable=True)
    version_source_files: Mapped[list] = mapped_column(JSON, default=list)
    device_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InventoryParseResult(Base):
    """任务级台账解析证据；与可重建的 inventory.json 互为快照。"""

    __tablename__ = "inventory_parse_results"

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    package_kind: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    parser_id: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(32))
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    site_status: Mapped[str] = mapped_column(String(32))
    site_source: Mapped[str] = mapped_column(String(32))
    site_key: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    province: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operator: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_status: Mapped[str] = mapped_column(String(32), index=True)
    version_status: Mapped[str] = mapped_column(String(32), index=True)
    source_files: Mapped[list] = mapped_column(JSON, default=list)
    conflicts: Mapped[list] = mapped_column(JSON, default=list)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InventoryChangeAudit(Base):
    """台账观测新增、覆盖或退役的追加审计。"""

    __tablename__ = "inventory_change_audits"

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True)
    observation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(32), index=True)
    before_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiRuleAssignmentState(Base):
    """单条业务规则的归属集合 revision。"""

    __tablename__ = "kpi_rule_assignment_states"

    rule_code: Mapped[str] = mapped_column(String(128), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    assignment_state: Mapped[str] = mapped_column(String(16), default="unassigned")
    updated_by: Mapped[str] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiRuleNetworkAssignment(Base):
    """业务规则到网元类型的运行时归属。"""

    __tablename__ = "kpi_rule_network_assignments"
    __table_args__ = (UniqueConstraint("rule_code", "network_element_type", name="uq_kpi_rule_network_assignment"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    rule_code: Mapped[str] = mapped_column(String(128), index=True)
    network_element_type: Mapped[str] = mapped_column(String(32), index=True)
    rule_revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiRuleAssignmentGlobalState(Base):
    """规则归属全局 revision；单行固定为 1。"""

    __tablename__ = "kpi_rule_assignment_global_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiRuleAssignmentAudit(Base):
    """规则归属变更追加审计。"""

    __tablename__ = "kpi_rule_assignment_audits"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_kpi_rule_assignment_audit_idempotency"),)

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    rule_code: Mapped[str] = mapped_column(String(128), index=True)
    before_network_element_types: Mapped[list] = mapped_column(JSON, default=list)
    after_network_element_types: Mapped[list] = mapped_column(JSON, default=list)
    rule_revision: Mapped[int] = mapped_column(Integer)
    global_revision: Mapped[int] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(32))
    result: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskRuleScopeSnapshot(Base):
    """任务启动时冻结的普通规则范围。"""

    __tablename__ = "task_rule_scope_snapshots"

    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.task_id"), primary_key=True)
    network_element_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    assignment_revision: Mapped[int] = mapped_column(Integer)
    registry_fingerprint: Mapped[str] = mapped_column(String(64))
    trigger: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    snapshot_state: Mapped[str] = mapped_column(String(16), default="frozen")


class TaskRuleScopeItem(Base):
    """任务规则快照中的单条规则。"""

    __tablename__ = "task_rule_scope_items"
    __table_args__ = (UniqueConstraint("task_id", "rule_code", name="uq_task_rule_scope_item"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.task_id"), index=True)
    rule_code: Mapped[str] = mapped_column(String(128))
    rule_version: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(32))
    priority: Mapped[int] = mapped_column(Integer)
    execution_order: Mapped[int] = mapped_column(Integer)
    assignment_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)


class SchemaMigration(Base):
    """持久化破坏性迁移状态，避免 init_db() 的 schema signature 快路径跳过未完成迁移。"""

    __tablename__ = "schema_migrations"
    __table_args__ = (
        CheckConstraint(
            "state IN ('requested', 'inventory_verified_before', 'dropped', 'checkpointed', "
            "'vacuumed', 'inventory_verified_after', 'completed')",
            name="ck_schema_migration_state",
        ),
    )

    migration_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(32))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    owner_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    before_inventory_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    before_inventory_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    after_inventory_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    after_inventory_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    database_bytes_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    database_bytes_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    freelist_count_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    freelist_count_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaskDataPurgeJob(Base):
    """统一记录任务派生物理清理。"""

    __tablename__ = "task_data_purge_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    scope_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    job_kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    paths: Mapped[list] = mapped_column(JSON, default=list)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_epoch: Mapped[int] = mapped_column(Integer, default=0)


class KpiV7MeasurementUnit(Base):
    __tablename__ = "kpi_v7_measurement_units"
    __table_args__ = (
        CheckConstraint(
            "measurement_unit_id IN ('pod_metric_unit','container_metric_unit','call_session_api_statistics')",
            name="ck_kpi_v7_unit_id",
        ),
        CheckConstraint("unit_type IN ('POD','CONTAINER','CALL')", name="ck_kpi_v7_unit_type"),
        CheckConstraint(
            "(measurement_unit_id = 'pod_metric_unit' AND unit_type = 'POD') OR "
            "(measurement_unit_id = 'container_metric_unit' AND unit_type = 'CONTAINER') OR "
            "(measurement_unit_id = 'call_session_api_statistics' AND unit_type = 'CALL')",
            name="ck_kpi_v7_unit_pair",
        ),
    )

    measurement_unit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    unit_type: Mapped[str] = mapped_column(String(16))
    name_zh: Mapped[str] = mapped_column(String(128))
    name_en: Mapped[str] = mapped_column(String(128))
    inspection_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7MeasurementObject(Base):
    __tablename__ = "kpi_v7_measurement_objects"

    measurement_unit_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kpi_v7_measurement_units.measurement_unit_id", ondelete="RESTRICT"), primary_key=True
    )
    object_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(256))
    source: Mapped[str] = mapped_column(String(16))
    origin_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_file: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7MetricDefinition(Base):
    __tablename__ = "kpi_v7_metric_definitions"
    __table_args__ = (
        UniqueConstraint("metric_id", name="uq_kpi_v7_metric_id"),
        CheckConstraint(
            "primary_behavior IN ('display_only','success_rate','failure_count','cpu_guard','memory_guard')",
            name="ck_kpi_v7_primary_behavior",
        ),
        CheckConstraint("lifecycle_state IN ('pending','confirmed','conflict','ignored')", name="ck_kpi_v7_lifecycle"),
        CheckConstraint("unit_code IN ('percent','count','bytes','millicores','unknown')", name="ck_kpi_v7_unit_code"),
    )

    metric_definition_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    metric_id: Mapped[str] = mapped_column(String(256))
    name_zh: Mapped[str] = mapped_column(String(256))
    name_en: Mapped[str] = mapped_column(String(256))
    unit_code: Mapped[str] = mapped_column(String(16))
    display_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    primary_behavior: Mapped[str] = mapped_column(String(32))
    lifecycle_state: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    origin_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_file: Mapped[str | None] = mapped_column(String(512), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7MeasurementBinding(Base):
    __tablename__ = "kpi_v7_metric_bindings"
    __table_args__ = (
        UniqueConstraint("binding_id", name="uq_kpi_v7_binding_id"),
        Index(
            "uq_kpi_v7_confirmed_identity",
            "measurement_unit_id",
            "object_key",
            "metric_definition_id",
            unique=True,
            sqlite_where=text("state = 'confirmed'"),
        ),
        CheckConstraint("state IN ('candidate','confirmed','conflict','ignored')", name="ck_kpi_v7_binding_state"),
        ForeignKeyConstraint(
            ["measurement_unit_id", "object_key"],
            ["kpi_v7_measurement_objects.measurement_unit_id", "kpi_v7_measurement_objects.object_key"],
            ondelete="RESTRICT",
        ),
    )

    binding_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    measurement_unit_id: Mapped[str] = mapped_column(String(64))
    object_key: Mapped[str] = mapped_column(String(256))
    metric_definition_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("kpi_v7_metric_definitions.metric_definition_id", ondelete="RESTRICT")
    )
    source_column: Mapped[str] = mapped_column(String(256))
    source_column_key: Mapped[str] = mapped_column(String(128))
    source_path_patterns: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String(16), default="candidate")
    source: Mapped[str] = mapped_column(String(16))
    origin_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_file: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7TagDefinition(Base):
    __tablename__ = "kpi_v7_tag_definitions"
    __table_args__ = (
        UniqueConstraint("tag_code", name="uq_kpi_v7_tag_code"),
        CheckConstraint("state IN ('active','disabled')", name="ck_kpi_v7_tag_state"),
        CheckConstraint(
            "color IS NULL OR color GLOB '#[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]'",
            name="ck_kpi_v7_tag_color",
        ),
    )

    tag_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tag_code: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="active")
    system_seeded: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7MetricTag(Base):
    __tablename__ = "kpi_v7_metric_tags"
    __table_args__ = (
        ForeignKeyConstraint(
            ["metric_definition_id"],
            ["kpi_v7_metric_definitions.metric_definition_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(["tag_id"], ["kpi_v7_tag_definitions.tag_id"], ondelete="RESTRICT"),
    )

    metric_definition_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tag_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    assigned_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7Baseline(Base):
    __tablename__ = "kpi_v7_baselines"
    __table_args__ = (
        UniqueConstraint(
            "version_key",
            "measurement_unit_id",
            "object_key",
            "metric_definition_id",
            name="uq_kpi_v7_baseline_identity",
        ),
        CheckConstraint("state IN ('no_baseline','active')", name="ck_kpi_v7_baseline_state"),
        CheckConstraint(
            "(state = 'active' AND baseline_value IS NOT NULL) OR (state = 'no_baseline' AND baseline_value IS NULL)",
            name="ck_kpi_v7_baseline_value",
        ),
        CheckConstraint(
            "baseline_value IS NULL OR (baseline_value >= 0 AND baseline_value <= 100)", name="ck_kpi_v7_baseline_range"
        ),
        ForeignKeyConstraint(
            ["measurement_unit_id", "object_key"],
            ["kpi_v7_measurement_objects.measurement_unit_id", "kpi_v7_measurement_objects.object_key"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["metric_definition_id"], ["kpi_v7_metric_definitions.metric_definition_id"], ondelete="RESTRICT"
        ),
    )

    baseline_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_key: Mapped[str] = mapped_column(String(128))
    measurement_unit_id: Mapped[str] = mapped_column(String(64))
    object_key: Mapped[str] = mapped_column(String(256))
    metric_definition_id: Mapped[str] = mapped_column(String(64))
    baseline_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="no_baseline")
    source: Mapped[str] = mapped_column(String(16))
    origin_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_file: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_source_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    value_updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    value_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7BaselineRevision(Base):
    __tablename__ = "kpi_v7_baseline_revisions"
    __table_args__ = (
        UniqueConstraint("baseline_id", "revision", name="uq_kpi_v7_baseline_revision"),
        ForeignKeyConstraint(["baseline_id"], ["kpi_v7_baselines.baseline_id"], ondelete="RESTRICT"),
    )

    baseline_revision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    baseline_id: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(Integer)
    before_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    after_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    actor: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(String(512))
    config_audit_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7ConfigAudit(Base):
    __tablename__ = "kpi_v7_config_audits"

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(256))
    action: Mapped[str] = mapped_column(String(32))
    before_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[str] = mapped_column(String(256))
    idempotency_operation: Mapped[str] = mapped_column(String(128))
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    change_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7IdempotencyRecord(Base):
    __tablename__ = "kpi_v7_idempotency_records"
    __table_args__ = (
        UniqueConstraint("actor", "idempotency_operation", "idempotency_key", name="uq_kpi_v7_idempotency_scope"),
    )

    actor: Mapped[str] = mapped_column(String(128), primary_key=True)
    idempotency_operation: Mapped[str] = mapped_column(String(128), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV7TaskPublicationState(Base):
    __tablename__ = "kpi_v7_task_publication_states"

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    publish_epoch: Mapped[int] = mapped_column(Integer, default=0)
    transaction_id: Mapped[str] = mapped_column(String(64))
    current_generation_id: Mapped[str] = mapped_column(String(64))
    publish_state: Mapped[str] = mapped_column(String(32), default="completed")
    snapshot_schema_version: Mapped[str] = mapped_column(String(32), default="v7")
    last_publish_commit_marker: Mapped[str] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuthUser(Base):
    """认证用户；由 CLI 创建，不支持在线注册。"""

    __tablename__ = "auth_users"

    username: Mapped[str] = mapped_column(String(128), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="viewer")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    """登录会话；服务重启即全部失效（内存外 SQLite，重启后 token 不匹配）。"""

    __tablename__ = "auth_sessions"

    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    username: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskRuleResult(Base):
    """任务规则结果的长期镜像；同一任务同一规则只保留最新一次执行。"""

    __tablename__ = "task_rule_results"
    __table_args__ = (UniqueConstraint("task_id", "rule_code", name="uq_task_rule_result"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    rule_code: Mapped[str] = mapped_column(String(128))
    priority: Mapped[str | None] = mapped_column(String(8), nullable=True)
    execution_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    severity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finding_count: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RuleState(Base):
    """界面管理的普通规则启停状态。"""

    __tablename__ = "rule_states"

    rule_code: Mapped[str] = mapped_column(String(128), primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=True, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8Resource(Base):
    """KPI v8 长期资源：测量单元、指标或资源目录标签。"""

    __tablename__ = "kpi_v8_resources"
    __table_args__ = (
        UniqueConstraint("resource_code", name="uq_kpi_v8_resource_code"),
        CheckConstraint("resource_type IN ('MU','ME','UNIT')", name="ck_kpi_v8_resource_type"),
        CheckConstraint("source IN ('preset','import','manual')", name="ck_kpi_v8_resource_source"),
    )

    resource_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    resource_type: Mapped[str] = mapped_column(String(8))
    resource_code: Mapped[str] = mapped_column(String(128))
    name_zh: Mapped[str] = mapped_column(String(256))
    name_en: Mapped[str] = mapped_column(String(256))
    semantic_key: Mapped[str] = mapped_column(String(256))
    uom_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(16))
    source_import_event_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("kpi_v8_import_events.event_id", ondelete="SET NULL"), nullable=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=0)

    fragments: Mapped[list["KpiV8UnitFragment"]] = relationship(back_populates="resource")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8UnitFragment(Base):
    """测量单元的文件名片段或人工别名片段。"""

    __tablename__ = "kpi_v8_unit_fragments"
    __table_args__ = (
        UniqueConstraint("unit_resource_id", "fragment", name="uq_kpi_v8_unit_fragment"),
        CheckConstraint("origin IN ('derived','manual')", name="ck_kpi_v8_fragment_origin"),
    )

    unit_resource_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("kpi_v8_resources.resource_id", ondelete="CASCADE"), primary_key=True
    )
    fragment: Mapped[str] = mapped_column(String(256), primary_key=True)

    resource: Mapped[KpiV8Resource] = relationship(back_populates="fragments")
    fragment_override: Mapped[bool] = mapped_column(Boolean, default=False)
    origin: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8MetricAlias(Base):
    """指标资源的匹配别名，语义键仍以规范化英文名为准。"""

    __tablename__ = "kpi_v8_metric_aliases"
    __table_args__ = (
        UniqueConstraint("metric_resource_id", "normalized_alias", name="uq_kpi_v8_metric_alias"),
        CheckConstraint("origin IN ('preset','import','manual')", name="ck_kpi_v8_alias_origin"),
    )

    alias_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metric_resource_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("kpi_v8_resources.resource_id", ondelete="CASCADE")
    )
    alias_key: Mapped[str] = mapped_column(String(256))
    normalized_alias: Mapped[str] = mapped_column(String(256))
    origin: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8DiscoveredMetric(Base):
    """由任务表头发现、可长期治理的指标定义。"""

    __tablename__ = "kpi_v8_discovered_metrics"
    __table_args__ = (
        CheckConstraint(
            "primary_behavior IN ('display_only','success_rate','failure_count','cpu_guard','memory_guard')",
            name="ck_kpi_v8_discovered_primary_behavior",
        ),
    )

    source_column_key: Mapped[str] = mapped_column(String(256), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(256))
    normalized_key: Mapped[str] = mapped_column(String(256), index=True)
    first_task_id: Mapped[str] = mapped_column(String(64))
    last_task_id: Mapped[str] = mapped_column(String(64), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    display_only: Mapped[bool] = mapped_column(Boolean, default=True)
    primary_behavior: Mapped[str] = mapped_column(String(32), default="display_only")
    updated_by: Mapped[str] = mapped_column(String(128), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8ColumnIgnore(Base):
    """测量单元列的长期人工忽略标记。"""

    __tablename__ = "kpi_v8_column_ignores"
    __table_args__ = (UniqueConstraint("unit_resource_id", "source_column_key", name="uq_kpi_v8_column_ignore"),)

    ignore_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    unit_resource_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("kpi_v8_resources.resource_id", ondelete="CASCADE"), index=True
    )
    source_column_key: Mapped[str] = mapped_column(String(256), index=True)
    created_by: Mapped[str] = mapped_column(String(128), default="system")
    updated_by: Mapped[str] = mapped_column(String(128), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8ImportEvent(Base):
    """资源导入 preview/commit 的审计与结果事件。"""

    __tablename__ = "kpi_v8_import_events"
    __table_args__ = (
        CheckConstraint("mode IN ('preview','commit')", name="ck_kpi_v8_import_mode"),
        CheckConstraint("status IN ('preview','committed','failed')", name="ck_kpi_v8_import_status"),
    )

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    counts: Mapped[dict] = mapped_column(JSON, default=dict)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String(128))
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KpiV8Audit(Base):
    """v8 配置与治理操作审计。"""

    __tablename__ = "kpi_v8_audits"

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    entity_id: Mapped[str] = mapped_column(String(128), index=True)
    action: Mapped[str] = mapped_column(String(64))
    before_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8Setting(Base):
    """v8 全局设置与一次性升级提示。"""

    __tablename__ = "kpi_v8_settings"

    setting_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8ThresholdConfig(Base):
    """KPI v8 托管阈值配置；当前只保留一份生效配置。"""

    __tablename__ = "kpi_v8_threshold_configs"

    config_id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    config_version: Mapped[str] = mapped_column(String(128), unique=True)
    items: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KpiV8Baseline(Base):
    """按版本、单元、指标列和对象选择器冻结的基线。"""

    __tablename__ = "kpi_v8_baselines"
    __table_args__ = (
        UniqueConstraint(
            "version",
            "unit_resource_id",
            "source_column_key",
            "selector_json",
            name="uq_kpi_v8_baseline_identity",
        ),
        Index(
            "ix_kpi_v8_baseline_match",
            "version",
            "unit_resource_id",
            "source_column_key",
        ),
    )

    baseline_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(128), index=True)
    unit_resource_id: Mapped[str] = mapped_column(String(128), index=True)
    source_column_key: Mapped[str] = mapped_column(String(256), index=True)
    selector_json: Mapped[str] = mapped_column(String(512))
    value: Mapped[float] = mapped_column(Float)
    source_task_id: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def ensure_kpi_v8_schema(engine: Engine) -> None:
    """创建 v8 追加式长期表；本函数不写入业务预置数据。"""
    from app.models.db import (
        KpiV8Audit,
        KpiV8Baseline,
        KpiV8ColumnIgnore,
        KpiV8DiscoveredMetric,
        KpiV8ImportEvent,
        KpiV8MetricAlias,
        KpiV8Resource,
        KpiV8Setting,
        KpiV8ThresholdConfig,
        KpiV8UnitFragment,
    )

    v8_tables = [
        KpiV8ImportEvent.__table__,
        KpiV8Resource.__table__,
        KpiV8UnitFragment.__table__,
        KpiV8MetricAlias.__table__,
        KpiV8DiscoveredMetric.__table__,
        KpiV8ColumnIgnore.__table__,
        KpiV8Audit.__table__,
        KpiV8Setting.__table__,
        KpiV8ThresholdConfig.__table__,
        KpiV8Baseline.__table__,
    ]
    Base.metadata.create_all(engine, tables=v8_tables)
    _ensure_kpi_v8_import_event_result_column(engine)


def _ensure_kpi_v8_import_event_result_column(engine: Engine) -> None:
    """旧 v8 库补充导入结果快照列；T012 追加迁移。"""

    inspector = inspect(engine)
    if not inspector.has_table(KpiV8ImportEvent.__tablename__):
        return
    columns = {item["name"] for item in inspector.get_columns(KpiV8ImportEvent.__tablename__)}
    if "result" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE kpi_v8_import_events ADD COLUMN result JSON"))
