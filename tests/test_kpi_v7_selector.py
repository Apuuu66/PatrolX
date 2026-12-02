"""KPI v7 冻结配置驱动的目标 CSV 选择器测试。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.models.kpi_v7 import KpiTaskMeasurementUnitSelectionV7
from app.services.kpi_v7 import selector
from app.services.kpi_v7.config_snapshot import validate_config_snapshot
from app.services.kpi_v7.errors import KpiConfigError
from app.services.scanning.catalog import CatalogEntry, TaskFileCatalog

TASK_ID = "task_20260918_001"


def _snapshot(patterns_by_unit: dict[str, list[str]]) -> dict[str, object]:
    units: list[dict[str, object]] = []
    for unit_id in ("pod_metric_unit", "container_metric_unit", "call_session_api_statistics"):
        patterns = patterns_by_unit.get(unit_id, [])
        units.append(
            {
                "measurement_unit_id": unit_id,
                "measurement_unit_type": unit_id,
                "name_zh": unit_id,
                "name_en": unit_id,
                "inspection_enabled": True,
                "revision": 0,
                "objects": [{"object_key": "obj", "display_name": "Obj", "revision": 0}] if patterns else [],
                "metrics": [
                    {
                        "metric_definition_id": "metric-x",
                        "metric_id": "X",
                        "name_zh": "X",
                        "name_en": "X",
                        "unit_code": "percent",
                        "display_unit": None,
                        "primary_behavior": "cpu_guard",
                        "revision": 0,
                        "additional_tags": [],
                    }
                ]
                if patterns
                else [],
                "bindings": [
                    {
                        "binding_id": "bind",
                        "object_key": "obj",
                        "metric_definition_id": "metric-x",
                        "source_column": "X",
                        "source_path_patterns": patterns,
                        "revision": 0,
                    }
                ]
                if patterns
                else [],
                "baselines": [],
            }
        )
    return {
        "schema_version": "patrolx.kpi.config-snapshot/1",
        "task_id": TASK_ID,
        "generation_id": "g_1",
        "frozen_at": "2026-09-18T09:59:58.000Z",
        "rule_version": "7.0.1",
        "timezone": "Asia/Shanghai",
        "version_key": "UNVERSIONED",
        "task_context": {"province": None, "operator": None, "product": None, "version": "R24.1"},
        "selection_policy": {
            "window_days": 3,
            "window_anchor": "latest_valid_star_at",
            "period_priority_minutes": [15, 30, 60, 5],
            "excluded_period_minutes": [1440],
            "volume": 0,
        },
        "measurement_units": units,
    }


def _catalog(tmp_path: Path, files: dict[str, bytes], missing: set[str] | None = None) -> TaskFileCatalog:
    root = tmp_path / "site"
    root.mkdir(parents=True, exist_ok=True)
    entries: list[CatalogEntry] = []
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        entries.append(
            CatalogEntry(relative=Path(relative), sha256=hashlib.sha256(content).hexdigest(), size=len(content))
        )
    for relative in missing or set():
        entries.append(CatalogEntry(relative=Path(relative), sha256="0" * 64, size=1))
    entries.sort(key=lambda entry: entry.relative.as_posix())
    return TaskFileCatalog(root=root, _entries=tuple(entries))


def _selection(result: selector.MeasurementUnitSelection) -> KpiTaskMeasurementUnitSelectionV7:
    assert result.skip_reason is None
    return result.selection


def test_selects_only_15m_volume_zero_and_out_of_scope_is_never_hashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {
        "kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15",
        "kpi/pod_metric_unit_30_0_202609180000.csv": b"pod-30",
        "kpi/pod_metric_unit_1440_0_202609180000.csv": b"pod-1440",
        "kpi/pod_metric_unit_15_1_202609180000.csv": b"pod-vol1",
        "kpi/container_metric_unit_15_0_202609180000.csv": b"container-15",
        "kpi/node_metric_unit_15_0_202609180000.csv": b"node",
        "kpi/container_process_metric_unit_15_0_202609180000.csv": b"process",
        "kpi/container_ports_15_0_202609180000.csv": b"ports",
    }
    catalog = _catalog(tmp_path, files)
    hashed: list[str] = []

    def _record_sha(path: Path) -> str:
        hashed.append(path.relative_to(catalog.root).as_posix())
        return hashlib.sha256(path.read_bytes()).hexdigest()

    monkeypatch.setattr("app.services.scanning.catalog.sha256_file", _record_sha)
    snapshot = _snapshot({"pod_metric_unit": [r"kpi/.*\.csv"], "container_metric_unit": [r"kpi/.*\.csv"]})
    results = selector.select_measurement_units(snapshot, catalog, task_id=TASK_ID)
    pod = _selection(results["pod_metric_unit"])
    container = _selection(results["container_metric_unit"])
    assert [item.relative_path for item in pod.source_files] == ["kpi/pod_metric_unit_15_0_202609180000.csv"]
    assert [item.relative_path for item in container.source_files] == [
        "kpi/container_metric_unit_15_0_202609180000.csv"
    ]
    assert pod.period_minutes == 15
    assert container.period_minutes == 15
    assert pod.source_files[0].sha256 == hashlib.sha256(b"pod-15").hexdigest()
    assert pod.source_files[0].source_file_id == selector.source_file_id(
        TASK_ID, Path("kpi/pod_metric_unit_15_0_202609180000.csv")
    )
    assert sorted(hashed) == [
        "kpi/container_metric_unit_15_0_202609180000.csv",
        "kpi/pod_metric_unit_15_0_202609180000.csv",
    ]


def test_period_fallback_and_excluded_period(tmp_path: Path) -> None:
    cases: list[tuple[dict[str, bytes], int | None, str | None]] = [
        (
            {
                "kpi/pod_metric_unit_30_0_202609180000.csv": b"30",
                "kpi/pod_metric_unit_60_0_202609180000.csv": b"60",
                "kpi/pod_metric_unit_5_0_202609180000.csv": b"5",
            },
            30,
            None,
        ),
        ({"kpi/pod_metric_unit_60_0_202609180000.csv": b"60"}, 60, None),
        ({"kpi/pod_metric_unit_5_0_202609180000.csv": b"5"}, 5, None),
        ({"kpi/pod_metric_unit_1440_0_202609180000.csv": b"1440"}, None, "no_supported_period"),
    ]
    for files, expected_period, expected_skip in cases:
        results = selector.select_measurement_units(
            _snapshot({"pod_metric_unit": [r"kpi/pod_metric_unit_.*\.csv"]}),
            _catalog(tmp_path / str(expected_period), files),
            task_id=TASK_ID,
        )
        pod = results["pod_metric_unit"]
        assert pod.skip_reason == expected_skip
        if expected_period is not None:
            assert _selection(pod).period_minutes == expected_period


def test_volume_and_binding_skip_reasons(tmp_path: Path) -> None:
    volume_only = _catalog(tmp_path / "vol", {"kpi/pod_metric_unit_15_1_202609180000.csv": b"v1"})
    results = selector.select_measurement_units(
        _snapshot({"pod_metric_unit": [r"kpi/pod_metric_unit_.*\.csv"]}), volume_only, task_id=TASK_ID
    )
    assert results["pod_metric_unit"].skip_reason == "no_volume_0_files"

    no_bindings = _catalog(tmp_path / "empty", {})
    results = selector.select_measurement_units(_snapshot({}), no_bindings, task_id=TASK_ID)
    assert results["pod_metric_unit"].skip_reason == "no_confirmed_bindings"
    assert results["container_metric_unit"].skip_reason == "no_confirmed_bindings"

    no_match = _catalog(tmp_path / "nomatch", {"kpi/other.csv": b"x"})
    results = selector.select_measurement_units(
        _snapshot({"pod_metric_unit": [r"kpi/pod_metric_unit_.*\.csv"]}), no_match, task_id=TASK_ID
    )
    assert results["pod_metric_unit"].skip_reason == "no_matching_files"


def test_missing_file_is_isolated_and_fully_missing_skips(tmp_path: Path) -> None:
    snapshot = _snapshot({"pod_metric_unit": [r"kpi/pod_metric_unit_.*\.csv"]})
    partial = _catalog(
        tmp_path / "partial",
        {"kpi/pod_metric_unit_15_0_202609180000.csv": b"ok"},
        missing={"kpi/pod_metric_unit_15_0_missing_202609180000.csv"},
    )
    results = selector.select_measurement_units(snapshot, partial, task_id=TASK_ID)
    pod = results["pod_metric_unit"]
    assert pod.skip_reason is None
    assert [item.relative_path for item in pod.selection.source_files] == ["kpi/pod_metric_unit_15_0_202609180000.csv"]
    assert pod.source_errors[0].relative_path == "kpi/pod_metric_unit_15_0_missing_202609180000.csv"

    only_missing = _catalog(tmp_path / "missing", {}, missing={"kpi/pod_metric_unit_15_0_missing_202609180000.csv"})
    results = selector.select_measurement_units(snapshot, only_missing, task_id=TASK_ID)
    assert results["pod_metric_unit"].skip_reason == "source_files_unavailable"


def test_selector_never_queries_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = _catalog(tmp_path, {"kpi/pod_metric_unit_15_0_202609180000.csv": b"ok"})

    def _explode() -> None:
        raise AssertionError("selector 不得查询可变配置数据库")

    monkeypatch.setattr("app.models.db.session_factory", _explode)
    results = selector.select_measurement_units(
        _snapshot({"pod_metric_unit": [r"kpi/pod_metric_unit_.*\.csv"]}), catalog, task_id=TASK_ID
    )
    assert _selection(results["pod_metric_unit"]).period_minutes == 15


def test_parses_vendor_prefixed_measurement_unit_file_names(tmp_path: Path) -> None:
    files = {
        "kpi/ne331_Pod_Metric_Unit_5_0_202610251728.csv": b"pod",
        "kpi/ne331_Container_Metric_Unit_5_0_202610251728.csv": b"container",
    }
    results = selector.select_measurement_units(
        _snapshot(
            {
                "pod_metric_unit": [r"(?i)kpi/.*pod_metric_unit.*\.csv"],
                "container_metric_unit": [r"(?i)kpi/.*container_metric_unit.*\.csv"],
            }
        ),
        _catalog(tmp_path / "vendor", files),
        task_id=TASK_ID,
    )
    assert _selection(results["pod_metric_unit"]).period_minutes == 5
    assert _selection(results["pod_metric_unit"]).source_files[0].relative_path == (
        "kpi/ne331_Pod_Metric_Unit_5_0_202610251728.csv"
    )
    assert _selection(results["container_metric_unit"]).period_minutes == 5
    assert _selection(results["container_metric_unit"]).source_files[0].relative_path == (
        "kpi/ne331_Container_Metric_Unit_5_0_202610251728.csv"
    )


def test_selector_rejects_incomplete_snapshot(tmp_path: Path) -> None:
    snapshot = _snapshot({"pod_metric_unit": [r"kpi/pod_metric_unit_.*\.csv"]})
    broken = dict(snapshot)  # type: ignore[arg-type]
    broken["measurement_units"] = [
        unit for unit in snapshot["measurement_units"] if unit["measurement_unit_id"] == "pod_metric_unit"
    ]  # type: ignore[index,union-attr]
    with pytest.raises(KpiConfigError):
        validate_config_snapshot(broken)
