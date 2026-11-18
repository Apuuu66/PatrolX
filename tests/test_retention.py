"""US2：留存清理只保留最近 50 个任务现场（034 / T024）。

独立测试口径：保留集合 = 按 ``COALESCE(last_run_at, created_at)`` 倒序的前 50 个任务
∪ 所有 ``pending``/``running`` 任务；清理只删磁盘、不改数据库行；单次删除失败只记录
日志，不影响任务终态。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.models.db import (
    TaskDataPurgeJob,
    TaskKpiPointFile,
    TaskKpiPointGeneration,
    TaskKpiPointReadLease,
    TaskRecord,
    session_factory,
)
from app.services import kpi_point_publish, retention
from tests.baseline_helpers import Env, setup_env, upload_package, wait_for_task

client = TestClient(app)
BASE = datetime(2026, 9, 1, 0, 0, tzinfo=UTC)


def _seed(
    env: Env,
    *,
    index: int,
    status: str = "completed",
    last_run: bool = True,
) -> str:
    """创建第 index 个任务现场：现场目录 + uploads 包 + 数据库任务行。"""
    task_id = f"task-seed-{index:02d}"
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
                customer={},
                stats={},
                package_kind="inspection",
                created_at=created_at,
                last_run_at=created_at if last_run else None,
                completed_at=created_at if status == "completed" else None,
            )
        )
        session.commit()
    (env.uploads / task_id).mkdir(parents=True, exist_ok=True)
    (env.uploads / task_id / f"{task_id}.zip").write_bytes(b"PK\x03\x04")
    (env.output / task_id).mkdir(parents=True, exist_ok=True)
    (env.output / task_id / "task.json").write_text("{}", encoding="utf-8")
    return task_id


def _seed_generation(task_id: str) -> tuple[str, str]:
    """为保留任务创建一条 active generation 及文件索引。"""
    generation_id = f"gen-{task_id}"
    file_id = f"file-{task_id}"
    (Path(retention.settings.output) / task_id / "kpi" / "points" / generation_id).mkdir(parents=True, exist_ok=True)
    with session_factory() as session:
        session.add(
            TaskKpiPointGeneration(
                generation_id=generation_id,
                task_id=task_id,
                network_element_type="UMF",
                source_rule_code="kpi.measurement_units",
                owner_key="UMF:kpi.measurement_units",
                rule_version="3.4.0",
                generation_seq=1,
                status="active",
                manifest_path=f"kpi/points/{generation_id}/manifest.json",
                manifest_digest="a" * 64,
                schema_version=1,
                file_count=1,
                point_count=1,
                byte_count=128,
                min_measured_at=BASE,
                max_measured_at=BASE,
                failure_reason=None,
                files_purged_at=None,
                created_at=BASE,
                validated_at=BASE,
                activated_at=BASE,
                superseded_at=None,
                cleaned_at=None,
            )
        )
        session.add(
            TaskKpiPointFile(
                file_id=file_id,
                generation_id=generation_id,
                task_id=task_id,
                network_element_type="UMF",
                source_rule_code="kpi.measurement_units",
                measurement_unit_id="MU-1",
                metric_resource_id="ME-SUCCESS-RATE",
                partition_key="UMF/kpi/measurement_units/MU-1/ME-SUCCESS-RATE/2026-09-01",
                data_date=BASE.date(),
                relative_path=f"kpi/points/{generation_id}/part-0.parquet",
                sha256="b" * 64,
                byte_count=128,
                row_count=1,
                row_group_count=1,
                min_measured_at=BASE,
                max_measured_at=BASE,
                min_object_key="pod-a",
                max_object_key="pod-a",
                created_at=BASE,
                purged_at=None,
            )
        )
        session.commit()
    return generation_id, file_id


def _seed_lease(task_id: str, generation_id: str, *, expires_at: datetime) -> str:
    lease_id = f"lease-{task_id}"
    with session_factory() as session:
        session.add(
            TaskKpiPointReadLease(
                lease_id=lease_id,
                generation_id=generation_id,
                task_id=task_id,
                owner_token="reader",
                acquired_at=BASE,
                heartbeat_at=BASE,
                expires_at=expires_at,
            )
        )
        session.commit()
    return lease_id


def _disk_task_ids(env: Env) -> set[str]:
    return {path.name for path in env.output.iterdir() if path.is_dir()}


def test_cleanup_keeps_only_the_most_recent_fifty(monkeypatch, tmp_path: Path) -> None:
    """51 个任务清理后磁盘仅保留最近 50 个，数据库行一个都不删。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index) for index in range(51)]

    result = retention.cleanup()

    assert _disk_task_ids(env) == set(ids[1:]), "磁盘只剩最近 50 个任务现场"
    assert not (env.uploads / ids[0]).exists(), "被清理任务的压缩包现场同时删除"
    assert (env.uploads / ids[-1]).exists()
    assert set(result.removed_directories) >= {
        str(env.output / ids[0]),
        str(env.uploads / ids[0]),
    }
    assert result.retained == set(ids[1:])
    with session_factory() as session:
        assert session.query(TaskRecord).count() == 51, "清理不得删除数据库任务行"


