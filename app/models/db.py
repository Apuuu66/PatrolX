"""SQLAlchemy 任务元数据模型（在线模式；结果数据仍在 output/ 文件）。"""

from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Engine,
    Float,
    ForeignKey,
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


class KpiUnit(Base):
    """046 测量单元长期资产；不提供删除，停用后不参与新任务。"""

    __tablename__ = "kpi_units"
    __table_args__ = (CheckConstraint("source IN ('import','confirm')", name="ck_kpi_unit_source"),)

    unit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    unit_code: Mapped[str] = mapped_column(String(64), unique=True)
    name_zh: Mapped[str | None] = mapped_column(String(256), nullable=True)
    name_en: Mapped[str] = mapped_column(String(256), nullable=False)
    network_element_types: Mapped[list] = mapped_column(JSON, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    aliases: Mapped[list["KpiUnitAlias"]] = relationship(back_populates="unit", cascade="all, delete-orphan")
    metrics: Mapped[list["KpiMetric"]] = relationship(back_populates="unit")


class KpiUnitAlias(Base):
    """单元名称别名；全局归一化名唯一，防止一个名称归属多个单元。"""

    __tablename__ = "kpi_unit_aliases"

    alias_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    unit_id: Mapped[str] = mapped_column(ForeignKey("kpi_units.unit_id"), index=True, nullable=False)
    name_raw: Mapped[str] = mapped_column(String(256), nullable=False)
    name_norm: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    unit: Mapped[KpiUnit] = relationship(back_populates="aliases")


class KpiUnitAudit(Base):
    """测量单元变更审计。"""

    __tablename__ = "kpi_unit_audits"

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    unit_id: Mapped[str] = mapped_column(ForeignKey("kpi_units.unit_id"), index=True, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class KpiUnitCandidate(Base):
    """任务识别候选；name_norm 是全局去重键。"""

    __tablename__ = "kpi_unit_candidates"
    __table_args__ = (CheckConstraint("status IN ('pending','confirmed','ignored')", name="ck_kpi_candidate_status"),)

    name_norm: Mapped[str] = mapped_column(String(256), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("kpi_units.unit_id"), nullable=True)
    network_element_types: Mapped[list] = mapped_column(JSON, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    example_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KpiMetric(Base):
    """从属于单元的测量指标；同名指标不跨单元合并。"""

    __tablename__ = "kpi_metrics"
    __table_args__ = (UniqueConstraint("unit_id", "column_norm", name="uq_kpi_metric_unit_column"),)

    metric_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    unit_id: Mapped[str] = mapped_column(ForeignKey("kpi_units.unit_id"), index=True, nullable=False)
    column_name: Mapped[str] = mapped_column(String(512), nullable=False)
    column_norm: Mapped[str] = mapped_column(String(512), nullable=False)
    display_name: Mapped[str] = mapped_column(String(512), nullable=False)
    lookup_metric_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    name_zh: Mapped[str | None] = mapped_column(String(256), nullable=True)
    unit_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ignored: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    key_metric: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit: Mapped[KpiUnit] = relationship(back_populates="metrics")

    threshold: Mapped["KpiMetricThreshold | None"] = relationship(
        back_populates="metric", uselist=False, cascade="all, delete-orphan"
    )
    tags: Mapped[list["KpiTag"]] = relationship(secondary="kpi_metric_tags", back_populates="metrics")


class KpiMetricThreshold(Base):
    """指标一对一阈值；阈值存在即参与判定。"""

    __tablename__ = "kpi_metric_thresholds"
    __table_args__ = (CheckConstraint("comparison IN ('above','below')", name="ck_kpi_threshold_comparison"),)

    metric_id: Mapped[str] = mapped_column(ForeignKey("kpi_metrics.metric_id"), primary_key=True)
    comparison: Mapped[str] = mapped_column(String(8), nullable=False)
    warn_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    fail_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    metric: Mapped[KpiMetric] = relationship(back_populates="threshold")


class KpiThresholdAudit(Base):
    """阈值变更审计；清除时 after 为 null。"""

    __tablename__ = "kpi_threshold_audits"

    audit_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    metric_id: Mapped[str] = mapped_column(ForeignKey("kpi_metrics.metric_id"), index=True, nullable=False)
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class KpiTag(Base):
    """指标标签字典；只用于筛选分组，不参与判定。"""

    __tablename__ = "kpi_tags"

    tag_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    preset_key: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    metrics: Mapped[list[KpiMetric]] = relationship(secondary="kpi_metric_tags", back_populates="tags")


class KpiMetricTag(Base):
    """指标与标签的多对多关系。"""

    __tablename__ = "kpi_metric_tags"

    metric_id: Mapped[str] = mapped_column(ForeignKey("kpi_metrics.metric_id"), primary_key=True)
    tag_id: Mapped[str] = mapped_column(ForeignKey("kpi_tags.tag_id"), primary_key=True)


class KpiMetricNameLookup(Base):
    """全局指标名称对照；只补 ID 和中文名，不改变指标归属。"""

    __tablename__ = "kpi_metric_name_lookup"

    metric_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name_zh: Mapped[str | None] = mapped_column(String(256), nullable=True)
    name_en: Mapped[str] = mapped_column(String(512), nullable=False)
    name_norm: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)


class KpiImportEvent(Base):
    """单元目录/名称对照导入事件；预览也留下审计事件。"""

    __tablename__ = "kpi_import_events"
    __table_args__ = (
        CheckConstraint("kind IN ('unit_catalog','name_lookup')", name="ck_kpi_import_kind"),
        CheckConstraint("mode IN ('preview','commit')", name="ck_kpi_import_mode"),
        CheckConstraint("status IN ('ok','conflict','error')", name="ck_kpi_import_status"),
    )

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    counts: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rows: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


KPI_PRESET_TAGS: tuple[tuple[str, str, str, int], ...] = (
    ("team_focus", "团队关注", "#1677FF", 10),
    ("media", "媒体", "#13C2C2", 20),
    ("core_metric", "核心指标", "#722ED1", 30),
    ("on_call", "值班关注", "#FA8C16", 40),
)


def ensure_kpi_tags(engine: Engine) -> None:
    """幂等补齐预置标签；只补缺失，不覆盖管理员修改。"""
    now = datetime.now(UTC)
    with Session(bind=engine, autoflush=False, expire_on_commit=False) as session:
        existing = {item.preset_key for item in session.query(KpiTag).where(KpiTag.preset_key.is_not(None))}
        for preset_key, name, color, sort_order in KPI_PRESET_TAGS:
            if preset_key in existing:
                continue
            session.add(
                KpiTag(
                    tag_id=str(uuid4()),
                    preset_key=preset_key,
                    name=name,
                    color=color,
                    sort_order=sort_order,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.commit()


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
    """初始化 046 schema，并按固定 manifest 幂等清理旧 KPI 表。"""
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
                _ensure_kpi_metric_columns(engine)
                _ensure_inventory_device_columns(engine)
                _ensure_inventory_observation_columns(engine)

            # 044 是旧 KPI 破坏性清理；快路径后仍需查询迁移状态并幂等续跑。
            _drop_legacy_kpi_tables(engine)
            ensure_kpi_tags(engine)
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
    (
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
    ),
    (
        "kpi_v8_resources",
        "kpi_v8_unit_fragments",
        "kpi_v8_metric_aliases",
        "kpi_v8_discovered_metrics",
        "kpi_v8_column_ignores",
        "kpi_v8_import_events",
        "kpi_v8_audits",
        "kpi_v8_settings",
        "kpi_v8_threshold_configs",
        "kpi_v8_baselines",
    ),
)


def _drop_legacy_kpi_tables(engine: Engine) -> None:
    """只按 25 个固定名称清理旧表；禁止动态匹配，迁移记录幂等。"""
    inspector = inspect(engine)
    if not inspector.has_table("schema_migrations"):
        SchemaMigration.__table__.create(bind=engine, checkfirst=True)

    with engine.connect() as connection:
        # 旧表本身可能互相引用；这是整组固定名的破坏性清理，需先关闭约束。
        connection.execute(text("PRAGMA foreign_keys=OFF"))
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


def _ensure_kpi_metric_columns(engine: Engine) -> None:
    """为旧 KPI 指标表补充关键指标标记；旧行默认不关键。"""
    table = KpiMetric.__tablename__
    if not inspect(engine).has_table(table):
        return
    existing = {column["name"] for column in inspect(engine).get_columns(table)}
    if "key_metric" not in existing:
        with engine.begin() as connection:
            connection.execute(text(f'ALTER TABLE "{table}" ADD COLUMN key_metric BOOLEAN NOT NULL DEFAULT 0'))
    with engine.begin() as connection:
        connection.execute(text(f'UPDATE "{table}" SET key_metric = 0 WHERE key_metric IS NULL'))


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
