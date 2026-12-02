"""KPI v7 结果锁、generation 发布与恢复闸门测试。"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from app.services import task_db
from app.services.kpi_v7 import snapshot
from app.services.kpi_v7.result_lock import (
    KpiResultBusyError,
    lock_file_path,
    task_result_lock,
)

TASK_ID = "task_20260918_001"
GENERATION_1 = "g_20260918T100000Z_000000000001"
GENERATION_2 = "g_20260918T100001Z_000000000002"
GENERATED_AT = "2026-09-18T10:00:00.000Z"
RESULT_ID_1 = "kr_00000000aaaaaaaaaaaaaaaaaaaaaaaa"
RESULT_ID_2 = "kr_00000000bbbbbbbbbbbbbbbbbbbbbbbb"
EVIDENCE_ID_1 = "ev_00000000aaaaaaaaaaaaaaaaaaaaaaaa"
EVIDENCE_ID_2 = "ev_00000000bbbbbbbbbbbbbbbbbbbbbbbb"
SOURCE_FILE_ID = "sf_00000000aaaaaaaaaaaaaaaaaaaaaaaa"
SOURCE_PATH = "extracted/KPI/pod_metric_unit_15_0_202609180000.csv"
SOURCE_SHA256 = "a" * 64
TASK_CONTEXT = {"province": "DEMO", "operator": "DEMO", "product": "UMF", "version": "R24.1"}


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _config(generation_id: str) -> dict[str, Any]:
    pod_metric = {
        "metric_definition_id": "metric-success",
        "metric_id": "SUCCESS_RATE",
        "name_zh": "成功率",
        "name_en": "Success Rate",
        "unit_code": "percent",
        "display_unit": "%",
        "primary_behavior": "success_rate",
        "source_column": "SUCCESS_RATE",
        "revision": 1,
        "additional_tags": [{"tag_id": "tag_team", "code": "team_focus", "name": "团队", "color": "#00FF00"}],
    }
    return {
        "schema_version": "patrolx.kpi.config-snapshot/1",
        "task_id": TASK_ID,
        "generation_id": generation_id,
        "frozen_at": GENERATED_AT,
        "rule_version": "7.0.1",
        "timezone": "Asia/Shanghai",
        "version_key": "R24.1",
        "task_context": TASK_CONTEXT,
        "selection_policy": {
            "window_days": 3,
            "window_anchor": "latest_valid_star_at",
            "period_priority_minutes": [15, 30, 60, 5],
            "excluded_period_minutes": [1440],
            "volume": 0,
        },
        "measurement_units": [
            {
                "measurement_unit_id": "pod_metric_unit",
                "measurement_unit_type": "pod_metric_unit",
                "name_zh": "Pod",
                "name_en": "Pod",
                "inspection_enabled": True,
                "revision": 1,
                "objects": [{"object_key": "pod-a", "display_name": "Pod A", "revision": 1}],
                "metrics": [pod_metric],
                "bindings": [
                    {
                        "binding_id": "binding-success",
                        "object_key": "pod-a",
                        "metric_definition_id": "metric-success",
                        "source_column": "SUCCESS_RATE",
                        "source_path_patterns": ["**/pod_metric_unit_*.csv"],
                        "revision": 1,
                    }
                ],
                "baselines": [],
            },
            {
                "measurement_unit_id": "container_metric_unit",
                "measurement_unit_type": "container_metric_unit",
                "name_zh": "Container",
                "name_en": "Container",
                "inspection_enabled": False,
                "revision": 1,
                "objects": [],
                "metrics": [],
                "bindings": [],
                "baselines": [],
            },
            {
                "measurement_unit_id": "call_session_api_statistics",
                "measurement_unit_type": "call_session_api_statistics",
                "name_zh": "Call",
                "name_en": "Call",
                "inspection_enabled": False,
                "revision": 1,
                "objects": [],
                "metrics": [],
                "bindings": [],
                "baselines": [],
            },
        ],
    }


def _window() -> dict[str, Any]:
    return {
        "anchor_date": "2026-09-18",
        "start_at": "2026-09-15T16:00:00.000Z",
        "end_at": "2026-09-18T16:00:00.000Z",
        "timezone": "Asia/Shanghai",
    }


def _evidence_window() -> dict[str, Any]:
    return {
        "start_at": "2026-09-15T16:00:00.000Z",
        "end_at": "2026-09-18T16:00:00.000Z",
        "timezone": "Asia/Shanghai",
    }


def _selection() -> dict[str, Any]:
    return {
        "volume": 0,
        "period_minutes": 15,
        "source_files": [
            {"source_file_id": SOURCE_FILE_ID, "relative_path": SOURCE_PATH, "size_bytes": 123, "sha256": SOURCE_SHA256}
        ],
    }


def _unit_summaries(row_count: int = 1) -> list[dict[str, Any]]:
    return [
        {
            "measurement_unit_id": "pod_metric_unit",
            "measurement_unit_name": "Pod",
            "measurement_unit_name_en": "Pod",
            "measurement_unit_type": "pod_metric_unit",
            "status": "ready",
            "status_reason": None,
            "window": _window(),
            "selection": _selection(),
            "metric_results_total": row_count,
            "needs_attention_total": row_count,
        },
        {
            "measurement_unit_id": "container_metric_unit",
            "measurement_unit_name": "Container",
            "measurement_unit_name_en": "Container",
            "measurement_unit_type": "container_metric_unit",
            "status": "empty",
            "status_reason": "no_matching_files",
            "window": _window(),
            "selection": {"volume": 0, "period_minutes": None, "source_files": []},
            "metric_results_total": 0,
            "needs_attention_total": 0,
        },
        {
            "measurement_unit_id": "call_session_api_statistics",
            "measurement_unit_name": "Call",
            "measurement_unit_name_en": "Call",
            "measurement_unit_type": "call_session_api_statistics",
            "status": "empty",
            "status_reason": "no_matching_files",
            "window": _window(),
            "selection": {"volume": 0, "period_minutes": None, "source_files": []},
            "metric_results_total": 0,
            "needs_attention_total": 0,
        },
    ]


def _row(result_id: str, evidence_id: str) -> dict[str, Any]:
    metric = {
        "metric_definition_id": "metric-success",
        "metric_id": "SUCCESS_RATE",
        "name_zh": "成功率",
        "name_en": "Success Rate",
        "unit_code": "percent",
        "display_unit": "%",
        "source_column": "SUCCESS_RATE",
    }
    tags = [{"tag_id": "tag_team", "code": "team_focus", "name": "团队", "color": "#00FF00"}]
    return {
        "result_id": result_id,
        "measurement_unit_id": "pod_metric_unit",
        "object": {"object_key": "pod-a", "display_name": "Pod A"},
        "metric": metric,
        "primary_behavior": "success_rate",
        "primary_behavior_label": "成功率",
        "additional_tags": tags,
        "is_team_focus": True,
        "status": "attention",
        "status_reason": "success_rate_below_100",
        "status_detail": None,
        "today": {"date": "2026-09-18", "value": 99.0, "aggregation": "min", "unit": "percent", "point_count": 1},
        "trend": [{"date": "2026-09-17", "value": 100.0, "aggregation": "min", "point_count": 1}],
        "baseline": {"status": "not_applicable", "value_percent": None, "frozen_at": None},
        "data_quality": {
            "input_point_count": 1,
            "effective_point_count": 1,
            "invalid_time_count": 0,
            "not_reliable_count": 0,
            "nonempty_cause_count": 0,
            "invalid_value_count": 0,
        },
        "evidence": {"available": True, "evidence_id": evidence_id, "unavailable_reason": None},
    }


def _evidence(result_id: str, evidence_id: str) -> dict[str, Any]:
    return {
        "schema_version": "patrolx.kpi.evidence/1",
        "task_id": TASK_ID,
        "generation_id": snapshot_result_generation(evidence_id),
        "evidence_id": evidence_id,
        "result_id": result_id,
        "measurement_unit": {
            "measurement_unit_id": "pod_metric_unit",
            "name_zh": "Pod",
            "measurement_unit_type": "pod_metric_unit",
        },
        "object": {"object_key": "pod-a", "display_name": "Pod A"},
        "metric": {
            "metric_definition_id": "metric-success",
            "metric_id": "SUCCESS_RATE",
            "name_zh": "成功率",
            "name_en": "Success Rate",
            "unit_code": "percent",
            "display_unit": "%",
            "primary_behavior": "success_rate",
            "source_column": "SUCCESS_RATE",
            "additional_tags": [{"tag_id": "tag_team", "code": "team_focus", "name": "团队", "color": "#00FF00"}],
        },
        "window": _evidence_window(),
        "selection": _selection(),
        "baseline": {"status": "not_applicable", "value_percent": None, "frozen_at": None},
        "summary": {
            "input_point_count": 1,
            "point_count": 1,
            "effective_point_count": 1,
            "invalid_time_count": 0,
            "not_reliable_count": 0,
            "nonempty_cause_count": 0,
            "invalid_value_count": 0,
        },
        "points": [
            {
                "object_key": "pod-a",
                "measured_at": GENERATED_AT,
                "star_at": GENERATED_AT,
                "end_at": GENERATED_AT,
                "value": 99.0,
                "reliability": "Reliable",
                "cause": "",
                "included_in_calculation": True,
                "exclusion_reason": None,
                "source_file_id": SOURCE_FILE_ID,
                "source_line": 1,
            }
        ],
        "daily_summary": [{"date": "2026-09-18", "value": 99.0, "aggregation": "min", "point_count": 1}],
        "empty_state": None,
        "sources": [
            {
                "source_file_id": SOURCE_FILE_ID,
                "relative_path": SOURCE_PATH,
                "period_minutes": 15,
                "volume": 0,
                "row_count": 1,
            }
        ],
        "data_errors": [],
    }


def snapshot_result_generation(evidence_id: str) -> str:
    """测试 helper：evidence 与主 generation 绑定。"""
    return GENERATION_1 if evidence_id == EVIDENCE_ID_1 else GENERATION_2


def _summary(generation_id: str, config: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    config_sha = _sha256(snapshot.canonical_json_bytes(config))
    return {
        "schema_version": "patrolx.kpi.summary/1",
        "task_id": TASK_ID,
        "generation_id": generation_id,
        "rule_version": "7.0.1",
        "config_snapshot_sha256": config_sha,
        "generated_at": GENERATED_AT,
        "result_state": "partial",
        "state_reason": "partial_source_errors",
        "task_context": TASK_CONTEXT,
        "counts": {
            "measurement_units_total": 3,
            "measurement_units_ready": 1,
            "measurement_units_empty": 2,
            "measurement_units_skipped": 0,
            "measurement_units_unjudgeable": 0,
            "measurement_units_configuration_conflict": 0,
            "measurement_units_data_error": 0,
            "metric_results_total": len(rows),
            "needs_attention_total": len(rows),
            "team_focus_total": len(rows),
            "all_metrics_total": len(rows),
            "data_error_total": 0,
            "unjudgeable_total": 0,
            "no_baseline_total": 0,
            "evidence_available_total": len(rows),
        },
        "primary_behavior_counts": {
            "display_only": 0,
            "success_rate": len(rows),
            "failure_count": 0,
            "cpu_guard": 0,
            "memory_guard": 0,
        },
        "units": _unit_summaries(len(rows)),
    }


def _draft(generation_id: str, *, row_count: int = 1) -> snapshot.SnapshotDraft:
    config = _config(generation_id)
    rows = [
        _row(RESULT_ID_1, EVIDENCE_ID_1),
        _row(RESULT_ID_2, EVIDENCE_ID_2),
    ][:row_count]
    evidences = {
        EVIDENCE_ID_1: _evidence(RESULT_ID_1, EVIDENCE_ID_1),
        EVIDENCE_ID_2: _evidence(RESULT_ID_2, EVIDENCE_ID_2),
    }
    for _evidence_id, evidence in list(evidences.items())[:row_count]:
        evidence["generation_id"] = generation_id
    evidences = {row["evidence"]["evidence_id"]: evidences[row["evidence"]["evidence_id"]] for row in rows}
    selected_files = [
        {
            "relative_path": SOURCE_PATH,
            "measurement_unit_ids": ["pod_metric_unit"],
            "period_minutes": 15,
            "volume": 0,
            "size_bytes": 123,
            "sha256": SOURCE_SHA256,
        }
    ]
    return snapshot.SnapshotDraft(
        task_id=TASK_ID,
        generation_id=generation_id,
        generated_at=GENERATED_AT,
        task_context=TASK_CONTEXT,
        config_snapshot=config,
        summary=_summary(generation_id, config, rows),
        rows=rows,
        evidences=evidences,
        selected_files=selected_files,
        excluded_counts={key: 0 for key in snapshot.EXCLUDED_COUNT_KEYS},
    )


def test_task_result_lock_times_out_and_keeps_lock_file(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with task_result_lock(tmp_path, exclusive=True):
            started.set()
            release.wait(1)

    thread = threading.Thread(target=holder)
    thread.start()
    assert started.wait(1)
    with pytest.raises(KpiResultBusyError):
        with task_result_lock(tmp_path, exclusive=True, timeout=0.05):
            pass
    release.set()
    thread.join(1)
    assert lock_file_path(tmp_path).is_file()


def test_publish_snapshot_writes_generation_current_and_db_state(tmp_path: Path, isolated_db: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    result = snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    kpi = task_root / "kpi"
    generation = kpi / "generations" / GENERATION_1
    assert generation.is_dir()
    assert (kpi / "current.json").is_file()
    assert (kpi / "publish-intent.json").is_file()
    assert (kpi / "publish-commit.json").is_file()
    assert result.previous_generation_id is None
    assert result.publish_epoch == 1

    current = json.loads((kpi / "current.json").read_text())
    assert current["generation_id"] == GENERATION_1
    active = snapshot.read_active_current(task_root)
    assert active["generation_id"] == GENERATION_1
    snapshot.validate_generation(generation, task_id=TASK_ID)

    state = task_db.get_kpi_v7_publication_state(TASK_ID)
    assert state is not None
    assert state["publish_epoch"] == 1
    assert state["transaction_id"] == result.transaction_id
    assert state["current_generation_id"] == GENERATION_1
    assert state["publish_state"] == "completed"
    assert state["snapshot_schema_version"] == snapshot.SNAPSHOT_SCHEMA_VERSION


def test_publish_failure_keeps_previous_generation(tmp_path: Path, isolated_db: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    before = (task_root / "kpi" / "current.json").read_bytes()

    bad = _draft(GENERATION_2)
    bad.rows[0]["status_reason"] = "invalid_reason"
    with pytest.raises(snapshot.KpiSnapshotError):
        snapshot.publish_snapshot(task_root, bad)

    assert (task_root / "kpi" / "current.json").read_bytes() == before
    assert not (task_root / "kpi" / "generations" / GENERATION_2).exists()
    assert not (task_root / "kpi" / ".staging").exists()


def test_recover_not_ready_after_intent_half_write(tmp_path: Path, isolated_db: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    kpi = task_root / "kpi"
    (kpi / ".staging" / GENERATION_1).mkdir(parents=True)
    (kpi / "publish-intent.json").write_text('{"schema_version":"patrolx.kpi.publish-intent/1"', encoding="utf-8")
    recovered = snapshot.recover_publication(task_root, task_id=TASK_ID)
    assert recovered.outcome == "not_ready"
    assert recovered.active_generation_id is None
    assert not (kpi / "publish-intent.json").exists()
    assert not (kpi / ".staging").exists()
    assert not (kpi / "generations" / GENERATION_1).exists()


def test_recover_candidate_after_commit_write_failure(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_root = tmp_path / "output" / TASK_ID

    def fail_commit(*args: object, **kwargs: object) -> None:
        raise OSError("fsync interrupted")

    with pytest.MonkeyPatch.context() as patch_context:
        patch_context.setattr(snapshot, "_write_commit_marker", fail_commit)
        with pytest.raises(snapshot.KpiPublishUncertain):
            snapshot.publish_snapshot(task_root, _draft(GENERATION_1))

    recovered = snapshot.recover_publication(task_root, task_id=TASK_ID)
    assert recovered.outcome == "committed"
    assert recovered.active_generation_id == GENERATION_1
    assert (task_root / "kpi" / "publish-commit.json").is_file()
    state = task_db.get_kpi_v7_publication_state(TASK_ID)
    assert state is not None
    assert state["publish_state"] == "completed"


def test_recover_old_current_after_current_tmp_failure(
    tmp_path: Path,
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_root = tmp_path / "output" / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    old_current = (task_root / "kpi" / "current.json").read_bytes()

    def fail_tmp(*args: object, **kwargs: object) -> None:
        raise OSError("fsync interrupted")

    with pytest.MonkeyPatch.context() as patch_context:
        patch_context.setattr(snapshot, "_write_current_tmp", fail_tmp)
        with pytest.raises(snapshot.KpiPublishUncertain):
            snapshot.publish_snapshot(task_root, _draft(GENERATION_2))

    recovered = snapshot.recover_publication(task_root, task_id=TASK_ID)
    assert recovered.outcome == "ready"
    assert recovered.active_generation_id == GENERATION_1
    assert (task_root / "kpi" / "current.json").read_bytes() == old_current
    assert not (task_root / "kpi" / "generations" / GENERATION_2).exists()


def test_validate_generation_rejects_mixed_generation(tmp_path: Path, isolated_db: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    generation = task_root / "kpi" / "generations" / GENERATION_1
    shard = next((generation / "result-shards").glob("shard-*.json"))
    payload = json.loads(shard.read_text(encoding="utf-8"))
    payload["generation_id"] = payload["generation_id"][:-1] + "2"
    shard.write_bytes(snapshot.canonical_json_bytes(payload))
    with pytest.raises(snapshot.KpiSnapshotError) as error_info:
        snapshot.validate_generation(generation, task_id=TASK_ID)
    assert error_info.value.code == "kpi_result_manifest_mismatch"


def test_publish_budget_fail_closed(tmp_path: Path, isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task_root = tmp_path / "output" / TASK_ID
    monkeypatch.setattr(snapshot, "MAX_SHARD_FILES", 2)
    with pytest.raises(snapshot.KpiSnapshotError, match="预算"):
        snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    assert not (task_root / "kpi" / ".staging").exists()
    assert not (task_root / "kpi" / "current.json").exists()


def test_begin_kpi_v7_publication_requires_full_key(isolated_db: Path) -> None:
    assert task_db.begin_kpi_v7_publication(
        TASK_ID,
        expected_publish_epoch=0,
        expected_transaction_id="",
        expected_current_generation_id="",
        publish_epoch=1,
        transaction_id="txn-1",
        current_generation_id=GENERATION_1,
    )
    assert not task_db.begin_kpi_v7_publication(
        TASK_ID,
        expected_publish_epoch=0,
        expected_transaction_id="",
        expected_current_generation_id="",
        publish_epoch=1,
        transaction_id="txn-old",
        current_generation_id=GENERATION_1,
    )
    assert not task_db.cas_kpi_v7_publication(
        TASK_ID,
        publish_epoch=1,
        transaction_id="txn-old",
        current_generation_id=GENERATION_1,
        last_publish_commit_marker="sha256:" + "0" * 64,
    )


def test_second_publish_tracks_previous_and_gc(tmp_path: Path, isolated_db: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    first = snapshot.publish_snapshot(task_root, _draft(GENERATION_1))
    second = snapshot.publish_snapshot(task_root, _draft(GENERATION_2))
    assert first.publish_epoch == 1
    assert second.publish_epoch == 2
    assert second.previous_generation_id == GENERATION_1
    current = snapshot.read_active_current(task_root)
    assert current["previous_generation_id"] == GENERATION_1
    assert current["previous_manifest"] is not None
    assert (task_root / "kpi" / "generations" / GENERATION_1).exists()
    assert (task_root / "kpi" / "generations" / GENERATION_2).exists()


@pytest.mark.parametrize(
    ("status", "reason", "detail"),
    [
        ("normal", "display_only", "仅展示指标不参与需处理判定。"),
        ("observe", "memory_trend_display_only", "内存仅展示最近 3 天趋势，不进入需处理。"),
    ],
)
def test_publish_accepts_display_status_reasons(
    tmp_path: Path,
    isolated_db: Path,
    status: str,
    reason: str,
    detail: str,
) -> None:
    """T009 evaluator 产出的仅展示类 status_reason 必须能通过发布校验。"""
    task_root = tmp_path / "output" / TASK_ID
    draft = _draft(GENERATION_1)
    draft.rows[0]["status"] = status
    draft.rows[0]["status_reason"] = reason
    draft.rows[0]["status_detail"] = detail
    draft.summary["counts"]["needs_attention_total"] = 0
    draft.summary["units"][0]["needs_attention_total"] = 0

    result = snapshot.publish_snapshot(task_root, draft)

    assert result.publish_epoch == 1
    snapshot.validate_generation(task_root / "kpi" / "generations" / GENERATION_1, task_id=TASK_ID)
