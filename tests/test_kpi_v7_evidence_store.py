"""KPI v7 单证据文件读取边界测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.models.kpi_v7 import KpiMetricEvidenceV7
from app.services.kpi_v7 import evidence, snapshot
from tests.test_kpi_v7_snapshot import (
    EVIDENCE_ID_1,
    EVIDENCE_ID_2,
    GENERATION_1,
    RESULT_ID_1,
    RESULT_ID_2,
    TASK_ID,
    _draft,
)


def _published_task(tmp_path: Path) -> Path:
    task_root = tmp_path / "output" / TASK_ID
    snapshot.publish_snapshot(task_root, _draft(GENERATION_1, row_count=2))
    return task_root


def test_read_active_evidence_returns_single_model(tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    payload = evidence.read_active_evidence(task_root, RESULT_ID_1)

    assert isinstance(payload, KpiMetricEvidenceV7)
    assert payload.task_id == TASK_ID
    assert payload.generation_id == GENERATION_1
    assert payload.evidence_id == EVIDENCE_ID_1
    assert payload.result_id == RESULT_ID_1
    assert payload.metric.unit_code == "percent"
    assert payload.summary.point_count == 1


def test_unknown_metric_result_stops_before_evidence(tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    with pytest.raises(evidence.KpiMetricResultNotFoundError) as error_info:
        evidence.read_active_evidence(task_root, "kr_00000000cccccccccccccccccccccccc")

    assert error_info.value.code == "kpi_metric_result_not_found"
    assert error_info.value.status_code == 404


def test_corrupt_evidence_does_not_break_result_snapshot(tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)
    generation = task_root / "kpi" / "generations" / GENERATION_1
    evidence_path = generation / "evidence" / f"{EVIDENCE_ID_2}.json"
    first = evidence.read_active_evidence(task_root, RESULT_ID_1)
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    payload["points"][0]["value"] = 1.0
    evidence_path.write_bytes(snapshot.canonical_json_bytes(payload))

    with pytest.raises(evidence.KpiEvidenceUnavailableError) as error_info:
        evidence.read_active_evidence(task_root, RESULT_ID_2)

    assert first.result_id == RESULT_ID_1
    assert error_info.value.code == "kpi_evidence_unavailable"
    assert error_info.value.status_code == 424
    assert error_info.value.detail["reason"] == "file_corrupt"
    assert error_info.value.detail["evidence_id"] == EVIDENCE_ID_2


def test_unavailable_evidence_keeps_result_ready(tmp_path: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    draft = _draft(GENERATION_1, row_count=2)
    draft.rows[1]["evidence"] = {
        "available": False,
        "evidence_id": EVIDENCE_ID_2,
        "unavailable_reason": "file_missing",
    }
    draft.evidences.pop(EVIDENCE_ID_2)
    draft.summary["counts"]["evidence_available_total"] = sum(row["evidence"]["available"] for row in draft.rows)
    snapshot.publish_snapshot(task_root, draft)

    current = snapshot.read_active_current(task_root)
    with pytest.raises(evidence.KpiEvidenceUnavailableError) as error_info:
        evidence.read_active_evidence(task_root, RESULT_ID_2)

    assert current["generation_id"] == GENERATION_1
    assert error_info.value.detail["reason"] == "file_missing"
    assert error_info.value.detail["result_id"] == RESULT_ID_2
    assert error_info.value.detail["object_key"] == "pod-a"


def test_stale_generation_is_rejected_without_reading_evidence(tmp_path: Path) -> None:
    task_root = _published_task(tmp_path)

    with pytest.raises(evidence.KpiGenerationStaleError) as error_info:
        evidence.read_active_evidence(
            task_root,
            RESULT_ID_1,
            expected_generation_id="g_20260918T100001Z_000000000002",
        )

    assert error_info.value.code == "kpi_result_generation_stale"
    assert error_info.value.status_code == 409
