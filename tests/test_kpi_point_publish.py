"""043 T017-T021：KPI 点 generation 生命周期基础设施验收测试。

覆盖：
- scope key 稳定性与跨进程文件锁（非阻塞竞争、不 glob、不越界）。
- ``TaskKpiPointGenerationLock`` CAS 获取、TTL、heartbeat、过期抢占、release。
- ``TaskKpiPointReadLease`` 获取、heartbeat、release 与过期判定；未过期 lease
  阻止 generation 文件清理，过期后可清理。
- ``TaskDataPurgeJob`` 幂等入队、claim、成功/失败/重试、缺失文件幂等成功、
  路径安全（拒绝绝对路径/``..``/symlink 逃逸），只删除显式列出的相对路径。
- staging 目录命名、原子 rename、崩溃恢复（stale generation 清理）基础函数。
- ``recover_stale_generations`` 只做 DB 驱动清理，绝不扫描真实数据目录或触碰台账表。

目标 API 位于 ``app/services/kpi_point_publish.py``。
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[1]

_NOW = datetime(2026, 11, 17, 8, 0, 0, tzinfo=UTC)
_TASK_ID = "task-kpi-point-publish"
_NETWORK_TYPE = "UMF"
_RULE_CODE = "kpi.measurement_units"
_OWNER_A = "owner-a"
_OWNER_B = "owner-b"
_TTL = timedelta(seconds=60)
_LEASE_TTL = timedelta(seconds=30)
_LOCK_TABLE = "task_kpi_point_generation_locks"
_LEASE_TABLE = "task_kpi_point_read_leases"
_JOB_TABLE = "task_data_purge_jobs"


def _publish_api() -> SimpleNamespace:
    """惰性导入目标 API；模块缺失时每个用例单独 RED。"""
    from app.services import kpi_point_publish

    return kpi_point_publish


def _create_test_engine(path: Path) -> Engine:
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
def publish_db(tmp_path: Path) -> Iterator[Engine]:
    """独立临时 SQLite，按当前 ORM 元数据建表，连接级开启外键。"""
    from app.models.db import Base

    engine = _create_test_engine(tmp_path / "kpi-publish.db")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _session(engine: Engine) -> Session:
    return Session(bind=engine, autoflush=False, expire_on_commit=False)


def _add_task(engine: Engine, task_id: str = _TASK_ID) -> None:
    from app.models.db import TaskRecord

    with _session(engine) as db:
        db.add(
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
        db.commit()


def _add_generation(
    engine: Engine,
    *,
    generation_id: str,
    status: str,
    task_id: str = _TASK_ID,
    generation_seq: int = 1,
) -> None:
    from app.models.db import TaskKpiPointGeneration

    with _session(engine) as db:
        db.add(
            TaskKpiPointGeneration(
                generation_id=generation_id,
                task_id=task_id,
                network_element_type=_NETWORK_TYPE,
                source_rule_code=_RULE_CODE,
                owner_key=f"rule:{_RULE_CODE}",
                rule_version="3.4.0",
                generation_seq=generation_seq,
                status=status,
                manifest_path=f"kpi/points/{generation_id}/manifest.json",
                manifest_digest="0" * 64,
                schema_version=1,
                file_count=0,
                point_count=0,
                byte_count=0,
                created_at=_NOW,
            )
        )
        db.commit()


def _add_file(
    engine: Engine,
    *,
    generation_id: str,
    relative_path: str,
    file_id: str | None = None,
) -> None:
    from app.models.db import TaskKpiPointFile

    with _session(engine) as db:
        db.add(
            TaskKpiPointFile(
                file_id=file_id or f"file-{relative_path.split('/')[-1]}",
                generation_id=generation_id,
                task_id=_TASK_ID,
                network_element_type=_NETWORK_TYPE,
                source_rule_code=_RULE_CODE,
                measurement_unit_id="MU_MEDIA",
                metric_resource_id="ME_1",
                partition_key="MU_MEDIA/ME_1/2026-11-16",
                data_date=date(2026, 11, 16),
                relative_path=relative_path,
                sha256="0" * 64,
                byte_count=10,
                row_count=1,
                row_group_count=1,
                created_at=_NOW,
            )
        )
        db.commit()


def _add_lease(
    engine: Engine,
    *,
    generation_id: str,
    lease_id: str,
    expires_at: datetime,
    heartbeat_at: datetime = _NOW,
) -> None:
    from app.models.db import TaskKpiPointReadLease

    with _session(engine) as db:
        db.add(
            TaskKpiPointReadLease(
                lease_id=lease_id,
                generation_id=generation_id,
                task_id=_TASK_ID,
                owner_token=_OWNER_A,
                acquired_at=_NOW,
                heartbeat_at=heartbeat_at,
                expires_at=expires_at,
            )
        )
        db.commit()


def _row_count(engine: Engine, table: str) -> int:
    from sqlalchemy import text

    with engine.connect() as connection:
        return int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def _make_cleanup_scene(tmp_path: Path) -> tuple[Path, Engine]:
    """构造 superseded generation + 真实点文件 + manifest 的清理现场。"""
    from app.models.db import Base
    from app.services.kpi_point_publish import scope_key

    engine = _create_test_engine(tmp_path / "kpi-publish.db")
    Base.metadata.create_all(engine)
    _add_task(engine)
    gen_id = "gen-superseded-1"
    _add_generation(engine, generation_id=gen_id, status="superseded")
    manifest = "kpi/points/gen-superseded-1/manifest.json"
    point = "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"
    _add_file(engine, generation_id=gen_id, relative_path=point)
    root = tmp_path / "output"
    task_root = root / _TASK_ID
    manifest_path = task_root / manifest
    point_path = task_root / point
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}", encoding="utf-8")
    point_path.parent.mkdir(parents=True, exist_ok=True)
    point_path.write_bytes(b"parquet-bytes")
    scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE)
    return root, engine


# ---------------------------------------------------------------------------
# scope key 与跨进程文件锁
# ---------------------------------------------------------------------------


def test_scope_key_is_stable_and_scoped() -> None:
    api = _publish_api()
    assert api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE) == api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE)
    assert api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE) != api.scope_key("task-other", _NETWORK_TYPE, _RULE_CODE)
    assert api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE) != api.scope_key(_TASK_ID, "OTHER", _RULE_CODE)
    key = api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE)
    assert len(key) == 64
    assert all(c in "0123456789abcdef" for c in key)


def test_scope_file_lock_is_cross_process(tmp_path: Path) -> None:
    api = _publish_api()
    scope = api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE)
    child = (
        "import sys\n"
        "from pathlib import Path\n"
        "from app.services.kpi_point_publish import scope_key, scope_file_lock, KpiPointPublishError\n"
        "root, task_id, net, rule = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]\n"
        "try:\n"
        "    with scope_file_lock(scope_key(task_id, net, rule), root=Path(root)):\n"
        "        print('ACQUIRED')\n"
        "except KpiPointPublishError as exc:\n"
        "    print(f'BUSY:{exc.code}')\n"
    )
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    cmd = [sys.executable, "-c", child, str(tmp_path), _TASK_ID, _NETWORK_TYPE, _RULE_CODE]

    # 无竞争者时子进程可获取。
    released = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert released.returncode == 0
    assert "ACQUIRED" in released.stdout

    # 父进程持锁期间，子进程非阻塞获取必须失败。
    with api.scope_file_lock(scope, root=tmp_path):
        busy = subprocess.run(cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=60)
        assert busy.returncode == 0
        assert "BUSY:lock_busy" in busy.stdout


# ---------------------------------------------------------------------------
# TaskKpiPointGenerationLock
# ---------------------------------------------------------------------------


def test_scope_lock_cas_acquire_heartbeat_release(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    scope = api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE)

    with _session(publish_db) as db:
        lock = api.acquire_scope_lock(
            _TASK_ID, _NETWORK_TYPE, _RULE_CODE, owner_token=_OWNER_A, ttl=_TTL, session=db, now=_NOW
        )
        assert lock.scope_key == scope
        assert lock.owner_token == _OWNER_A
        assert lock.acquired_at == _NOW
        assert lock.expires_at == _NOW + _TTL

        refreshed = api.heartbeat_scope_lock(scope, _OWNER_A, ttl=_TTL, session=db, now=_NOW + timedelta(seconds=10))
        assert refreshed is not None
        assert refreshed.heartbeat_at == _NOW + timedelta(seconds=10)
        assert refreshed.expires_at == _NOW + timedelta(seconds=10) + _TTL

        assert api.release_scope_lock(scope, _OWNER_A, session=db) is True
        assert api.release_scope_lock(scope, _OWNER_A, session=db) is False


def test_scope_lock_busy_until_expiry_then_takeover(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)

    with _session(publish_db) as db:
        api.acquire_scope_lock(
            _TASK_ID, _NETWORK_TYPE, _RULE_CODE, owner_token=_OWNER_A, ttl=_TTL, session=db, now=_NOW
        )

        # 未过期：B 获取失败。
        with pytest.raises(api.KpiPointPublishError) as excinfo:
            api.acquire_scope_lock(
                _TASK_ID,
                _NETWORK_TYPE,
                _RULE_CODE,
                owner_token=_OWNER_B,
                ttl=_TTL,
                session=db,
                now=_NOW + timedelta(seconds=10),
            )
        assert excinfo.value.code == "scope_lock_busy"

        # TTL 过期：B 抢占成功。
        lock_b = api.acquire_scope_lock(
            _TASK_ID,
            _NETWORK_TYPE,
            _RULE_CODE,
            owner_token=_OWNER_B,
            ttl=_TTL,
            session=db,
            now=_NOW + _TTL + timedelta(seconds=1),
        )
        assert lock_b.owner_token == _OWNER_B
        assert lock_b.expires_at == _NOW + _TTL + timedelta(seconds=1) + _TTL


def test_scope_lock_heartbeat_lost_and_release_token_mismatch(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    scope = api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE)

    with _session(publish_db) as db:
        api.acquire_scope_lock(
            _TASK_ID, _NETWORK_TYPE, _RULE_CODE, owner_token=_OWNER_A, ttl=_TTL, session=db, now=_NOW
        )

        # 错误 token heartbeat：丢失锁。
        assert api.heartbeat_scope_lock(scope, "wrong-token", ttl=_TTL, session=db, now=_NOW) is None
        # 错误 token release：不释放。
        assert api.release_scope_lock(scope, "wrong-token", session=db) is False
        assert api.release_scope_lock(scope, _OWNER_A, session=db) is True
        # 释放后 heartbeat：丢失锁。
        assert api.heartbeat_scope_lock(scope, _OWNER_A, ttl=_TTL, session=db, now=_NOW) is None


# ---------------------------------------------------------------------------
# TaskKpiPointReadLease
# ---------------------------------------------------------------------------


def test_read_lease_acquire_heartbeat_release(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    _add_generation(publish_db, generation_id="gen-active-1", status="active")

    with _session(publish_db) as db:
        lease = api.acquire_read_lease(
            "gen-active-1", _TASK_ID, owner_token=_OWNER_A, ttl=_LEASE_TTL, session=db, now=_NOW
        )
        assert lease.generation_id == "gen-active-1"
        assert lease.owner_token == _OWNER_A
        assert lease.expires_at == _NOW + _LEASE_TTL
        assert api.lease_expired(lease, now=_NOW + _LEASE_TTL + timedelta(seconds=1)) is True
        assert api.lease_expired(lease, now=_NOW + timedelta(seconds=1)) is False

        refreshed = api.heartbeat_read_lease(
            lease.lease_id, _OWNER_A, ttl=_LEASE_TTL, session=db, now=_NOW + timedelta(seconds=5)
        )
        assert refreshed is not None
        assert refreshed.expires_at == _NOW + timedelta(seconds=5) + _LEASE_TTL

        assert api.release_read_lease(lease.lease_id, _OWNER_A, session=db) is True
        assert api.release_read_lease(lease.lease_id, _OWNER_A, session=db) is False
        assert api.heartbeat_read_lease(lease.lease_id, _OWNER_A, ttl=_LEASE_TTL, session=db, now=_NOW) is None


def test_cleanup_blocked_by_unexpired_lease_then_cleaned_after_expiry(tmp_path: Path) -> None:
    root, engine = _make_cleanup_scene(tmp_path)
    api = _publish_api()
    gen_id = "gen-superseded-1"

    _add_lease(
        engine,
        generation_id=gen_id,
        lease_id="lease-1",
        expires_at=_NOW + _LEASE_TTL,
        heartbeat_at=_NOW,
    )

    with _session(engine) as db:
        # 未过期 lease：清理返回 blocked，不创建 purge job，文件保留。
        blocked = api.cleanup_generation_files(gen_id, root=root, session=db, now=_NOW + timedelta(seconds=1))
        assert blocked.outcome == "blocked"
        assert blocked.reason == "lease_active"
        assert _row_count(engine, _JOB_TABLE) == 0
        assert (
            root / _TASK_ID / "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"
        ).exists()

        # lease 过期（无 heartbeat 续约）：清理成功，文件删除，generation 标记 cleaned。
        cleaned = api.cleanup_generation_files(
            gen_id, root=root, session=db, now=_NOW + _LEASE_TTL + timedelta(seconds=1)
        )
        assert cleaned.outcome == "cleaned"
        assert cleaned.job_id is not None
        assert not (
            root / _TASK_ID / "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"
        ).exists()
        assert not (root / _TASK_ID / "kpi/points/gen-superseded-1/manifest.json").exists()
        with _session(engine) as check:
            from app.models.db import TaskKpiPointGeneration

            gen = check.get(TaskKpiPointGeneration, gen_id)
            assert gen is not None
            assert gen.status == "cleaned"
            assert gen.cleaned_at == (_NOW + _LEASE_TTL + timedelta(seconds=1)).replace(tzinfo=None)


def test_cleanup_skips_active_and_missing_generations(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    _add_generation(publish_db, generation_id="gen-active-9", status="active")
    point = "kpi/points/gen-active-9/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"
    _add_file(publish_db, generation_id="gen-active-9", relative_path=point)

    with _session(publish_db) as db:
        active = api.cleanup_generation_files("gen-active-9", session=db, now=_NOW)
        assert active.outcome == "skipped"
        assert active.reason == "active_generation"
        missing = api.cleanup_generation_files("gen-does-not-exist", session=db, now=_NOW)
        assert missing.outcome == "skipped"
        assert missing.reason == "generation_not_found"
        assert _row_count(publish_db, _JOB_TABLE) == 0


# ---------------------------------------------------------------------------
# TaskDataPurgeJob
# ---------------------------------------------------------------------------


def test_enqueue_purge_job_is_idempotent(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    paths = ["kpi/points/gen-1/manifest.json", "kpi/points/gen-1/part-00000.parquet"]

    with _session(publish_db) as db:
        first = api.enqueue_purge_job(_TASK_ID, job_kind="generation_cleanup", paths=paths, session=db, now=_NOW)
        second = api.enqueue_purge_job(_TASK_ID, job_kind="generation_cleanup", paths=paths, session=db, now=_NOW)
        assert first.job_id == second.job_id
        assert first.request_fingerprint == second.request_fingerprint
        assert first.status == "pending"
        assert _row_count(publish_db, _JOB_TABLE) == 1

        other = api.enqueue_purge_job(
            _TASK_ID, job_kind="generation_cleanup", paths=["kpi/points/gen-2/manifest.json"], session=db, now=_NOW
        )
        assert other.job_id != first.job_id
        assert _row_count(publish_db, _JOB_TABLE) == 2


def test_enqueue_purge_job_starts_new_cycle_after_completion(tmp_path: Path) -> None:
    """同一路径在清理完成后重新出现时，必须生成新的可执行 job。"""
    root, engine = _make_cleanup_scene(tmp_path)
    api = _publish_api()
    task_root = root / _TASK_ID
    point = "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"

    with _session(engine) as db:
        first = api.enqueue_purge_job(
            _TASK_ID,
            job_kind="generation_cleanup",
            paths=[point],
            session=db,
            now=_NOW,
        )
        assert api.claim_purge_job(first.job_id, session=db, now=_NOW) is not None
        assert api.run_purge_job(first.job_id, root=root, session=db, now=_NOW).status == "completed"
        assert not (task_root / point).exists()

        (task_root / point).parent.mkdir(parents=True, exist_ok=True)
        (task_root / point).write_bytes(b"recreated")
        second = api.enqueue_purge_job(
            _TASK_ID,
            job_kind="generation_cleanup",
            paths=[point],
            session=db,
            now=_NOW + timedelta(seconds=1),
        )

        assert second.job_id != first.job_id
        assert second.status == "pending"
        assert api.claim_purge_job(second.job_id, session=db, now=_NOW + timedelta(seconds=1)) is not None
        assert (
            api.run_purge_job(
                second.job_id,
                root=root,
                session=db,
                now=_NOW + timedelta(seconds=1),
            ).status
            == "completed"
        )

    assert not (task_root / point).exists()
    assert _row_count(engine, _JOB_TABLE) == 2


def test_claim_purge_job_transitions_pending_to_running(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    with _session(publish_db) as db:
        job = api.enqueue_purge_job(
            _TASK_ID, job_kind="generation_cleanup", paths=["kpi/points/gen-1/manifest.json"], session=db, now=_NOW
        )
        claimed = api.claim_purge_job(job.job_id, session=db, now=_NOW)
        assert claimed is not None
        assert claimed.status == "running"
        assert claimed.attempt_count == 1
        assert claimed.started_at == _NOW
        # running 中不可重复 claim。
        assert api.claim_purge_job(job.job_id, session=db, now=_NOW) is None


def test_run_purge_job_deletes_only_listed_paths_and_missing_is_success(tmp_path: Path) -> None:
    root, engine = _make_cleanup_scene(tmp_path)
    api = _publish_api()
    task_root = root / _TASK_ID
    point = "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"
    manifest = "kpi/points/gen-superseded-1/manifest.json"
    sibling = task_root / "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/sibling.parquet"
    sibling.parent.mkdir(parents=True, exist_ok=True)
    sibling.write_bytes(b"sibling")
    missing = "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00001.parquet"

    with _session(engine) as db:
        job = api.enqueue_purge_job(
            _TASK_ID, job_kind="generation_cleanup", paths=[point, manifest, missing], session=db, now=_NOW
        )
        api.claim_purge_job(job.job_id, session=db, now=_NOW)
        result = api.run_purge_job(job.job_id, root=root, session=db, now=_NOW)

    assert result.status == "completed"
    assert set(result.deleted_paths) == {point, manifest}
    assert tuple(result.missing_paths) == (missing,)
    assert not (task_root / point).exists()
    assert not (task_root / manifest).exists()
    # 未列出的文件必须保留：绝不 glob 或宽泛删除。
    assert sibling.exists()


def test_purge_job_rejects_unsafe_paths_at_enqueue(publish_db: Engine) -> None:
    api = _publish_api()
    _add_task(publish_db)
    with _session(publish_db) as db:
        for unsafe in ("../escape", "/etc/passwd", "kpi\\points\\win", "kpi/points/\x00nul"):
            with pytest.raises(api.KpiPointPublishError) as excinfo:
                api.enqueue_purge_job(_TASK_ID, job_kind="generation_cleanup", paths=[unsafe], session=db, now=_NOW)
            assert excinfo.value.code == "path_unsafe"
        assert _row_count(publish_db, _JOB_TABLE) == 0


def test_run_purge_job_fails_on_symlink_escape(tmp_path: Path) -> None:
    root, engine = _make_cleanup_scene(tmp_path)
    api = _publish_api()
    task_root = root / _TASK_ID
    target = tmp_path / "outside-target"
    target.write_text("secret", encoding="utf-8")
    symlink = task_root / "kpi/points/gen-superseded-1/evil"
    symlink.parent.mkdir(parents=True, exist_ok=True)
    symlink.symlink_to(target)

    with _session(engine) as db:
        job = api.enqueue_purge_job(
            _TASK_ID, job_kind="generation_cleanup", paths=["kpi/points/gen-superseded-1/evil"], session=db, now=_NOW
        )
        api.claim_purge_job(job.job_id, session=db, now=_NOW)
        result = api.run_purge_job(job.job_id, root=root, session=db, now=_NOW)

    assert result.status == "failed"
    assert result.error_code == "path_unsafe"
    assert symlink.is_symlink()
    assert target.read_text(encoding="utf-8") == "secret"


def test_run_purge_job_failure_is_retryable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, engine = _make_cleanup_scene(tmp_path)
    api = _publish_api()
    task_root = root / _TASK_ID
    point = "kpi/points/gen-superseded-1/MU_MEDIA/ME_1/data_date=2026-11-16/part-00000.parquet"
    manifest = "kpi/points/gen-superseded-1/manifest.json"

    def _failing_remove(resolved: Path, relative_path: str) -> None:
        raise OSError("injected io failure")

    with _session(engine) as db:
        job = api.enqueue_purge_job(
            _TASK_ID, job_kind="generation_cleanup", paths=[point, manifest], session=db, now=_NOW
        )
        api.claim_purge_job(job.job_id, session=db, now=_NOW)
        monkeypatch.setattr(api, "_remove_path", _failing_remove)
        failed = api.run_purge_job(job.job_id, root=root, session=db, now=_NOW)
        assert failed.status == "failed"
        assert failed.error_code == "purge_io_failed"
        assert failed.next_retry_at == _NOW + api.KPI_POINT_PURGE_RETRY_DELAY
        assert (task_root / point).exists()

        # 重试：next_retry_at 到期后可再次 claim，attempt_count 递增，成功后删除。
        retry_at = _NOW + api.KPI_POINT_PURGE_RETRY_DELAY + timedelta(seconds=1)
        monkeypatch.undo()
        claimed = api.claim_purge_job(job.job_id, session=db, now=retry_at)
        assert claimed is not None
        assert claimed.attempt_count == 2
        ok = api.run_purge_job(job.job_id, root=root, session=db, now=retry_at)
        assert ok.status == "completed"
        assert set(ok.deleted_paths) == {point, manifest}
        assert not (task_root / point).exists()


# ---------------------------------------------------------------------------
# staging 目录与崩溃恢复
# ---------------------------------------------------------------------------


def test_staging_dir_create_publish_remove_and_atomic_rename(tmp_path: Path) -> None:
    api = _publish_api()
    task_root = tmp_path / "output" / _TASK_ID
    gen_id = "gen-staging-1"

    staging = api.create_staging_dir(task_root, gen_id)
    assert staging == task_root / "kpi/points" / f".tmp-{gen_id}"
    assert staging.is_dir()
    sample = staging / "part-00000.parquet"
    sample.write_bytes(b"staging-bytes")

    final = api.publish_staging_dir(task_root, gen_id)
    assert final == task_root / "kpi/points" / gen_id
    assert not staging.exists()
    assert (final / "part-00000.parquet").read_bytes() == b"staging-bytes"

    # 已发布后再发布：staging 不存在。
    with pytest.raises(api.KpiPointPublishError) as excinfo:
        api.publish_staging_dir(task_root, gen_id)
    assert excinfo.value.code == "staging_missing"

    # remove_staging_dir 对不存在目录幂等返回 False。
    assert api.remove_staging_dir(task_root, gen_id) is False


def test_create_staging_dir_rejects_existing(tmp_path: Path) -> None:
    api = _publish_api()
    task_root = tmp_path / "output" / _TASK_ID
    api.create_staging_dir(task_root, "gen-staging-2")
    with pytest.raises(api.KpiPointPublishError) as excinfo:
        api.create_staging_dir(task_root, "gen-staging-2")
    assert excinfo.value.code == "staging_exists"


def test_recover_stale_generations_cleans_and_respects_locks_and_leases(tmp_path: Path) -> None:
    root, engine = _make_cleanup_scene(tmp_path)
    api = _publish_api()
    _add_task(engine, task_id="task-recover-b")
    _add_task(engine, task_id="task-recover-c")

    # 1) superseded + 未过期 lease -> blocked
    _add_lease(engine, generation_id="gen-superseded-1", lease_id="lease-block", expires_at=_NOW + _LEASE_TTL)
    # 2) building + 活跃 scope 锁 -> skipped（发布者仍在工作）
    _add_generation(engine, generation_id="gen-building-active-lock", status="building", generation_seq=2)
    with _session(engine) as db:
        from app.models.db import TaskKpiPointGenerationLock

        db.add(
            TaskKpiPointGenerationLock(
                scope_key=api.scope_key(_TASK_ID, _NETWORK_TYPE, _RULE_CODE),
                owner_token=_OWNER_A,
                acquired_at=_NOW,
                heartbeat_at=_NOW,
                expires_at=_NOW + _TTL,
                task_id=_TASK_ID,
                network_element_type=_NETWORK_TYPE,
                source_rule_code=_RULE_CODE,
            )
        )
        db.commit()
    # 3) building + 无锁（独立任务 scope）-> stale，staging 目录清理
    stale_gen = "gen-building-stale"
    _add_generation(engine, generation_id=stale_gen, status="building", generation_seq=3, task_id="task-recover-c")
    staging_dir = root / "task-recover-c" / "kpi/points" / f".tmp-{stale_gen}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    (staging_dir / "part-00000.parquet").write_bytes(b"orphan-staging")

    with _session(engine) as db:
        result = api.recover_stale_generations(root=root, session=db, now=_NOW + timedelta(seconds=1))

    assert "gen-superseded-1" in result.blocked
    assert "gen-building-active-lock" in result.skipped
    assert stale_gen in result.cleaned
    assert not staging_dir.exists()
    assert _row_count(engine, _LOCK_TABLE) == 1  # 活跃发布锁不被触碰
    assert _row_count(engine, _LEASE_TABLE) == 1  # 未过期 lease 不被触碰
