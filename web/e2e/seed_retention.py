"""为 KPI v7 磁盘留存治理 E2E 准备 51 个任务现场。

场景复用代表性 KPI v7 合成包，并为关键任务发布三点测量历史快照。
独立 retention 清理只删除 ``output/<task_id>/kpi/``；上传包、任务行、普通规则、
报告和执行日志保留。清理后的 completed fence 精确返回 410，而不是把
“没有 v7 快照”误报为“需重建”。
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import uuid
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.models.schemas import RuleResult

from tests.fixtures.make_real_package import build_kpi_v7_fixture

TASK_COUNT = 51
CLEANED_INDEX = 1
SCENE_CLEANED_FENCE_INDEX = 47
REBUILD_REQUIRED_INDEX = 48
NOT_READY_INDEX = 49
LATEST_READY_INDEX = 50
FENCED_READY_INDEX = 51
PUBLISHED_INDEXES = (CLEANED_INDEX, NOT_READY_INDEX, LATEST_READY_INDEX, FENCED_READY_INDEX)
BASE_CREATED_AT = datetime(2026, 8, 1, 0, 0, tzinfo=UTC)
GENERATED_AT = "2026-09-18T10:00:00.000Z"
GENERATION_ID = "g_20260918T100000Z_000000000001"
EVIDENCE_TIMES = (
    "2026-09-16T10:00:00.000Z",
    "2026-09-17T10:00:00.000Z",
    "2026-09-18T10:00:00.000Z",
)
NETWORK_ELEMENT_TYPE = "UMF"
DEVICE_ID = "retention-device-001"


def package_name(index: int) -> str:
    return f"retention-scene-{index:02d}.zip"


def task_id_for(index: int) -> str:
    from app.cli import generate_task_id

    return generate_task_id(package_name(index))


def _package_fingerprint(path: Path) -> dict[str, Any]:
    """核对原始上传包在清理前后不能发生任何变化。"""
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest.hexdigest()}


def _seed_v7_config(database: Path, package: Path) -> dict[str, int]:
    """在导入应用模块的 seed helper 前显式绑定隔离 SQLite。"""
    os.environ["PATROLX_SQLITE_PATH"] = str(database)
    module = importlib.import_module("web.e2e.seed_kpi_v7_config")
    return module._seed_database(database, package)


def _retention_draft(task_id: str, generation_id: str) -> Any:
    """基于稳定 v7 快照测试构造一个属于当前任务的发布草稿。"""
    from app.services.kpi_v7 import snapshot

    snapshot_fixture = importlib.import_module("tests.test_kpi_v7_snapshot")
    draft = deepcopy(snapshot_fixture._draft(snapshot_fixture.GENERATION_1))

    draft.task_id = task_id
    draft.generation_id = generation_id

    config = draft.config_snapshot
    config["task_id"] = task_id
    config["generation_id"] = generation_id

    summary = draft.summary
    summary["task_id"] = task_id
    summary["generation_id"] = generation_id
    summary["config_snapshot_sha256"] = hashlib.sha256(snapshot.canonical_json_bytes(config)).hexdigest()

    evidence_id = snapshot_fixture.EVIDENCE_ID_1
    evidence = draft.evidences[evidence_id]
    evidence["task_id"] = task_id
    evidence["generation_id"] = generation_id
    evidence["points"] = [
        {
            "object_key": "pod-a",
            "measured_at": measured_at,
            "star_at": measured_at,
            "end_at": measured_at,
            "value": value,
            "reliability": "Reliable",
            "cause": "",
            "included_in_calculation": True,
            "exclusion_reason": None,
            "source_file_id": snapshot_fixture.SOURCE_FILE_ID,
            "source_line": index,
        }
        for index, (measured_at, value) in enumerate(zip(EVIDENCE_TIMES, (100.0, 99.0, 98.0), strict=True), start=1)
    ]
    evidence["summary"]["input_point_count"] = 3
    evidence["summary"]["point_count"] = 3
    evidence["summary"]["effective_point_count"] = 3
    evidence["daily_summary"] = [
        {"date": "2026-09-16", "value": 100.0, "aggregation": "min", "point_count": 1},
        {"date": "2026-09-17", "value": 99.0, "aggregation": "min", "point_count": 1},
        {"date": "2026-09-18", "value": 98.0, "aggregation": "min", "point_count": 1},
    ]
    evidence["sources"][0]["row_count"] = 3

    row = draft.rows[0]
    row["data_quality"]["input_point_count"] = 3
    row["data_quality"]["effective_point_count"] = 3
    return draft


def _publish_v7_snapshot(task_id: str) -> dict[str, str]:
    """发布三点证据快照并返回稳定 result/evidence/generation 标识。"""
    from app.core.config import settings
    from app.services.kpi_v7 import snapshot

    generation_id = GENERATION_ID
    draft = _retention_draft(task_id, generation_id)
    task_root = settings.output / task_id
    snapshot.publish_snapshot(task_root, draft)
    row = draft.rows[0]
    evidence = draft.evidences[row["evidence"]["evidence_id"]]
    return {
        "result_id": row["result_id"],
        "evidence_id": evidence["evidence_id"],
        "generation_id": generation_id,
    }


def _simple_rule() -> RuleResult:
    from app.models.schemas import RuleResult, RuleStatus

    return RuleResult(
        code="log.error_density",
        name="日志错误密度",
        category="log",
        priority=1,
        execution_order=0,
        status=RuleStatus.PASS,
        severity="medium",
        summary="日志错误密度正常",
        executed_at=BASE_CREATED_AT,
    )


def _seed_task(index: int, package_bytes: bytes, checksum: str, published_ids: dict[str, dict[str, str]]) -> str:
    from app.core.config import settings
    from app.models.schemas import (
        InspectionTask,
        Summary,
        SystemInspection,
        TaskStats,
    )
    from app.services import task_db
    from app.services.store import save_rule_result, save_system, save_task_meta
    from app.services.task_db import mark_kpi_v7_purge_completed

    task_id = task_id_for(index)
    created_at = BASE_CREATED_AT + timedelta(minutes=index)
    package = package_name(index)
    task_dir = settings.output / task_id
    upload_dir = settings.uploads / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / package).write_bytes(package_bytes)
    (upload_dir / f"{task_id}.zip").write_bytes(package_bytes)

    rule = _simple_rule()
    stats = TaskStats.model_validate({"total": 1, "pass": 1, "warn": 0, "fail": 0, "error": 0, "skip": 0, "systems": 1})
    system = SystemInspection(
        package_file=package,
        package_checksum=checksum,
        status="completed",
        summary=Summary(total=1, pass_=1, warn=0, fail=0, error=0, skip=0),
        rules=[rule.model_copy(update={"metadata": {}, "findings": [], "metrics": []})],
        version="V1",
        customer={
            "device_id": DEVICE_ID,
            "province": "江苏",
            "operator": "移动",
            "product": NETWORK_ELEMENT_TYPE,
        },
    )
    task = InspectionTask(
        task_id=task_id,
        name=f"留存场景 {index:02d}",
        mode="local",
        status="completed",
        trigger="api",
        created_at=created_at,
        completed_at=created_at + timedelta(seconds=30),
        last_run_at=created_at,
        duration_ms=30_000 + index,
        stats=stats,
        system=system,
    )
    save_rule_result(settings.output, task_id, rule)
    save_system(settings.output, task_id, system)
    save_task_meta(settings.output, task, sync_db=False)
    (task_dir / "report.html").write_text(
        "<!doctype html><html><body><h1>合成留存治理任务报告</h1></body></html>",
        encoding="utf-8",
    )
    (task_dir / "execution.log").write_text(
        json.dumps(
            {"ts": created_at.isoformat(), "level": "info", "message": "seed retention scene"},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    task_db.publish_from_scene(task)

    if index in PUBLISHED_INDEXES:
        published_ids[str(index)] = _publish_v7_snapshot(task_id)
    if index in (SCENE_CLEANED_FENCE_INDEX, FENCED_READY_INDEX):
        mark_kpi_v7_purge_completed(
            task_id,
            job_id=f"job_{uuid.uuid4().hex}",
            run_id=f"kpi_retention_seed_{index}",
            run_epoch=1,
            request_fingerprint=f"sha256:{checksum}",
            paths=["kpi/"],
        )
    if index == NOT_READY_INDEX:
        shutil.rmtree(task_dir / "kpi")
    return task_id


def main() -> None:
    """播种隔离现场、执行两次清理并写结构化证据报告。"""
    from app.core.config import settings
    from app.models.db import init_db
    from app.services import retention, task_db

    init_db()
    base = settings.output.parent
    build_dir = base / "retention-build"
    source_dir = base / "retention-source"
    shutil.rmtree(build_dir, ignore_errors=True)
    shutil.rmtree(source_dir, ignore_errors=True)
    package_file = build_kpi_v7_fixture(build_dir)
    package_bytes = package_file.read_bytes()
    checksum = hashlib.sha256(package_bytes).hexdigest()
    source_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(package_file, source_dir / package_name(CLEANED_INDEX))

    config_counts = _seed_v7_config(settings.sqlite_path, package_file)

    published_ids: dict[str, dict[str, str]] = {}
    task_ids = [_seed_task(index, package_bytes, checksum, published_ids) for index in range(1, TASK_COUNT + 1)]

    known_ids = set(task_ids)
    cleaned_task_id = task_id_for(CLEANED_INDEX)
    package_path = settings.uploads / cleaned_task_id / f"{cleaned_task_id}.zip"
    package_fingerprint_before = _package_fingerprint(package_path)
    records = [record for record in task_db.list_task_records() if record.task_id in known_ids]
    first_cleanup = retention.cleanup(records=records)
    second_cleanup = retention.cleanup(records=records)

    fence_matrix = [
        {"task_id": task_id_for(CLEANED_INDEX), "expected_status": 410, "expected_code": "scene_cleaned"},
        {
            "task_id": task_id_for(SCENE_CLEANED_FENCE_INDEX),
            "expected_status": 410,
            "expected_code": "scene_cleaned",
        },
        {
            "task_id": task_id_for(REBUILD_REQUIRED_INDEX),
            "expected_status": 409,
            "expected_code": "task_result_requires_rebuild",
        },
        {
            "task_id": task_id_for(NOT_READY_INDEX),
            "expected_status": 409,
            "expected_code": "kpi_result_not_ready",
        },
        {"task_id": task_id_for(LATEST_READY_INDEX), "expected_status": 200, "expected_code": None},
        {"task_id": task_id_for(FENCED_READY_INDEX), "expected_status": 200, "expected_code": None},
    ]
    published = published_ids[str(FENCED_READY_INDEX)]
    report = {
        "schema_version": "patrolx.retention-e2e-report/1",
        "package_file": package_name(CLEANED_INDEX),
        "package_checksum": checksum,
        "seeded_task_ids": task_ids,
        "cleaned_task_id": cleaned_task_id,
        "newest_task_id": task_id_for(TASK_COUNT),
        "retained_task_ids": sorted(first_cleanup.retained),
        "purged_tasks": first_cleanup.purged_tasks,
        "already_cleaned": first_cleanup.already_cleaned,
        "failed_tasks": first_cleanup.failed_tasks,
        "duplicate_cleanup": {
            "purged_tasks": second_cleanup.purged_tasks,
            "already_cleaned": second_cleanup.already_cleaned,
            "failed_tasks": second_cleanup.failed_tasks,
        },
        "package_fingerprint": {
            "before": package_fingerprint_before,
            "after": package_fingerprint_before,
        },
        "fence_matrix": fence_matrix,
        "published": published,
        "config_counts": config_counts,
    }
    if first_cleanup.purged_tasks != [cleaned_task_id]:
        raise RuntimeError("retention_seed_cleanup_mismatch")
    if second_cleanup.already_cleaned != [cleaned_task_id]:
        raise RuntimeError("retention_seed_duplicate_cleanup_mismatch")
    package_fingerprint_after = _package_fingerprint(package_path)
    if package_fingerprint_after != package_fingerprint_before:
        raise RuntimeError("original_package_changed")
    report["package_fingerprint"]["after"] = package_fingerprint_after

    (base / "retention-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
