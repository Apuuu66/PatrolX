"""046 KPI 现场留存清理：只清理 KPI 目录并保护任务边界资产。"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.models.db import TaskDataPurgeJob, TaskRecord, session_factory
from app.services import retention
from app.services.kpi.result_lock import task_result_lock
from tests.baseline_helpers import Env, setup_env

BASE = datetime(2026, 9, 1, 0, 0, tzinfo=UTC)


def _seed_record(
    index: int,
    *,
    status: str = "completed",
    package_file: str | None = None,
) -> str:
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
                package_file=package_file or f"{task_id}.zip",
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
    upload_root = env.uploads / task_id
    output_root = env.output / task_id
    kpi_root = output_root / "kpi"
    kpi_root.mkdir(parents=True, exist_ok=True)
    prepared_root = output_root / "prepared/kpi.measurement_units"
    prepared_root.mkdir(parents=True, exist_ok=True)
    upload_root.mkdir(parents=True, exist_ok=True)
    output_root.mkdir(parents=True, exist_ok=True)
    (upload_root / f"{task_id}.zip").write_bytes(b"PK\x03\x04original-package")
    (output_root / "task.json").write_text(f'{{"task_id":"{task_id}"}}', encoding="utf-8")
    (output_root / "report.html").write_text("<html>report</html>", encoding="utf-8")
    (output_root / "execution.log").write_text("execution\n", encoding="utf-8")
    (kpi_root / "summary.json").write_text('{"schema_version":"1"}\n', encoding="utf-8")
    (prepared_root / "snapshot.json").write_text('{"schema_version":"1"}\n', encoding="utf-8")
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
            .filter(TaskDataPurgeJob.task_id == task_id, TaskDataPurgeJob.job_kind == "kpi")
            .order_by(TaskDataPurgeJob.requested_at, TaskDataPurgeJob.job_id)
            .all()
        )


def test_retention_purges_only_kpi_directory_and_preserves_boundary_assets(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """清理根是 KPI 结果与 prepare 冻结现场；上传包、报告、元数据、锁与长期资产保留。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]
    fingerprint = _package_fingerprint(env, task_id)
    with session_factory() as session:
        assert session.query(TaskRecord).count() == 51

    result = retention.cleanup()

    assert task_id in result.purged_tasks
    assert task_id not in result.failed_tasks
    assert task_id not in result.blocked_tasks
    assert not (env.output / task_id / "kpi").exists()
    assert not (env.output / task_id / "prepared/kpi.measurement_units").exists()
    assert (env.output / task_id / "prepared").is_dir()
    assert (env.output / task_id).is_dir()
    assert (env.output / task_id / ".kpi-result.lock").is_file()
    assert (env.output / task_id / "task.json").is_file()
    assert (env.output / task_id / "report.html").is_file()
    assert (env.output / task_id / "execution.log").is_file()
    assert _package_fingerprint(env, task_id) == fingerprint
    with session_factory() as session:
        assert session.get(TaskRecord, task_id) is not None
    fences = _fences(task_id)
    assert len(fences) == 1
    fence = fences[0]
    assert fence.job_kind == "kpi"
    assert fence.scope_key == "kpi"
    assert fence.status == "completed"
    assert fence.completed_at is not None
    assert fence.paths == ["kpi/", "prepared/kpi.measurement_units/"]
    assert fence.run_id
    assert fence.run_epoch >= 0


def test_retention_uses_record_package_file_when_task_name_differs(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """留存清理必须按任务记录的原始包文件名校验指纹，而不是任务名称。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0, package_file="original-package.zip")
    _seed_scene(env, task_id)
    # 用与任务名和 task_id 都不同的原始包名覆盖默认夹具。
    (env.uploads / task_id / f"{task_id}.zip").unlink()
    (env.uploads / task_id / "original-package.zip").write_bytes(b"PK\x03\x04original-package")
    [_seed_record(index) for index in range(1, 51)]

    result = retention.cleanup()

    assert task_id in result.purged_tasks
    assert task_id not in result.failed_tasks
    assert not (env.output / task_id / "kpi").exists()


def test_retention_recover_half_cleaned_kpi_directory(monkeypatch, tmp_path: Path) -> None:
    """只删了一半的 kpi/ 必须继续完成删除。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]
    kpi_root = env.output / task_id / "kpi"
    (kpi_root / "summary.json").unlink()

    result = retention.cleanup()

    assert task_id in result.purged_tasks
    assert not kpi_root.exists()
    assert len(_fences(task_id)) == 1


def test_retention_is_idempotent_after_completed_fence(monkeypatch, tmp_path: Path) -> None:
    """kpi/ 已删除且精确 completed fence 成立时，重复清理不产生新 job。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = _seed_record(0)
    _seed_scene(env, task_id)
    [_seed_record(index) for index in range(1, 51)]

    first = retention.cleanup()
    fences = _fences(task_id)
    second = retention.cleanup()

    assert task_id in first.purged_tasks
    assert task_id not in second.purged_tasks
    assert task_id in second.already_cleaned
    assert second.job_ids == []
    assert [fence.job_id for fence in _fences(task_id)] == [fence.job_id for fence in fences]


def test_retention_is_blocked_by_exclusive_result_lock(monkeypatch, tmp_path: Path) -> None:
    """其他进程持锁时，purge 必须阻塞，不得删除 kpi/ 或写 fence。"""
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