def test_cleanup_is_noop_at_exactly_fifty(monkeypatch, tmp_path: Path) -> None:
    """恰好 50 个任务时不触发任何删除。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index) for index in range(50)]

    result = retention.cleanup()

    assert result.removed_directories == []
    assert result.removed_packages == []
    assert _disk_task_ids(env) == set(ids)


def _set_status(task_id: str, status: str) -> None:
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        assert record is not None
        record.status = status
        session.commit()


def test_pending_and_running_tasks_are_never_cleaned(monkeypatch, tmp_path: Path) -> None:
    """执行中任务即使最旧也必须保留，其余超出 50 的按最近运行时间清理。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index) for index in range(55)]
    # 把最旧的两个任务改成执行中：即便排序超出最近 50 也必须豁免清理。
    _set_status(ids[0], "running")
    _set_status(ids[1], "pending")

    result = retention.cleanup()

    assert {ids[0], ids[1]} <= result.retained
    assert (env.output / ids[0]).is_dir() and (env.uploads / ids[0]).is_dir()
    assert (env.output / ids[1]).is_dir() and (env.uploads / ids[1]).is_dir()
    # 保留集合 = 最近 50（seed-05..seed-54）∪ 两个执行中任务 → seed-02..seed-04 被清理
    assert _disk_task_ids(env) == set(ids[5:]) | {ids[0], ids[1]}
    assert not (env.output / ids[2]).exists() and not (env.output / ids[4]).exists()


def test_never_run_tasks_sort_by_created_at(monkeypatch, tmp_path: Path) -> None:
    """从未运行的任务按创建时间参与排序，最旧的被清理。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index, last_run=False) for index in range(51)]

    retention.cleanup()

    assert not (env.output / ids[0]).exists()
    assert (env.output / ids[1]).is_dir()
    assert (env.uploads / ids[0]).exists() is False


def test_cleanup_failure_is_logged_and_other_removals_continue(monkeypatch, tmp_path: Path, capsys) -> None:
    """单个任务 purge 失败保留可重试 job，不影响其他任务的清理。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index) for index in range(52)]
    failing = env.output / ids[0]
    real_remove_path = kpi_point_publish._remove_path

    def flaky_remove_path(path: Path, relative_path: str) -> None:
        if path.resolve(strict=False) == failing.resolve(strict=False):
            raise OSError("模拟删除失败")
        real_remove_path(path, relative_path)

    monkeypatch.setattr(kpi_point_publish, "_remove_path", flaky_remove_path)

    result = retention.cleanup()

    assert str(failing) in result.failed_paths
    assert failing.is_dir(), "删除失败的任务现场保留，等待 job 重试"
    assert not (env.output / ids[1]).exists(), "其他超期任务继续清理"
    assert not (env.uploads / ids[1]).exists()
    with session_factory() as session:
        job = (
            session.query(TaskDataPurgeJob)
            .filter(
                TaskDataPurgeJob.task_id == ids[0],
                TaskDataPurgeJob.job_kind == "retention",
            )
            .one()
        )
        assert job.status == "failed"
        assert job.error_code == "purge_io_failed"
        assert job.next_retry_at is not None
    captured = capsys.readouterr()
    assert "scene_cleanup_failed" in captured.out + captured.err, "删除失败必须留日志"


