"""KPI v7 summary / metrics / evidence 只读查询装配测试。"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.models.db import KpiV7TaskPublicationState, TaskDataPurgeJob, TaskRecord, session_factory
from app.services import task_db
from app.services.kpi_v7 import query, snapshot
from app.services.kpi_v7.errors import KpiConfigError
from app.services.kpi_v7.result_lock import task_result_lock
from tests.test_kpi_v7_snapshot import (
    EVIDENCE_ID_1,
    GENERATION_1,
    GENERATION_2,
    RESULT_ID_1,
    TASK_ID,
    _draft,
)


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _seed_task(task_id: str) -> None:
    """创建一个最小任务记录，避免把「无任务」误判为清理态。"""
    with session_factory() as session:
        session.add(
            TaskRecord(
                task_id=task_id,
                name=task_id,
                mode="online",
                status="completed",
                trigger="api",
                package_file=f"{task_id}.zip",
                customer={"product": "UMF"},
                package_kind="inspection",
                stats={},
                created_at=datetime.now(UTC),
            )
        )
        session.commit()


def _published_task(tmp_path: Path) -> Path:
    """发布一个固定单行快照并建立任务记录。"""
    _seed_task(TASK_ID)
    task_root = tmp_path / "output" / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    return task_root


def _generation_root(task_root: Path) -> Path:
    return task_root / "kpi" / "generations" / GENERATION_1


def _mark_cleaned(task_id: str, *, paths: list[str] | None = None) -> None:
    task_db.mark_kpi_v7_purge_completed(
        task_id,
        job_id=f"fence-{task_id}",
        run_id=f"run-{task_id}",
        run_epoch=1,
        request_fingerprint="retention-test",
        paths=paths or ["kpi/"],
    )


def _seed_purge_job(task_id: str, *, status: str, paths: list[str], completed: bool) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        session.merge(
            TaskDataPurgeJob(
                job_id=f"job-{status}-{task_id}",
                task_id=task_id,
                scope_key="kpi_v7",
                job_kind="kpi_v7",
                status=status,
                attempt_count=1,
                requested_at=now,
                started_at=now,
                completed_at=now if completed else None,
                request_fingerprint="retention-test",
                paths=paths,
                run_id="run-1",
                run_epoch=1,
            )
        )
        session.commit()


def _code(error: KpiConfigError) -> str:
    return error.code


@contextmanager
def _capture_task_opens(monkeypatch: pytest.MonkeyPatch, task_root: Path) -> Iterator[set[str]]:
    """记录查询期间在任务目录下打开的文件相对路径。"""
    opened: set[str] = set()
    root = task_root.resolve()
    original_open = Path.open

    def recording_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        try:
            opened.add(self.resolve().relative_to(root).as_posix())
        except ValueError:
            pass
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", recording_open)
    try:
        yield opened
    finally:
        monkeypatch.undo()


def _sync_current_descriptor(task_root: Path, key: str, payload: bytes) -> None:
    current_path = task_root / "kpi" / "current.json"
    current = json.loads(current_path.read_text(encoding="utf-8"))
    current["files"][key]["size_bytes"] = len(payload)
    current["files"][key]["sha256"] = _sha256(payload)
    current_path.write_text(json.dumps(current), encoding="utf-8")


def _rewrite_result(task_root: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    result_path = _generation_root(task_root) / "result.json"
    root = json.loads(result_path.read_text(encoding="utf-8"))
    mutate(root)
    payload = json.dumps(root).encode("utf-8")
    result_path.write_bytes(payload)
    _sync_current_descriptor(task_root, "result", payload)


def _rewrite_manifest(task_root: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    manifest_path = _generation_root(task_root) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(manifest)
    payload = json.dumps(manifest).encode("utf-8")
    manifest_path.write_bytes(payload)
    _sync_current_descriptor(task_root, "manifest", payload)


def _evidence_path(task_root: Path) -> Path:
    return _generation_root(task_root) / "evidence" / f"{EVIDENCE_ID_1}.json"


def _sync_evidence_descriptor(task_root: Path) -> None:
    """按当前 evidence 文件内容同步 manifest 与 current 的 size/sha。"""
    evidence = _evidence_path(task_root)
    payload = evidence.read_bytes()
    relative = f"evidence/{evidence.name}"

    def mutate(manifest: dict[str, Any]) -> None:
        for descriptor in manifest["files"]:
            if descriptor["path"] == relative:
                descriptor["size_bytes"] = len(payload)
                descriptor["sha256"] = _sha256(payload)
                return
        raise AssertionError(f"manifest 缺少 evidence 描述: {relative}")

    _rewrite_manifest(task_root, mutate)


def _mutate_evidence(task_root: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    path = _evidence_path(task_root)
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")
    _sync_evidence_descriptor(task_root)


def _expand_all_view_to_nine_shards(task_root: Path) -> None:
    """把 all 视图扩为 9 个连续 index shard，触发 shard/file 读取预算。"""
    generation = _generation_root(task_root)
    result = json.loads((generation / "result.json").read_text(encoding="utf-8"))
    row_shard_path = result["result_shards"][0]["path"]
    descriptors: list[dict[str, Any]] = []
    for ordinal in range(9):
        shard_id = f"a{ordinal:03x}"
        path = f"result-index/shard-{shard_id}.json"
        payload = {
            "schema_version": "patrolx.kpi.result-index/1",
            "task_id": TASK_ID,
            "generation_id": GENERATION_1,
            "shard_kind": "view",
            "shard_id": shard_id,
            "view": "all",
            "ordinal_start": ordinal,
            "ordinal_end": ordinal,
            "entries": [
                {
                    "ordinal": ordinal,
                    "result_id": RESULT_ID_1,
                    "result_row_shard": row_shard_path,
                    "result_row_offset": 0,
                }
            ],
        }
        payload_bytes = json.dumps(payload).encode("utf-8")
        (generation / path).write_bytes(payload_bytes)
        descriptors.append(
            {
                "path": path,
                "shard_kind": "view",
                "entry_count": 1,
                "ordinal_start": ordinal,
                "ordinal_end": ordinal,
                "size_bytes": len(payload_bytes),
                "sha256": _sha256(payload_bytes),
            }
        )

    def mutate(root: dict[str, Any]) -> None:
        root["views"]["all"] = {"total": 9, "index_shards": descriptors}

    _rewrite_result(task_root, mutate)


def test_summary_projects_current_and_summary(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    result = query.get_task_summary(task_root, TASK_ID)

    assert result.task_id == TASK_ID
    assert result.generation_id == GENERATION_1
    assert result.rule_version == "7.0.1"
    assert result.result_contract_version == "v7"
    assert result.published_at
    assert result.result_state == "partial"
    assert result.state_reason == "partial_source_errors"
    assert result.counts.metric_results_total == 1
    assert result.primary_behavior_counts.success_rate == 1
    assert [unit.measurement_unit_id for unit in result.units] == [
        "pod_metric_unit",
        "container_metric_unit",
        "call_session_api_statistics",
    ]


def test_metrics_projects_page_and_respects_filters(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    page = query.list_metric_results(task_root, TASK_ID, page=1, page_size=1)
    assert page.total == 1
    assert page.generation_id == GENERATION_1
    assert page.result_state == "partial"
    assert page.views.all.total == 1
    assert len(page.items) == 1
    row = page.items[0]
    assert row.metric_result_id == RESULT_ID_1
    assert row.today.daily_unit_code == "percent"
    assert row.baseline.status == "not_applicable"

    assert query.list_metric_results(task_root, TASK_ID, view="team_focus", page=1, page_size=50).total == 1


def test_evidence_projects_single_snapshot(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    result = query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert result.evidence_id == EVIDENCE_ID_1
    assert result.result_id == RESULT_ID_1
    assert result.task_id == TASK_ID
    assert result.generation_id == GENERATION_1
    assert result.points[0].object_key == "pod-a"


def test_missing_task_has_highest_priority_over_busy_and_scene(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    release = threading.Event()
    started = threading.Event()

    def hold_exclusive() -> None:
        with task_result_lock(task_root, exclusive=True):
            started.set()
            release.wait(5)

    thread = threading.Thread(target=hold_exclusive)
    thread.start()
    assert started.wait(1)
    try:
        with pytest.raises(KpiConfigError) as error_info:
            query.get_task_summary(task_root, "task-not-found")
    finally:
        release.set()
        thread.join(1)

    assert _code(error_info.value) == "task_not_found"
    assert error_info.value.status_code == 404


def test_exact_completed_fence_with_missing_kpi_returns_scene_cleaned(isolated_db: Path, tmp_path: Path) -> None:
    _seed_task(TASK_ID)
    _mark_cleaned(TASK_ID)
    task_root = tmp_path / "output" / TASK_ID
    task_root.mkdir(parents=True)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert error_info.value.status_code == 410
    assert _code(error_info.value) == "scene_cleaned"


def test_completed_fence_is_not_used_when_kpi_still_exists(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _mark_cleaned(TASK_ID)

    result = query.get_task_summary(task_root, TASK_ID)
    assert result.generation_id == GENERATION_1


def test_missing_kpi_without_fence_requires_rebuild(isolated_db: Path, tmp_path: Path) -> None:
    _seed_task(TASK_ID)
    task_root = tmp_path / "output" / TASK_ID
    task_root.mkdir(parents=True)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert error_info.value.status_code == 409
    assert _code(error_info.value) == "task_result_requires_rebuild"


def test_prepared_publication_without_current_is_not_ready(isolated_db: Path, tmp_path: Path) -> None:
    _seed_task(TASK_ID)
    task_db.create_kpi_v7_publication_state(
        TASK_ID,
        transaction_id="txn-prepared",
        current_generation_id=GENERATION_1,
    )
    task_root = tmp_path / "output" / TASK_ID
    task_root.mkdir(parents=True)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert error_info.value.status_code == 409
    assert _code(error_info.value) == "kpi_result_not_ready"
    assert error_info.value.detail == {"reason": "publish_failed"}


def test_result_busy_has_priority_over_not_ready(isolated_db: Path, tmp_path: Path) -> None:
    _seed_task(TASK_ID)
    task_root = tmp_path / "output" / TASK_ID
    task_root.mkdir(parents=True)
    release = threading.Event()
    started = threading.Event()

    def hold_exclusive() -> None:
        with task_result_lock(task_root, exclusive=True):
            started.set()
            release.wait(5)

    thread = threading.Thread(target=hold_exclusive)
    thread.start()
    assert started.wait(1)
    try:
        with pytest.raises(KpiConfigError) as error_info:
            query.get_task_summary(task_root, TASK_ID)
    finally:
        release.set()
        thread.join(1)

    assert _code(error_info.value) == "kpi_result_busy"
    assert error_info.value.status_code == 409


def test_requested_old_generation_is_stale(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID, generation_id=GENERATION_2)

    assert _code(error_info.value) == "kpi_result_generation_stale"
    assert error_info.value.status_code == 409


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("generation_dir", "../generations/escaped"),
        ("generation_dir", "/tmp/escaped"),
        ("generation_dir", "generations\\shard"),
    ],
)
def test_rejects_unsafe_generation_paths(isolated_db: Path, tmp_path: Path, field: str, value: str) -> None:
    task_root = _published_task(tmp_path)
    current_path = task_root / "kpi" / "current.json"
    payload: dict[str, Any] = json.loads(current_path.read_text(encoding="utf-8"))
    payload[field] = value
    current_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert _code(error_info.value) == "kpi_result_manifest_mismatch"


def test_summary_reads_only_current_and_summary(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_root = _published_task(tmp_path)

    with _capture_task_opens(monkeypatch, task_root) as opened:
        query.get_task_summary(task_root, TASK_ID)

    assert opened == {
        "kpi/current.json",
        f"kpi/generations/{GENERATION_1}/summary.json",
    }


def test_metrics_does_not_read_manifest_config_or_evidence(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_root = _published_task(tmp_path)

    with _capture_task_opens(monkeypatch, task_root) as opened:
        query.list_metric_results(task_root, TASK_ID)

    assert opened
    assert all("manifest.json" not in path for path in opened)
    assert all("config-snapshot.json" not in path for path in opened)
    assert all("/evidence/" not in f"/{path}" for path in opened)


def test_metrics_rejects_nine_index_shards_by_budget(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _expand_all_view_to_nine_shards(task_root)

    with pytest.raises(KpiConfigError) as error_info:
        query.list_metric_results(task_root, TASK_ID, view="all", page=1, page_size=200)

    assert error_info.value.status_code == 409
    assert _code(error_info.value) == "kpi_result_budget_exceeded"


def test_evidence_reads_exactly_six_files(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_root = _published_task(tmp_path)
    result = json.loads((_generation_root(task_root) / "result.json").read_text(encoding="utf-8"))
    partition = int(RESULT_ID_1[3:11], 16) % 8
    lookup = next(item for item in result["lookup"]["partitions"] if item["partition"] == partition)
    expected = {
        "kpi/current.json",
        f"kpi/generations/{GENERATION_1}/result.json",
        f"kpi/generations/{GENERATION_1}/manifest.json",
        f"kpi/generations/{GENERATION_1}/{lookup['index_shard']['path']}",
        f"kpi/generations/{GENERATION_1}/{result['result_shards'][0]['path']}",
        f"kpi/generations/{GENERATION_1}/evidence/{EVIDENCE_ID_1}.json",
    }

    with _capture_task_opens(monkeypatch, task_root) as opened:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert opened == expected


def test_publication_state_generation_mismatch_is_uncertain(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    with session_factory() as session:
        state = session.get(KpiV7TaskPublicationState, TASK_ID)
        assert state is not None
        state.current_generation_id = GENERATION_2
        session.commit()

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert error_info.value.status_code == 500
    assert _code(error_info.value) == "kpi_publish_state_uncertain"


def test_evidence_missing_file_is_file_missing(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _evidence_path(task_root).unlink()

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert _code(error_info.value) == "kpi_evidence_unavailable"
    assert error_info.value.detail["reason"] == "file_missing"


def test_evidence_content_change_without_descriptor_is_file_corrupt(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _evidence_path(task_root).write_text('{"tampered": true}', encoding="utf-8")

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "file_corrupt"


def test_evidence_directory_is_file_corrupt(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    path = _evidence_path(task_root)
    path.unlink()
    path.mkdir()

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "file_corrupt"


def test_evidence_invalid_json_with_synced_descriptor_is_file_corrupt(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _evidence_path(task_root).write_bytes(b"{not-json")
    _sync_evidence_descriptor(task_root)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "file_corrupt"


def test_evidence_unit_code_mismatch_is_schema_invalid(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _mutate_evidence(task_root, lambda payload: payload["metric"].__setitem__("unit_code", "count"))

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "schema_invalid"


def test_evidence_result_id_mismatch_is_schema_invalid(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _mutate_evidence(task_root, lambda payload: payload.__setitem__("result_id", "kr_00000000cccccccccccccccccccccccc"))

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "schema_invalid"


def test_evidence_missing_manifest_entry_is_file_missing(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    relative = f"evidence/{EVIDENCE_ID_1}.json"

    def mutate(manifest: dict[str, Any]) -> None:
        manifest["files"] = [item for item in manifest["files"] if item["path"] != relative]

    _rewrite_manifest(task_root, mutate)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "file_missing"


def test_evidence_wrong_manifest_kind_is_schema_invalid(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    relative = f"evidence/{EVIDENCE_ID_1}.json"

    def mutate(manifest: dict[str, Any]) -> None:
        for descriptor in manifest["files"]:
            if descriptor["path"] == relative:
                descriptor["kind"] = "config_snapshot"
                return
        raise AssertionError("manifest 缺少 evidence 描述")

    _rewrite_manifest(task_root, mutate)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, RESULT_ID_1)

    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "schema_invalid"


def test_running_purge_job_is_not_a_completed_fence(isolated_db: Path, tmp_path: Path) -> None:
    _seed_task(TASK_ID)
    _seed_purge_job(TASK_ID, status="running", paths=["kpi/"], completed=False)
    task_root = tmp_path / "output" / TASK_ID
    task_root.mkdir(parents=True)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert error_info.value.status_code == 409
    assert _code(error_info.value) == "task_result_requires_rebuild"


def test_completed_fence_requires_exact_kpi_paths(isolated_db: Path, tmp_path: Path) -> None:
    _seed_task(TASK_ID)
    _mark_cleaned(TASK_ID, paths=["kpi/other"])
    task_root = tmp_path / "output" / TASK_ID
    task_root.mkdir(parents=True)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_task_summary(task_root, TASK_ID)

    assert error_info.value.status_code == 409
    assert _code(error_info.value) == "task_result_requires_rebuild"


def test_scene_cleaned_has_priority_over_busy(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    _mark_cleaned(TASK_ID)
    import shutil

    shutil.rmtree(task_root / "kpi")
    release = threading.Event()
    started = threading.Event()

    def hold_exclusive() -> None:
        with task_result_lock(task_root, exclusive=True):
            started.set()
            release.wait(5)

    thread = threading.Thread(target=hold_exclusive)
    thread.start()
    assert started.wait(1)
    try:
        with pytest.raises(KpiConfigError) as error_info:
            query.get_task_summary(task_root, TASK_ID)
    finally:
        release.set()
        thread.join(1)

    assert error_info.value.status_code == 410
    assert _code(error_info.value) == "scene_cleaned"


def test_metrics_rejects_filters_and_invalid_page(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    with pytest.raises(KpiConfigError) as filter_error:
        query.list_metric_results(task_root, TASK_ID, status="attention")
    assert filter_error.value.status_code == 422
    assert _code(filter_error.value) == "kpi_query_filter_not_supported"

    with pytest.raises(KpiConfigError) as page_error:
        query.list_metric_results(task_root, TASK_ID, page=0)
    assert page_error.value.status_code == 422
    assert _code(page_error.value) == "kpi_query_invalid"


def test_metrics_out_of_range_page_returns_empty_items(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    page = query.list_metric_results(task_root, TASK_ID, page=2, page_size=50)

    assert page.total == 1
    assert page.view_total == 1
    assert page.page == 2
    assert page.items == []


def test_evidence_rejects_invalid_result_id(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    with pytest.raises(KpiConfigError) as error_info:
        query.get_metric_evidence(task_root, TASK_ID, "not-a-result-id")

    assert error_info.value.status_code == 404
    assert _code(error_info.value) == "kpi_metric_result_not_found"


def test_metrics_rejects_discontinuous_view_descriptors(isolated_db: Path, tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    def mutate(root: dict[str, Any]) -> None:
        root["views"]["all"]["index_shards"][0]["ordinal_start"] = 1
        root["views"]["all"]["index_shards"][0]["ordinal_end"] = 1

    _rewrite_result(task_root, mutate)

    with pytest.raises(KpiConfigError) as error_info:
        query.list_metric_results(task_root, TASK_ID)

    assert error_info.value.status_code == 500
    assert _code(error_info.value) == "kpi_result_manifest_mismatch"
