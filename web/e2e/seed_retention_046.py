"""为 046 retention E2E 生成 51 个真实巡检任务，让自动留存清理触发一次。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.models.db import TaskRecord, init_db, session_factory
from app.models.rule_assignments import RuleAssignmentPatchRequest
from app.models.schemas import PackageKind
from app.services import retention, task_db
from app.services.auth import AuthSession
from app.services.rule_network_assignments import update_rule_assignment
from app.services.tasks import task_service


def _fingerprint(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def _wait_completed(task_id: str, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_factory() as session:
            row = session.get(TaskRecord, task_id)
            status = row.status if row else None
        if status == "failed":
            raise RuntimeError(f"retention seed task failed: {task_id}")
        if status == "completed":
            time.sleep(0.15)
            return
        time.sleep(0.05)
    raise TimeoutError(f"retention seed task timeout: {task_id}")


def main() -> None:
    e2e_dir = Path(os.environ["PATROLX_RETENTION_E2E_DIR"]).resolve()
    source_package = Path(os.environ["PATROLX_RETENTION_SOURCE_PACKAGE"]).resolve()
    output_dir = Path(os.environ["PATROLX_OUTPUT_DIR"]).resolve()
    uploads_dir = Path(os.environ["PATROLX_UPLOADS_DIR"]).resolve()
    e2e_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    uploads_dir.mkdir(parents=True, exist_ok=True)
    init_db()
    assignment = update_rule_assignment(
        "kpi.measurement_units",
        RuleAssignmentPatchRequest(expected_revision=0, network_element_types=["UMF"]),
        actor=AuthSession(token="retention-seed", username="retention-seed", role="admin"),
        source="e2e-seed",
    )
    assert assignment.network_element_types == ["UMF"]

    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    task_ids: list[str] = []
    before_fingerprint = _fingerprint(source_package)

    for index in range(1, 52):
        filename = f"KPI_Retention_046_Scene_{index:02d}.zip"
        created = task_service.reserve(
            filename,
            filename.removesuffix(".zip"),
            "北京",
            "移动",
            None,
            product="UMF",
            package_kind=PackageKind.INSPECTION,
        )
        task_id = created.task_id
        task_ids.append(task_id)
        task_upload_dir = uploads_dir / task_id
        task_upload_dir.mkdir(parents=True, exist_ok=True)
        package_path = task_upload_dir / filename
        shutil.copyfile(source_package, package_path)
        task_db.set_package_checksum(task_id, hashlib.sha256(package_path.read_bytes()).hexdigest())
        task_service.submit(task_id)
        _wait_completed(task_id)
        with session_factory() as session:
            row = session.get(TaskRecord, task_id)
            if row is None:
                raise RuntimeError(f"missing task record: {task_id}")
            row.created_at = base + timedelta(minutes=index)
            row.completed_at = base + timedelta(minutes=index)
            session.commit()

    with session_factory() as session:
        rows = session.query(TaskRecord).order_by(TaskRecord.created_at, TaskRecord.task_id).all()
        all_ids = [row.task_id for row in rows if row.task_id in set(task_ids)]

    cleaned_task_id = all_ids[0]
    retained_task_ids = all_ids[1:]
    first = retention.cleanup()
    duplicate = retention.cleanup()
    purged_tasks = first.purged_tasks
    report = {
        "package_file": source_package.name,
        "package_checksum": before_fingerprint["sha256"],
        "seeded_task_ids": all_ids,
        "cleaned_task_id": cleaned_task_id,
        "newest_task_id": all_ids[-1],
        "retained_task_ids": retained_task_ids,
        "purged_tasks": purged_tasks,
        "already_cleaned": first.already_cleaned,
        "failed_tasks": first.failed_tasks,
        "duplicate_cleanup": {
            "purged_tasks": duplicate.purged_tasks,
            "already_cleaned": duplicate.already_cleaned,
            "failed_tasks": duplicate.failed_tasks,
        },
        "package_fingerprint": {
            "before": before_fingerprint,
            "after": _fingerprint(source_package),
        },
        "fence_matrix": [
            {
                "task_id": cleaned_task_id,
                "expected_status": 410,
                "expected_code": "TASK_DATA_PURGED",
            },
            {
                "task_id": all_ids[-1],
                "expected_status": 200,
                "expected_code": None,
            },
        ],
    }
    (e2e_dir / "retention-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(f"seeded {len(all_ids)} tasks; cleaned={cleaned_task_id}")


if __name__ == "__main__":
    main()
