"""T042：任务 A/B 基线冻结隔离与已冻结快照不受后续配置变化影响。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models.db import (
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    session_factory,
)
from app.models.kpi_v7 import KpiBaselinePatchV7
from app.services.kpi_v7 import config, config_snapshot

NOW = datetime(2026, 9, 18, 9, 59, 58, tzinfo=UTC)
TASK_CONTEXT = {"province": "DEMO_PROVINCE", "operator": "DEMO_OPERATOR", "product": "UMF", "version": "R24.1"}


def _seed(value: float = 80.0) -> None:
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                display_name="Pod A",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-cpu",
                metric_id="CPU",
                name_zh="CPU 使用率",
                name_en="CPU Usage",
                unit_code="percent",
                display_unit="%",
                primary_behavior="cpu_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-cpu",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                source_column="CPU Max Usage(%)",
                source_column_key="cpu_max_usage_percent",
                source_path_patterns=[r"kpi/pod_metric_unit_15_0_\d{12}\.csv"],
                state="confirmed",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7Baseline(
                baseline_id="baseline-cpu",
                version_key="R24.1",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                baseline_value=value,
                state="no_baseline" if value is None else "active",
                source="preset",
                revision=5,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()


def _build(task_id: str, generation_id: str) -> dict:
    with session_factory() as session:
        return config_snapshot.build_config_snapshot(
            session,
            task_id=task_id,
            generation_id=generation_id,
            task_context=TASK_CONTEXT,
            version_key="R24.1",
            frozen_at=NOW,
        )


def _write(task_root: Path, snapshot: dict) -> tuple[bytes, str, int]:
    path = task_root / "kpi" / "config-snapshot.json"
    size, sha = config_snapshot.write_config_snapshot(path, snapshot)
    return path.read_bytes(), sha, size


def _baseline(snapshot: dict) -> dict:
    units = snapshot["measurement_units"]
    pod = next(unit for unit in units if unit["measurement_unit_id"] == "pod_metric_unit")
    assert len(pod["baselines"]) == 1
    return pod["baselines"][0]


def _set_baseline(*, expected_revision: int, value: float | None) -> None:
    with session_factory() as session:
        config.update_baseline(
            session,
            "baseline-cpu",
            KpiBaselinePatchV7(
                expected_revision=expected_revision,
                baseline_value=value,
                change_reason="T042 冻结隔离",
            ),
            actor="admin",
            request_id="req-t042",
            request_fingerprint="a" * 64,
        )
        session.commit()


def test_task_a_and_b_freeze_independent_baseline_values(isolated_db: Path, tmp_path: Path) -> None:
    _seed(80.0)
    root_a = tmp_path / "output" / "task-a"
    root_b = tmp_path / "output" / "task-b"

    snapshot_a = _build("task-a", "g_20260918T100000Z_00000000000a")
    raw_a, sha_a, size_a = _write(root_a, snapshot_a)
    assert _baseline(snapshot_a)["value"] == 80.0

    _set_baseline(expected_revision=5, value=90.0)
    snapshot_b = _build("task-b", "g_20260918T100001Z_00000000000b")
    raw_b, sha_b, size_b = _write(root_b, snapshot_b)

    assert _baseline(snapshot_b)["value"] == 90.0
    assert snapshot_b["task_id"] == "task-b"
    assert sha_a != sha_b
    assert raw_a != raw_b
    assert (root_a / "kpi" / "config-snapshot.json").read_bytes() == raw_a
    assert config_snapshot.load_config_snapshot(root_a / "kpi" / "config-snapshot.json") == snapshot_a
    assert config_snapshot.load_config_snapshot(root_b / "kpi" / "config-snapshot.json") == snapshot_b
    assert size_a == len(raw_a)
    assert size_b == len(raw_b)


def test_clearing_baseline_does_not_rewrite_frozen_task_a_or_b(isolated_db: Path, tmp_path: Path) -> None:
    _seed(80.0)
    root_a = tmp_path / "output" / "task-a"
    root_b = tmp_path / "output" / "task-b"
    snapshot_a = _build("task-a", "g_20260918T100000Z_00000000000a")
    raw_a, sha_a, _ = _write(root_a, snapshot_a)
    _set_baseline(expected_revision=5, value=90.0)
    snapshot_b = _build("task-b", "g_20260918T100001Z_00000000000b")
    raw_b, sha_b, _ = _write(root_b, snapshot_b)

    _set_baseline(expected_revision=6, value=None)
    snapshot_c = _build("task-c", "g_20260918T100002Z_00000000000c")

    assert _baseline(snapshot_c)["state"] == "no_baseline"
    assert _baseline(snapshot_c)["value"] is None
    assert _baseline(snapshot_a)["value"] == 80.0
    assert _baseline(snapshot_b)["value"] == 90.0
    assert (root_a / "kpi" / "config-snapshot.json").read_bytes() == raw_a
    assert (root_b / "kpi" / "config-snapshot.json").read_bytes() == raw_b
    assert config_snapshot.config_snapshot_sha256(raw_a) == sha_a
    assert config_snapshot.config_snapshot_sha256(raw_b) == sha_b
    assert sha_a != sha_b


def test_loading_frozen_snapshot_never_reads_database(
    isolated_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(80.0)
    root = tmp_path / "output" / "task-a"
    snapshot = _build("task-a", "g_20260918T100000Z_00000000000a")
    _write(root, snapshot)

    def forbidden() -> None:
        raise AssertionError("加载冻结快照不得访问数据库")

    monkeypatch.setattr(config_snapshot, "build_config_snapshot", forbidden)
    loaded = config_snapshot.load_config_snapshot(root / "kpi" / "config-snapshot.json")
    assert loaded == snapshot