def test_retention_marks_active_generation_files_purged_without_deleting_manifest(monkeypatch, tmp_path: Path) -> None:
    """Retention 通过 purge job 删文件，但 active generation、文件索引和任务行继续保留。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index) for index in range(51)]
    generation_id, file_id = _seed_generation(ids[0])

    result = retention.cleanup()

    assert str(env.output / ids[0]) in result.removed_directories
    assert not (env.output / ids[0]).exists()
    assert not (env.uploads / ids[0]).exists()
    with session_factory() as session:
        assert session.get(TaskRecord, ids[0]) is not None
        generation = session.get(TaskKpiPointGeneration, generation_id)
        point_file = session.get(TaskKpiPointFile, file_id)
        assert generation is not None and generation.status == "active"
        assert generation.files_purged_at is not None
        assert point_file is not None and point_file.purged_at is not None
        job = (
            session.query(TaskDataPurgeJob)
            .filter(
                TaskDataPurgeJob.task_id == ids[0],
                TaskDataPurgeJob.job_kind == "retention",
            )
            .one()
        )
        assert job.status == "completed"
        assert job.paths == [f"output:{ids[0]}", f"uploads:{ids[0]}"]


def test_retention_is_blocked_by_unexpired_read_lease(monkeypatch, tmp_path: Path) -> None:
    """证据读取租约未过期时不得清理任务文件，也不得创建 purge job。"""
    env = setup_env(tmp_path, monkeypatch)
    ids = [_seed(env, index=index) for index in range(51)]
    generation_id, _ = _seed_generation(ids[0])
    lease_id = _seed_lease(ids[0], generation_id, expires_at=datetime.now(UTC) + timedelta(hours=1))

    blocked = retention.cleanup()

    assert ids[0] in blocked.blocked_tasks
    assert (env.output / ids[0]).is_dir()
    with session_factory() as session:
        assert (
            session.query(TaskDataPurgeJob)
            .filter(
                TaskDataPurgeJob.task_id == ids[0],
                TaskDataPurgeJob.job_kind == "retention",
            )
            .count()
            == 0
        )
        lease = session.get(TaskKpiPointReadLease, lease_id)
        assert lease is not None
        lease.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()

    cleaned = retention.cleanup()

    assert ids[0] not in cleaned.blocked_tasks
    assert not (env.output / ids[0]).exists()


def test_terminal_task_triggers_retention_cleanup(monkeypatch, tmp_path: Path) -> None:
    """任务终态发布后自动执行留存清理，无需人工干预。"""
    from app.services.retention import CleanupResult

    env = setup_env(tmp_path, monkeypatch)
    calls: list[dict] = []

    def spy(**kwargs) -> CleanupResult:
        calls.append(kwargs)
        return CleanupResult()

    monkeypatch.setattr(retention, "cleanup", spy)
    task_id = upload_package(env, client, name="终态触发清理")
    wait_for_task(client, task_id)

    deadline = time.time() + 10
    while not calls and time.time() < deadline:
        time.sleep(0.02)

    assert calls, "任务终态必须触发留存清理"
    assert calls[0]["uploads"] == env.uploads
    assert calls[0]["output"] == env.output


def test_cleanup_failure_never_changes_task_terminal_state(monkeypatch, tmp_path: Path) -> None:
    """清理自身异常只记日志，不改任务终态、不阻塞发布。"""
    env = setup_env(tmp_path, monkeypatch)

    def boom(**kwargs):
        raise RuntimeError("模拟清理异常")

    monkeypatch.setattr(retention, "cleanup", boom)
    task_id = upload_package(env, client, name="清理异常不阻断")
    task = wait_for_task(client, task_id)

    assert task["status"] == "completed"
    assert task["completed_at"] is not None and task["duration_ms"] >= 0


def test_cleanup_never_deletes_unknown_directories_or_unconsumed_packages(monkeypatch, tmp_path: Path) -> None:
    """安全不变式：不属于任何已知任务的目录与未消费散包不删除（data-model 留存与恢复）。"""
    env = setup_env(tmp_path, monkeypatch)
    _seed(env, index=0)

    orphan_output = env.output / "task-manual-orphan"
    orphan_output.mkdir(parents=True, exist_ok=True)
    (orphan_output / "task.json").write_text("{}", encoding="utf-8")
    orphan_upload = env.uploads / "task-manual-orphan"
    orphan_upload.mkdir(parents=True, exist_ok=True)

    stray_package = env.uploads / "manual-drop.zip"
    stray_package.write_bytes(b"PK\x03\x04")

    result = retention.cleanup()

    assert orphan_output.is_dir()
    assert orphan_upload.is_dir()
    assert stray_package.is_file()
    assert str(orphan_output) in result.skipped_unknown
    assert result.removed_directories == []
    assert result.removed_packages == []
