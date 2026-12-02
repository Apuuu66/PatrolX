"""KPI v7 任务冻结配置快照核心测试。"""

from __future__ import annotations

import copy
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import delete

from app.models.db import (
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    KpiV7TagDefinition,
    session_factory,
)
from app.services.kpi_v7 import config_snapshot
from app.services.kpi_v7.errors import KpiConfigError

NOW = datetime(2026, 9, 18, 9, 59, 58, tzinfo=UTC)
TASK_ID = "task_20260918_001"
GENERATION_ID = "g_20260918T100000Z_0123456789ab"
TASK_CONTEXT = {"province": "DEMO_PROVINCE", "operator": "DEMO_OPERATOR", "product": "UMF", "version": "R24.1"}


def _seed() -> None:
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                display_name="Pod A",
                source="preset",
                revision=3,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="pod-unbound",
                display_name="Pod Unbound",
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
                revision=4,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-candidate",
                metric_id="CANDIDATE",
                name_zh="候选指标",
                name_en="Candidate",
                unit_code="count",
                primary_behavior="display_only",
                lifecycle_state="pending",
                source="discovered",
                revision=0,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7TagDefinition(
                tag_id="tag_custom",
                tag_code="custom",
                name="自定义",
                description=None,
                color=None,
                state="active",
                system_seeded=False,
                sort_order=90,
                revision=2,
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
                source_column="CPU",
                source_column_key="cpu",
                source_path_patterns=["**/pod_metric_unit_*.csv"],
                state="confirmed",
                source="preset",
                revision=2,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-candidate",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-candidate",
                source_column="CANDIDATE",
                source_column_key="candidate",
                source_path_patterns=["**/pod_metric_unit_*.csv"],
                state="candidate",
                source="discovered",
                revision=0,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add_all(
            [
                KpiV7MetricTag(
                    metric_definition_id="metric-cpu", tag_id="tag_team_focus", source="preset", assigned_at=NOW
                ),
                KpiV7MetricTag(
                    metric_definition_id="metric-cpu", tag_id="tag_custom", source="preset", assigned_at=NOW
                ),
            ]
        )
        session.add(
            KpiV7Baseline(
                baseline_id="baseline-cpu",
                version_key="R24.1",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                baseline_value=80.0,
                state="active",
                source="preset",
                revision=5,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()


def _build(**overrides: object) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "task_id": TASK_ID,
        "generation_id": GENERATION_ID,
        "task_context": TASK_CONTEXT,
        "frozen_at": NOW,
    }
    kwargs.update(overrides)
    with session_factory() as session:
        return config_snapshot.build_config_snapshot(session, **kwargs)  # type: ignore[arg-type]


def test_snapshot_freezes_confirmed_bindings_tags_and_baselines(isolated_db: Path) -> None:
    _seed()
    snapshot = _build()
    assert snapshot["schema_version"] == "patrolx.kpi.config-snapshot/1"
    assert snapshot["rule_version"] == "7.0.1"
    assert snapshot["task_id"] == TASK_ID
    assert snapshot["generation_id"] == GENERATION_ID
    assert snapshot["frozen_at"] == "2026-09-18T09:59:58.000Z"
    assert snapshot["version_key"] == "UNVERSIONED"
    assert snapshot["task_context"] == TASK_CONTEXT
    assert snapshot["selection_policy"] == {
        "window_days": 3,
        "window_anchor": "latest_valid_star_at",
        "period_priority_minutes": [15, 30, 60, 5],
        "excluded_period_minutes": [1440],
        "volume": 0,
    }
    units = snapshot["measurement_units"]
    assert [unit["measurement_unit_id"] for unit in units] == [
        "pod_metric_unit",
        "container_metric_unit",
        "call_session_api_statistics",
    ]
    pod = units[0]
    assert pod["inspection_enabled"] is True
    assert pod["objects"] == [{"object_key": "pod-a", "display_name": "Pod A", "revision": 3}]
    assert [metric["metric_definition_id"] for metric in pod["metrics"]] == ["metric-cpu"]
    metric = pod["metrics"][0]
    assert metric["unit_code"] == "percent"
    assert metric["primary_behavior"] == "cpu_guard"
    assert metric["additional_tags"] == [
        {"tag_id": "tag_team_focus", "code": "team_focus", "name": "团队关注", "color": "#1677FF"},
        {"tag_id": "tag_custom", "code": "custom", "name": "自定义", "color": None},
    ]
    assert [binding["binding_id"] for binding in pod["bindings"]] == ["binding-cpu"]
    assert pod["bindings"][0]["source_path_patterns"] == ["**/pod_metric_unit_*.csv"]
    assert pod["baselines"] == [
        {
            "baseline_id": "baseline-cpu",
            "version": "R24.1",
            "measurement_unit_id": "pod_metric_unit",
            "object_key": "pod-a",
            "metric_definition_id": "metric-cpu",
            "state": "active",
            "value": 80.0,
            "unit": "percent",
            "revision": 5,
            "frozen_at": "2026-09-18T09:59:58.000Z",
        }
    ]
    container = units[1]
    assert container["objects"] == []
    assert container["bindings"] == []


def test_snapshot_is_immutable_after_database_changes(isolated_db: Path) -> None:
    _seed()
    snapshot = _build()
    raw_before = config_snapshot.serialize_config_snapshot(snapshot)
    with session_factory() as session:
        metric = session.get(KpiV7MetricDefinition, "metric-cpu")
        tag = session.get(KpiV7TagDefinition, "tag_team_focus")
        baseline = session.get(KpiV7Baseline, "baseline-cpu")
        assert metric is not None and tag is not None and baseline is not None
        metric.name_zh = "被修改的指标"
        tag.color = "#FF0000"
        baseline.baseline_value = 1.0
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-new",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-unbound",
                metric_definition_id="metric-cpu",
                source_column="CPU_NEW",
                source_column_key="cpu_new",
                source_path_patterns=["**/new.csv"],
                state="confirmed",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()
    assert snapshot["measurement_units"][0]["metrics"][0]["name_zh"] == "CPU 使用率"
    assert snapshot["measurement_units"][0]["metrics"][0]["additional_tags"][0]["color"] == "#1677FF"
    assert snapshot["measurement_units"][0]["baselines"][0]["value"] == 80.0
    assert len(snapshot["measurement_units"][0]["bindings"]) == 1
    assert config_snapshot.serialize_config_snapshot(snapshot) == raw_before


def test_snapshot_write_and_load_never_touch_database(isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed()
    snapshot = _build()
    path = isolated_db.parent / "config-snapshot.json"

    def _explode() -> None:
        raise AssertionError("写入/加载冻结快照时不得访问数据库")

    monkeypatch.setattr("app.models.db.session_factory", _explode)
    size, digest = config_snapshot.write_config_snapshot(path, snapshot)
    assert size == path.stat().st_size
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    loaded = config_snapshot.load_config_snapshot(path)
    assert loaded == snapshot


def test_snapshot_requires_both_fixed_units(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        session.execute(
            delete(KpiV7MeasurementUnit).where(KpiV7MeasurementUnit.measurement_unit_id == "container_metric_unit")
        )
        session.commit()
    with pytest.raises(KpiConfigError) as exc:
        _build()
    assert exc.value.code == "kpi_config_incomplete"


def test_snapshot_rejects_invalid_tag_color_and_binding_reference(isolated_db: Path) -> None:
    _seed()
    snapshot = _build()
    invalid_color = copy.deepcopy(snapshot)
    invalid_color["measurement_units"][0]["metrics"][0]["additional_tags"][0]["color"] = "red"
    with pytest.raises(KpiConfigError) as exc:
        config_snapshot.validate_config_snapshot(invalid_color)
    assert exc.value.code == "kpi_config_snapshot_invalid"

    invalid_binding = copy.deepcopy(snapshot)
    invalid_binding["measurement_units"][0]["bindings"][0]["object_key"] = "missing-object"
    with pytest.raises(KpiConfigError) as exc:
        config_snapshot.validate_config_snapshot(invalid_binding)
    assert exc.value.code == "kpi_config_snapshot_invalid"


def test_snapshot_serialization_is_deterministic(isolated_db: Path) -> None:
    _seed()
    first = _build()
    second = _build()
    assert config_snapshot.serialize_config_snapshot(first) == config_snapshot.serialize_config_snapshot(second)
    assert config_snapshot.config_snapshot_sha256(first) == config_snapshot.config_snapshot_sha256(second)
    later = _build(frozen_at=NOW.replace(minute=0))
    assert config_snapshot.serialize_config_snapshot(later) != config_snapshot.serialize_config_snapshot(first)


def test_snapshot_normalizes_version_key(isolated_db: Path) -> None:
    _seed()
    assert _build(version_key="   ")["version_key"] == "UNVERSIONED"
    assert _build(version_key=" R24.1 ")["version_key"] == "R24.1"


def test_snapshot_excludes_unconfirmed_and_unbound_entries(isolated_db: Path) -> None:
    _seed()
    snapshot = _build()
    pod = snapshot["measurement_units"][0]
    assert "pod-unbound" not in {item["object_key"] for item in pod["objects"]}
    assert "binding-candidate" not in {item["binding_id"] for item in pod["bindings"]}
    assert "metric-candidate" not in {item["metric_definition_id"] for item in pod["metrics"]}
