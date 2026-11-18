import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import _upload, _wait

from app.core.config import settings
from app.main import app
from app.models.db import TaskDataPurgeJob, TaskRecord, session_factory
from app.models.schemas import TaskStatus
from app.services import kpi_point_publish, store
from app.services.tasks import task_service


def test_delete_running_task_is_rejected_and_does_not_resurrect(monkeypatch) -> None:
    client = TestClient(app)
    task_id = _upload("delete-running.zip")
    _wait(task_id)

    release = threading.Event()
    original = store.load_task_meta(settings.output, task_id)
    assert original is not None

    started = threading.Event()

    def blocked_run(_package, **kwargs):
        started.set()
        release.wait(timeout=3)
        completed = original.model_copy(update={"status": TaskStatus.COMPLETED, "completed_at": None})
        store.save_task_meta(settings.output, completed)
        return completed

    monkeypatch.setattr("app.services.tasks.run_task", blocked_run)
    assert task_service.rerun(task_id, None) is True

    assert started.wait(timeout=2)

    resp = client.delete(f"/api/v2/tasks/{task_id}")
    assert resp.status_code == 409
    release.set()
    time.sleep(0.1)
    assert task_service.get(task_id) is not None


def test_delete_failure_returns_204_and_keeps_retryable_purge_job(monkeypatch) -> None:
    """文件删除失败也必须先完成逻辑删除，并保留可重试的物理清理任务。"""
    client = TestClient(app)
    task_id = _upload("delete-failed.zip")
    _wait(task_id)
    task_dir = settings.output / task_id
    upload_dir = settings.uploads / task_id
    assert task_dir.is_dir() and upload_dir.is_dir()

    should_fail = True
    real_remove_path = kpi_point_publish._remove_path

    def flaky_remove_path(path, relative_path):
        if should_fail and path.resolve(strict=False) == task_dir.resolve(strict=False):
            raise OSError(39, "The directory is not empty")
        real_remove_path(path, relative_path)

    monkeypatch.setattr(kpi_point_publish, "_remove_path", flaky_remove_path)
    resp = client.delete(f"/api/v2/tasks/{task_id}")

    assert resp.status_code == 204
    assert client.get(f"/api/v2/tasks/{task_id}").status_code == 404
    assert all(task["task_id"] != task_id for task in client.get("/api/v2/tasks").json()["items"])
    assert task_dir.is_dir(), "失败时物理现场保留，等待 job 重试"
    with session_factory() as session:
        assert session.get(TaskRecord, task_id) is None
        job = session.scalars(
            select(TaskDataPurgeJob).where(
                TaskDataPurgeJob.task_id == task_id,
                TaskDataPurgeJob.job_kind == "task_data",
            )
        ).one()
        assert job.status == "failed"
        assert job.error_code == "purge_io_failed"
        assert job.next_retry_at is not None
        retry_at = job.next_retry_at
        job_id = job.job_id

    should_fail = False
    assert kpi_point_publish.claim_purge_job(job_id, now=retry_at) is not None
    result = kpi_point_publish.run_purge_job(
        job_id,
        root=settings.output,
        uploads_root=settings.uploads,
        now=retry_at,
    )
    assert result.status == "completed"
    assert not task_dir.exists()
    assert not upload_dir.exists()


def test_delete_pending_task_is_rejected_without_creating_job(monkeypatch) -> None:
    """排队中的任务必须先完成或取消，不能进入删除 fence。"""
    client = TestClient(app)
    task_id = _upload("delete-pending.zip")
    _wait(task_id)
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        assert record is not None
        record.status = TaskStatus.PENDING.value
        session.commit()

    resp = client.delete(f"/api/v2/tasks/{task_id}")

    assert resp.status_code == 409
    assert resp.json()["code"] == "task_busy"
    with session_factory() as session:
        assert session.get(TaskRecord, task_id) is not None
        assert session.scalars(select(TaskDataPurgeJob).where(TaskDataPurgeJob.task_id == task_id)).first() is None
    with session_factory() as session:
        record = session.get(TaskRecord, task_id)
        assert record is not None
        record.status = TaskStatus.COMPLETED.value
        session.commit()


def test_completed_task_without_task_json_falls_back_to_record(monkeypatch) -> None:
    """现场 task.json 被删除时，列表仍从数据库给出与删除前完全一致的任务数据。"""
    client = TestClient(app)
    task_id = _upload("delete-partial-meta.zip")
    _wait(task_id)
    before = next(task for task in client.get("/api/v2/tasks").json()["items"] if task["task_id"] == task_id)

    (settings.output / task_id / "task.json").unlink()

    listing = client.get("/api/v2/tasks").json()
    fallback = next(task for task in listing["items"] if task["task_id"] == task_id)
    assert fallback["status"] == "completed"
    assert fallback["stats"]["total"] > 0
    assert fallback == before
