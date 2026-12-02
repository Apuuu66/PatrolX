"""KPI v7 retention 清理边界、独占锁、purge fence 与恢复语义。"""

from __future__ import annotations

import ast
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.models.db import KpiV7MeasurementUnit, TaskDataPurgeJob, TaskRecord, session_factory
from app.services import retention, task_db
from app.services.kpi_v7.result_lock import task_result_lock
from tests.baseline_helpers import Env, setup_env

BASE = datetime(2026, 9, 1, 0, 0, tzinfo=UTC)


def _seed_record(index: int, *, status: str = "completed") -> str:
    task_id = f"task-{index:02d}"
    created_at = BASE + timedelta(minutes=index)
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="online",
                status=status,
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={"product": "UMF"},
                package_kind="inspection",
                stats={},
                created_at=created_at,
                last_run_at=created_at,
                completed_at=created_at if status == "completed" else None,
            )
        )
        session.commit()
    return task_id


def _seed_scene(env: Env, task_id: str) -> Path:
    """创建一个仅用于清理边界验证的 v7 任务现场。"""
    upload_root = env.uploads / task_id
    output_root = env.output / task_id
    kpi_root = output_root / "kpi"
    upload_root.mkdir(parents=True, exist_ok=True)
    output_root.mkdir(parents=True, exist_ok=True)
    (upload_root / f"{task_id}.zip").write_bytes(b"PK\x03\x04original-package")
    (output_root / "task.json").write_text(f'{{"task_id":"{task_id}"}}', encoding="utf-8")
    (output_root / "report.html").write_text("<html>report</html>", encoding="utf-8")
    (output_root / "execution.log").write_text("execution\n", encoding="utf-8")
    (kpi_root / "generations" / "g_partial").mkdir(parents=True, exist_ok=True)
    (kpi_root / "generations" / "g_partial" / "part.json").write_text("{}\n", encoding="utf-8")
    lock_path = output_root / ".kpi-result.lock"
    lock_path.touch()
    return lock_path


