"""KPI v8 性能探针的 fail-closed 观测测试。"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path

import pytest

from tests.performance.kpi_v7_probe import SyntheticFixtureError
from tests.performance.kpi_v8_probe import (
    KpiV8Probe,
    build_probe_config,
    install_from_environment,
)


def _site(tmp_path: Path) -> tuple[Path, Path, Path]:
    site = tmp_path / "site"
    kpi_dir = site / "kpi"
    kpi_dir.mkdir(parents=True)
    selected = kpi_dir / "pod_metric_unit_15_0_202612030000.csv"
    out_of_scope = kpi_dir / "unknown_unit_15_0_202612030000.csv"
    selected.write_text("Pod Metric Unit,Reliability\npod-a,Reliable\n", encoding="utf-8")
    out_of_scope.write_text("Unknown Unit,Reliability\npod-a,Reliable\n", encoding="utf-8")
    marker = site / ".patrolx-synthetic-fixture.json"
    marker.write_text(
        json.dumps({"schema_version": 1, "synthetic": True, "kind": "kpi_v8"}, ensure_ascii=False),
        encoding="utf-8",
    )
    return site, selected, out_of_scope


def test_v8_probe_counts_scope_boundary_and_csv_full_parse(tmp_path: Path) -> None:
    site, selected, out_of_scope = _site(tmp_path)
    probe = KpiV8Probe(
        data_dir=site,
        selected_csv_paths={selected.relative_to(site)},
        expected_marker_kind="kpi_v8",
    )
    probe.start()
    try:
        os.stat(out_of_scope)
        with out_of_scope.open("rb") as handle:
            hashlib.sha256(handle.read()).hexdigest()
        with selected.open("r", encoding="utf-8", newline="") as handle:
            assert list(csv.DictReader(handle))
    finally:
        probe.stop()

    snapshot = probe.snapshot()
    assert snapshot["probe"] == "kpi_v8"
    counters = snapshot["counters"]
    assert isinstance(counters, dict)
    assert counters["out_of_scope_csv_stat"] == 1
    assert counters["out_of_scope_csv_open"] >= 1
    assert counters["out_of_scope_csv_read"] == 1
    assert counters["out_of_scope_csv_hash"] == 1
    assert counters["selected_csv_open"] == 1
    parse = snapshot["csv_full_parse"]
    assert isinstance(parse, dict)
    assert parse["counts"][str(selected.relative_to(site))] == 1


def test_v8_probe_rejects_non_synthetic_marker(tmp_path: Path) -> None:
    site, _, _ = _site(tmp_path)
    (site / ".patrolx-synthetic-fixture.json").write_text(
        json.dumps({"schema_version": 1, "synthetic": False, "kind": "kpi_v8"}),
        encoding="utf-8",
    )
    with pytest.raises(SyntheticFixtureError) as exc_info:
        KpiV8Probe(data_dir=site, selected_csv_paths=(), expected_marker_kind="kpi_v8")
    assert exc_info.value.code == "synthetic_marker_invalid"


def test_v8_probe_config_and_environment_install(tmp_path: Path, monkeypatch: object) -> None:
    site, selected, _ = _site(tmp_path)
    event_log = tmp_path / "events.jsonl"
    config = build_probe_config(
        site,
        selected_csv_paths=[str(selected.relative_to(site))],
        event_log_path=event_log,
        run_id="v8-probe-test",
    )
    config_path = tmp_path / "probe.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    os.environ["PATROLX_KPI_V8_PROBE_CONFIG"] = str(config_path)
    try:
        probe = install_from_environment()
    finally:
        os.environ.pop("PATROLX_KPI_V8_PROBE_CONFIG", None)

    assert probe is not None
    assert probe._probe_name == "kpi_v8"
    assert probe._selected_rels == frozenset({str(selected.relative_to(site))})
    probe.start()
    try:
        probe.record_full_parse(selected)
    finally:
        probe.stop()
