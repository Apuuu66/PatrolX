"""基线存储分层契约测试。"""

import json
from datetime import UTC, datetime
from pathlib import Path

from app.models.schemas import (
    InspectionTask,
    Priority,
    RuleCategory,
    RuleResult,
    RuleStatus,
    Severity,
    SystemInspection,
    SystemStatus,
    TaskMode,
    TaskStats,
    TaskStatus,
    TaskTrigger,
)
from app.services.store import save_system, save_task_meta
from tests.baseline_helpers import SAMPLE, Env, load_rule, load_task, setup_env


def test_task_record_has_no_business_evidence_columns() -> None:
    from sqlalchemy import inspect

    from app.models.db import TaskRecord

    columns = {column.name for column in inspect(TaskRecord).columns}
    forbidden = {"findings", "metrics", "rule_results", "report_html", "execution_log"}
    assert not forbidden & columns
    assert "system_id" not in columns


def test_file_storage_layout_is_single_task_directory(tmp_path: Path, monkeypatch) -> None:
    from app.cli import run_task

    env: Env = setup_env(tmp_path, monkeypatch, assign_rules_to="UMF")
    task = run_task(SAMPLE, task_id="task-sample", customer={"product": "UMF"})

    assert task.task_id == "task-sample"
    task_dir = env.task_dir("task-sample")
    expected_files = {
        "task.json",
        "system.json",
        "report.html",
        "execution.log",
        "manifest.json",
    }
    for name in expected_files:
        assert (task_dir / name).is_file(), f"缺少 {name}"
    assert (task_dir / "rules" / "kpi.measurement_units.json").is_file()
    assert load_rule(env, "task-sample", "kpi.measurement_units")["code"] == "kpi.measurement_units"
    assert load_task(env, "task-sample")["task_id"] == "task-sample"
    manifest = json.loads((task_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 5
    assert manifest["product"] == "UMF"
    configured_roots = {Path(path).parts[0] for path in manifest["classification"]["snapshot"]["target_roots"]}
    catalog_roots = {Path(item["path"]).parts[0] for item in manifest["catalog"]}
    assert catalog_roots
    assert catalog_roots <= configured_roots
    for category in catalog_roots:
        assert (task_dir / category).is_dir(), f"缺少类别目录 {category}"

    for path in task_dir.rglob("*"):
        relative = path.relative_to(task_dir).as_posix()
        assert not relative.startswith("system_id/"), relative
        assert "/system_id/" not in relative, relative
        assert not relative.startswith("artifacts/"), relative
        assert "/artifacts/" not in relative, relative


def test_task_json_write_is_atomic_for_readers(tmp_path: Path) -> None:
    """并发重写 task.json 时，读者不应读到空文件。"""
    now = datetime.now(UTC)
    task = InspectionTask(
        task_id="task-atomic",
        name="原子写入",
        mode=TaskMode.LOCAL,
        status=TaskStatus.COMPLETED,
        trigger=TaskTrigger.CLI,
        created_at=now,
        completed_at=now,
        stats=TaskStats(total=0, pass_=0, warn=0, fail=0, error=0, skip=0, systems=1),
        system=None,
    )
    task_dir = tmp_path / task.task_id
    path = task_dir / "task.json"
    save_task_meta(tmp_path, task)
    assert json.loads(path.read_text(encoding="utf-8"))["task_id"] == task.task_id
    assert not any(item.name.startswith(".task.json.") for item in task_dir.iterdir())


def test_init_db_rebuilds_legacy_database_without_system_id(tmp_path: Path, monkeypatch) -> None:
    """旧版 SQLite 重建后不得保留 system_id，且任务元数据不丢失。"""
    import sqlite3

    from app.core.config import settings
    from app.models.db import init_db

    db_path = tmp_path / "legacy-patrolx.db"
    monkeypatch.setattr(settings, "sqlite_path", db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE tasks (
                task_id VARCHAR(64) PRIMARY KEY,
                name VARCHAR(256) NOT NULL,
                mode VARCHAR(16) NOT NULL,
                status VARCHAR(16) NOT NULL,
                trigger VARCHAR(16) NOT NULL,
                system_id VARCHAR(128) NOT NULL,
                package_file VARCHAR(512) NOT NULL,
                customer JSON NOT NULL,
                version VARCHAR(64),
                stats JSON NOT NULL,
                created_at DATETIME NOT NULL,
                completed_at DATETIME
            )
            """
        )
        connection.execute(
            """
            INSERT INTO tasks (
                task_id, name, mode, status, trigger, system_id, package_file,
                customer, version, stats, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "task-legacy",
                "旧版任务",
                "online",
                "completed",
                "api",
                "legacy-system",
                "sample.zip",
                "{}",
                None,
                "{}",
                "2026-01-01 00:00:00.000000+00:00",
                "2026-01-01 00:01:00.000000+00:00",
            ),
        )

    init_db()

    with sqlite3.connect(db_path) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(tasks)")]
        row = connection.execute(
            "SELECT task_id, name, customer, stats FROM tasks WHERE task_id = 'task-legacy'"
        ).fetchone()

    assert "system_id" not in columns
    assert row == ("task-legacy", "旧版任务", "{}", "{}")


def test_init_db_creates_missing_sqlite_parent_directory(tmp_path: Path, monkeypatch) -> None:
    """SQLite 父目录缺失时应自动创建，而不是让在线入口启动失败。"""
    from app.core.config import settings
    from app.models.db import init_db

    db_path = tmp_path / "missing" / "nested" / "patrolx.db"
    monkeypatch.setattr(settings, "sqlite_path", db_path)

    init_db()

    assert db_path.is_file()


def test_init_db_enables_wal_mode(tmp_path: Path, monkeypatch) -> None:
    """KPI 大事务发布期间，任务摘要读取不能被回滚日志锁死。"""
    import sqlite3

    from app.core.config import settings
    from app.models.db import init_db

    db_path = tmp_path / "wal-patrolx.db"
    monkeypatch.setattr(settings, "sqlite_path", db_path)

    init_db()

    with sqlite3.connect(db_path) as connection:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]

    assert str(journal_mode).lower() == "wal"


def test_session_factory_waits_for_transient_sqlite_writer(tmp_path: Path, monkeypatch) -> None:
    """并发写入短暂重叠时，数据库会话应等待而不是立即锁失败。"""
    from sqlalchemy import text

    from app.core.config import settings
    from app.models.db import init_db, session_factory

    monkeypatch.setattr(settings, "sqlite_path", tmp_path / "busy-timeout-patrolx.db")
    init_db()

    with session_factory() as session:
        busy_timeout = session.execute(text("PRAGMA busy_timeout")).scalar()

    assert int(busy_timeout) >= 30_000


def test_init_db_reuses_schema_initialization_for_same_path(tmp_path: Path, monkeypatch) -> None:
    """同一进程重复调用不应反复建表、迁移和扫描启动回填。"""
    from app.core.config import settings
    from app.models import db as db_module

    monkeypatch.setattr(settings, "sqlite_path", tmp_path / "cached-init.db")
    db_module.init_db()
    rebuild_calls = 0
    original_rebuild = db_module._rebuild_legacy_inventory_tables

    def count_rebuild(engine: object) -> None:
        nonlocal rebuild_calls
        rebuild_calls += 1
        original_rebuild(engine)  # type: ignore[arg-type]

    monkeypatch.setattr(db_module, "_rebuild_legacy_inventory_tables", count_rebuild)
    db_module.init_db()

    assert rebuild_calls == 0, "同一路径已完成初始化时不得重复执行完整建表与迁移"


def test_default_sqlite_path_is_outside_output_root(monkeypatch) -> None:
    """元数据库默认不与任务输出目录混放。"""
    from app.core.config import Settings

    monkeypatch.delenv("PATROLX_SQLITE_PATH", raising=False)
    settings = Settings(_env_file=None)

    assert settings.sqlite_path == Path("data") / "patrolx.db"
    assert settings.output not in settings.resolved(settings.sqlite_path).parents


def test_large_json_write_does_not_build_full_text(tmp_path: Path, monkeypatch) -> None:
    """大结果 JSON 应流式写入，避免 dumps 后再 write_text 造成内存放大。"""
    from app.services.store import write_json_atomic

    def fail_write_text(self: Path, *args: object, **kwargs: object) -> int:
        raise MemoryError("JSON 落盘不应整串 write_text")

    monkeypatch.setattr(Path, "write_text", fail_write_text)
    path = tmp_path / "large.json"
    write_json_atomic(path, {"points": [{"value": index} for index in range(64)]})

    assert json.loads(path.read_text(encoding="utf-8"))["points"][0] == {"value": 0}


def test_failed_json_write_cleans_temp_file(tmp_path: Path) -> None:
    """序列化失败时应清理临时文件并保留原文件。"""
    from app.services.store import write_json_atomic

    path = tmp_path / "task.json"
    path.write_text('{"task_id": "old"}', encoding="utf-8")
    data: dict[str, object] = {}
    data["self"] = data

    try:
        write_json_atomic(path, data)
    except ValueError:
        pass
    else:
        raise AssertionError("循环引用应触发序列化失败")

    assert json.loads(path.read_text(encoding="utf-8")) == {"task_id": "old"}
    assert not list(tmp_path.glob(".*.tmp"))


def test_system_and_task_storage_do_not_duplicate_rule_metadata(tmp_path: Path) -> None:
    """大明细保留在规则 JSON；system/task 只存摘要，避免三份复制。"""
    now = datetime.now(UTC)
    result = RuleResult(
        code="kpi.measurement_units",
        name="KPI 测量单元",
        category=RuleCategory.KPI,
        priority=Priority.P1,
        execution_order=0,
        status=RuleStatus.PASS,
        severity=Severity.MEDIUM,
        metadata={"measurement_units": [{"metrics": [{"trends": [{"points": [{"value": 1}]}]}]}]},
    )
    system = SystemInspection(
        package_file="sample.zip",
        status=SystemStatus.COMPLETED,
        summary={"total": 1, "pass": 1, "warn": 0, "fail": 0, "error": 0, "skip": 0},
        rules=[result],
    )
    task = InspectionTask(
        task_id="task-large",
        name="大结果",
        mode=TaskMode.LOCAL,
        status=TaskStatus.COMPLETED,
        trigger=TaskTrigger.CLI,
        created_at=now,
        completed_at=now,
        stats={"total": 1, "pass": 1, "warn": 0, "fail": 0, "error": 0, "skip": 0, "systems": 1},
        system=system,
    )

    save_system(tmp_path, task.task_id, system)
    save_task_meta(tmp_path, task)

    stored = json.loads((tmp_path / task.task_id / "system.json").read_text(encoding="utf-8"))
    task_json = json.loads((tmp_path / task.task_id / "task.json").read_text(encoding="utf-8"))
    assert stored["rules"][0]["metadata"] == {}
    assert task_json["system"]["rules"][0]["metadata"] == {}


def test_single_rule_rerun_keeps_task_system_summary_only(tmp_path: Path, monkeypatch) -> None:
    """单规则重跑重建 task.json 时也不能把规则大明细复制回来。"""
    from app.cli import run_single_rule, run_task

    env: Env = setup_env(tmp_path, monkeypatch, assign_rules_to="UMF")
    task_id = "task-single-summary"
    run_task(SAMPLE, task_id=task_id, customer={"product": "UMF"})
    task_path = env.task_dir(task_id) / "task.json"

    def metadata(payload: dict) -> dict:
        rule = next(item for item in payload["system"]["rules"] if item["code"] == "kpi.measurement_units")
        return rule.get("metadata", {})

    before = json.loads(task_path.read_text(encoding="utf-8"))
    assert set(metadata(before)) == {"kpi_summary"}
    assert set(metadata(before)["kpi_summary"]["counts"])

    run_single_rule("kpi.measurement_units", package=SAMPLE, task_id=task_id, product="UMF")

    after = json.loads(task_path.read_text(encoding="utf-8"))
    assert set(metadata(after)) == {"kpi_summary"}
    assert metadata(after)["kpi_summary"]["rule_status"] == "skip"


def test_concurrent_json_write_uses_unique_temp_files(tmp_path: Path, monkeypatch) -> None:
    """同进程并发写同一路径时，临时文件必须各自独立，替换不得互相删除。

    CI 上 ``test_concurrent_rerun_requests_complete_consistently`` 偶发失败：
    两个重跑请求在同一进程内并发落盘 ``task.json``，共享 ``.task.json.<pid>.tmp``
    使先完成者的 ``os.replace`` 搬走临时文件，另一方随即 ``FileNotFoundError``。
    """
    import os
    import threading

    from app.services.store import write_json_atomic

    path = tmp_path / "task.json"
    paused = threading.Event()
    resume = threading.Event()
    real_replace = os.replace
    lock = threading.Lock()
    calls = 0

    def gated_replace(src: object, dst: object) -> None:
        nonlocal calls
        with lock:
            calls += 1
            is_first = calls == 1
        if is_first:
            paused.set()
            resume.wait(timeout=5)
        real_replace(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", gated_replace)
    errors: list[BaseException] = []

    def writer(payload: dict[str, object]) -> None:
        try:
            write_json_atomic(path, payload)
        except BaseException as exc:  # noqa: BLE001 - 测试需要收集线程内的异常
            errors.append(exc)

    first = threading.Thread(target=writer, args=({"writer": 1},))
    first.start()
    assert paused.wait(timeout=5)
    second = threading.Thread(target=writer, args=({"writer": 2},))
    second.start()
    second.join(timeout=5)
    resume.set()
    first.join(timeout=5)

    assert not errors
    assert json.loads(path.read_text(encoding="utf-8")) == {"writer": 1}
