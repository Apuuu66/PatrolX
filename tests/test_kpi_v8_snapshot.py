"""KPI v8 任务快照发布测试。"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.kpi_v8.discovery import DiscoveryMetricResourceInput, DiscoveryUnitInput, discover_task
from app.services.kpi_v8.evaluator import EvaluationConfig, VolumeMergeStrategy
from app.services.kpi_v8.snapshot import publish_snapshot

_FIXED_NOW = datetime(2026, 12, 3, 9, 15, tzinfo=UTC)


def _unit() -> DiscoveryUnitInput:
    return DiscoveryUnitInput(
        unit_id="MU_POD_METRIC_UNIT",
        code="pod_metric_unit",
        name_zh="Pod 指标测量单元",
        name_en="Pod Metric Unit",
        fragments=("pod_metric_unit",),
    )


def _discover(tmp_path: Path):
    target = tmp_path / "pod_metric_unit_15_0_202612030000.csv"
    target.write_text(
        "Pod Metric Unit,Namespace,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        "Pod Metric Unit,ns-a,pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,88.40\n",
        encoding="utf-8",
    )
    return discover_task(
        root=tmp_path,
        task_id="task-snapshot",
        units=[_unit()],
        metric_resources=[
            DiscoveryMetricResourceInput(
                resource_id="ME_1001",
                name_zh="CPU使用率",
                name_en="CPU Usage",
                semantic_key="cpu_usage",
                uom_code="%",
            )
        ],
        config_version="preset-v1",
    )


def test_publishes_freeze_snapshot_with_columns_objects_and_stats(tmp_path: Path) -> None:
    discovery = _discover(tmp_path)

    result = publish_snapshot(
        tmp_path,
        discovery,
        ignored_columns={"MU_POD_METRIC_UNIT": {"cpu_usage"}},
        now=_FIXED_NOW,
    )

    snapshot_path = tmp_path / "kpi_v8" / "snapshot.json"
    assert result.path == snapshot_path
    assert result.already_published is False
    payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "patrolx.kpi_v8.snapshot/1"
    assert payload["task_id"] == "task-snapshot"
    assert payload["config_version"] == "preset-v1"
    assert payload["published_at"] == "2026-12-03T09:15:00+00:00"
    assert payload["files"][0]["path"] == "pod_metric_unit_15_0_202612030000.csv"
    assert payload["files"][0]["status"] == "matched"
    unit = payload["units"][0]
    assert unit["unit_id"] == "MU_POD_METRIC_UNIT"
    column = next(item for item in unit["columns"] if item["source_column_key"] == "cpu_usage")
    assert column["raw_header"] == "CPU Usage(%)"
    assert column["ignored"] is True
    assert unit["objects"][0]["object_key"] == "namespace=ns_a|pod_name=pod_a"
    assert payload["pending"] == []
    assert payload["stats"]["ignored_columns_total"] == 1
    assert payload["evaluation_config"] == {"volume_merge_strategy": "volume_0"}
    assert len(payload["snapshot_sha256"]) == 64
    assert payload["snapshot_sha256"] == result.sha256


def test_freezes_configured_volume_merge_strategy(tmp_path: Path) -> None:
    discovery = _discover(tmp_path)

    publish_snapshot(
        tmp_path,
        discovery,
        evaluation_config=EvaluationConfig(volume_merge_strategy=VolumeMergeStrategy.ALL_VOLUMES),
        now=_FIXED_NOW,
    )

    payload = json.loads((tmp_path / "kpi_v8" / "snapshot.json").read_text(encoding="utf-8"))
    assert payload["evaluation_config"] == {"volume_merge_strategy": "all_volumes"}


def test_failed_replace_does_not_leave_partial_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    discovery = _discover(tmp_path)
    publish_snapshot(tmp_path, discovery, now=_FIXED_NOW)
    snapshot_path = tmp_path / "kpi_v8" / "snapshot.json"
    before = snapshot_path.read_bytes()

    def fail_replace(source: os.PathLike[str] | str, destination: os.PathLike[str] | str) -> None:
        raise OSError("replace interrupted")

    monkeypatch.setattr("app.services.kpi_v8.snapshot.os.replace", fail_replace)

    with pytest.raises(OSError, match="replace interrupted"):
        publish_snapshot(
            tmp_path,
            discovery,
            ignored_columns={"MU_POD_METRIC_UNIT": {"cpu_usage"}},
            now=datetime(2026, 12, 3, 9, 16, tzinfo=UTC),
        )

    assert snapshot_path.read_bytes() == before
    assert list((tmp_path / "kpi_v8").glob(".snapshot.json.*.tmp")) == []


def test_republish_is_idempotent_for_same_snapshot(tmp_path: Path) -> None:
    discovery = _discover(tmp_path)
    first = publish_snapshot(tmp_path, discovery, now=_FIXED_NOW)
    snapshot_path = tmp_path / "kpi_v8" / "snapshot.json"
    before = snapshot_path.read_bytes()
    stat_before = snapshot_path.stat()

    second = publish_snapshot(
        tmp_path,
        discovery,
        now=datetime(2026, 12, 3, 9, 16, tzinfo=UTC),
    )

    assert second.already_published is True
    assert second.sha256 == first.sha256
    assert snapshot_path.read_bytes() == before
    assert snapshot_path.stat().st_mtime_ns == stat_before.st_mtime_ns