def _package_fingerprint(env: Env, task_id: str) -> dict[str, Any]:
    path = env.uploads / task_id / f"{task_id}.zip"
    stat = path.stat()
    return {
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def _fences(task_id: str) -> list[TaskDataPurgeJob]:
    with session_factory() as session:
        return (
            session.query(TaskDataPurgeJob)
            .filter(TaskDataPurgeJob.task_id == task_id, TaskDataPurgeJob.job_kind == "kpi_v7")
            .order_by(TaskDataPurgeJob.requested_at, TaskDataPurgeJob.job_id)
            .all()
        )


def _make_retained_after(index: int) -> str:
    """创建一个比目标任务更新的 DB 任务，把目标推出最近 50 个保留集合。"""
    return _seed_record(index)


def test_retention_has_no_legacy_kpi_dependencies() -> None:
    """v7 retention 不得再导入旧点存储模型或旧发布服务。"""
    source = Path(retention.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: set[str] = set()
    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_modules.add(node.module)
            imported_names.update(alias.name for alias in node.names)
    assert "app.services.kpi_point_publish" not in imported_modules
    assert not any(name.startswith("TaskKpiPoint") for name in imported_names)


def test_retention_purges_only_kpi_directory_and_preserves_boundary_assets(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """清理根严格是 output/<task_id>/kpi/，上传包、报告、元数据、锁与 v7 配置资产保留。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]
    fingerprint = _package_fingerprint(env, task_id)
    unit_count = 0
    with session_factory() as session:
        unit_count = session.query(KpiV7MeasurementUnit).count()
        assert unit_count == 3

    result = retention.cleanup()

    assert task_id in result.purged_tasks
    assert task_id not in result.failed_tasks
    assert task_id not in result.blocked_tasks
    assert not (env.output / task_id / "kpi").exists()
    assert (env.output / task_id).is_dir()
    assert (env.output / task_id / ".kpi-result.lock").is_file()
    assert (env.output / task_id / "task.json").is_file()
    assert (env.output / task_id / "report.html").is_file()
    assert (env.output / task_id / "execution.log").is_file()
    assert _package_fingerprint(env, task_id) == fingerprint
    with session_factory() as session:
        assert session.get(TaskRecord, task_id) is not None
        assert session.query(KpiV7MeasurementUnit).count() == unit_count
    fences = _fences(task_id)
    assert len(fences) == 1
    fence = fences[0]
    assert fence.job_kind == "kpi_v7"
    assert fence.scope_key == "kpi_v7"
    assert fence.status == "completed"
    assert fence.completed_at is not None
    assert fence.paths == ["kpi/"]
    assert fence.run_id
    assert fence.run_epoch >= 0
    assert task_db.has_kpi_v7_purge_fence(task_id, run_id=fence.run_id, run_epoch=fence.run_epoch)


def test_retention_recover_half_cleaned_kpi_directory(monkeypatch, tmp_path: Path) -> None:
    """只删了一半的 kpi/ 必须继续完成删除，且不允许暴露混合 generation。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]
    kpi_root = env.output / task_id / "kpi"
    (kpi_root / "current.json").unlink(missing_ok=True)
    (kpi_root / "publish-intent.json").write_text('{"schema_version":"broken"}\n', encoding="utf-8")

    result = retention.cleanup()

    assert task_id in result.purged_tasks
    assert not kpi_root.exists()
    fence = _fences(task_id)[0]
    assert task_db.has_kpi_v7_purge_fence(task_id, run_id=fence.run_id, run_epoch=fence.run_epoch)


def test_retention_is_idempotent_after_completed_fence(monkeypatch, tmp_path: Path) -> None:
    """kpi/ 已删除且精确 completed fence 成立时，重复清理不再产生新 job。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]

    first = retention.cleanup()
    fences = _fences(task_id)
    second = retention.cleanup()

    assert task_id in first.purged_tasks
    assert task_id not in second.purged_tasks
    assert second.job_ids == []
    assert [fence.job_id for fence in _fences(task_id)] == [fence.job_id for fence in fences]


def test_retention_clears_stale_completed_fence_before_new_purge(monkeypatch, tmp_path: Path) -> None:
    """KPI 目录仍存在时，新 purge 必须明确清除旧 completed fence，避免历史 fence 伪装清理态。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]
    task_db.mark_kpi_v7_purge_completed(
        task_id,
        job_id="stale-fence",
        run_id="stale-run",
        run_epoch=0,
        request_fingerprint="stale",
        paths=["kpi/"],
    )

    result = retention.cleanup()

    assert task_id in result.purged_tasks
    fences = _fences(task_id)
    assert len(fences) == 1
    assert fences[0].job_id != "stale-fence"
    assert fences[0].run_id != "stale-run"


def test_retention_is_blocked_by_exclusive_result_lock(monkeypatch, tmp_path: Path) -> None:
    """共享 reader 或发布进程持锁时，purge 必须阻塞，不得删除 kpi/ 或写 fence。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]
    output_root = env.output / task_id

    with task_result_lock(output_root, exclusive=True, timeout=1.0):
        result = retention.cleanup(lock_timeout=0.01)

    assert task_id in result.blocked_tasks
    assert task_id not in result.purged_tasks
    assert (env.output / task_id / "kpi").is_dir()
    assert _fences(task_id) == []


def test_retention_never_deletes_unknown_directories_or_unconsumed_packages(monkeypatch, tmp_path: Path) -> None:
    """未知 output 任务目录和未消费散包一律保留并记录。"""
    env = setup_env(tmp_path, monkeypatch)
    _seed_record(0)
    orphan_output = env.output / "task-manual-orphan"
    orphan_output.mkdir(parents=True, exist_ok=True)
    (orphan_output / "task.json").write_text("{}", encoding="utf-8")
    stray_package = env.uploads / "manual-drop.zip"
    stray_package.write_bytes(b"PK\x03\x04")

    result = retention.cleanup()

    assert orphan_output.is_dir()
    assert stray_package.is_file()
    assert str(orphan_output) in result.skipped_unknown
    assert result.purged_tasks == []
