"""KPI v8 边界夹具的确定性与场景覆盖测试。"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from tests.fixtures.make_real_package import (
    KPI_V8_BOUNDARY_MANIFEST_PATH,
    KPI_V8_BOUNDARY_PACKAGE_NAME,
    KPI_V8_BOUNDARY_PERF_MEMBER,
    KPI_V8_BOUNDARY_SCENARIOS,
    build_kpi_v8_boundary_fixture,
)

PERF_MEMBER = KPI_V8_BOUNDARY_PERF_MEMBER


def _read_package(package: Path) -> tuple[dict[str, object], dict[str, bytes]]:
    with zipfile.ZipFile(package) as outer:
        manifest = json.loads(outer.read(KPI_V8_BOUNDARY_MANIFEST_PATH))
        perf = zipfile.ZipFile(io.BytesIO(outer.read(PERF_MEMBER)))
        members = {name: perf.read(name) for name in perf.namelist()}
        perf.close()
        return manifest, members


def _csv_rows(
    content: bytes,
    encoding: str = "utf-8-sig",
    *,
    header_line: int = 0,
) -> tuple[list[str], list[dict[str, str]]]:
    text = content.decode(encoding)
    lines = text.splitlines()
    header = lines[header_line].split(",")
    reader = csv.DictReader(io.StringIO("\n".join(lines[header_line:])))
    return header, list(reader)


def test_kpi_v8_boundary_fixture_is_deterministic(tmp_path: Path) -> None:
    first = build_kpi_v8_boundary_fixture(tmp_path / "first")
    second = build_kpi_v8_boundary_fixture(tmp_path / "second")

    assert first.name == second.name == KPI_V8_BOUNDARY_PACKAGE_NAME
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as package:
        assert all(info.date_time == (2026, 12, 3, 10, 0, 0) for info in package.infolist())


def test_kpi_v8_boundary_fixture_scenarios_are_frozen(tmp_path: Path) -> None:
    package = build_kpi_v8_boundary_fixture(tmp_path)
    manifest, _ = _read_package(package)

    assert manifest["fixture_id"] == "kpi_v8_boundary_fixture_20261203"
    assert manifest["schema_version"] == "patrolx.fixture.kpi_v8_boundary/1"
    assert manifest["scenarios"] == list(KPI_V8_BOUNDARY_SCENARIOS)
    assert set(KPI_V8_BOUNDARY_SCENARIOS) == {
        "multi-period-header-union",
        "only-1440m",
        "filename-unit-name-mismatch",
        "fragment-ambiguity",
        "duplicate-and-normalization-collision",
        "empty-dimension-value",
        "gbk-fullwidth-colon",
        "resource-import-conflict",
        "same-key-multiple-hits",
        "kpi-directory-non-kpi-file",
        "missing-reliability-column",
    }


def test_kpi_v8_boundary_fixture_csv_boundaries(tmp_path: Path) -> None:
    package = build_kpi_v8_boundary_fixture(tmp_path)
    _, members = _read_package(package)

    period_headers = {
        period: _csv_rows(members[f"pod_metric_unit_{period}_0_202612030000.csv"])[0] for period in (5, 15, 30, 60)
    }
    assert set(period_headers[5]) <= set(period_headers[15])
    assert "CPU Max Usage(%)" in period_headers[60]
    assert "Pod Name" in period_headers[30] and "Namespace" in period_headers[15]

    only_header, only_rows = _csv_rows(members["node_metric_unit_1440_0_202612030000.csv"])
    assert only_header[4] == "Period(Minute)"
    assert {row["Period(Minute)"] for row in only_rows} == {"1440"}

    mismatch_header, mismatch_rows = _csv_rows(members["runtime_export_15_0_202612030000.csv"])
    assert mismatch_header[0] == "Measurement Unit Name"
    assert {row["Measurement Unit Name"] for row in mismatch_rows} == {"Pod Metric Unit"}

    ambiguous_a, ambiguous_b = (
        members["collector_pod_metric_unit_15_0_202612030000.csv"],
        members["pod_metric_unit_export_15_0_202612030000.csv"],
    )
    assert ambiguous_a != ambiguous_b

    duplicate_header, duplicate_rows = _csv_rows(members["pod_metric_unit_15_1_202612030000.csv"])
    assert duplicate_header.count("CPU Max Usage(%)") == 2
    assert "CPU Usage（%）" in duplicate_header
    assert duplicate_rows[0]["Namespace"] == ""

    gbk_text = members["gbk_unit_15_0_202612030000.csv"].decode("gbk")
    gbk_header, gbk_rows = _csv_rows(members["gbk_unit_15_0_202612030000.csv"], encoding="gbk", header_line=1)
    assert "测量单元名称：Pod Metric Unit" in gbk_text.splitlines()[0]
    assert gbk_rows[0]["服务名"] == "Pod Metric Unit"

    missing_header, missing_rows = _csv_rows(members["call_session_15_0_202612030000.csv"])
    assert "Reliability" not in missing_header
    assert missing_rows[0]["Call Success Rate(%)"] == "99.90"


def test_kpi_v8_boundary_fixture_resource_boundaries(tmp_path: Path) -> None:
    package = build_kpi_v8_boundary_fixture(tmp_path)
    _, members = _read_package(package)

    conflict_text = members["KPI/resource_import/conflicts.csv"].decode("utf-8")
    assert "MU,mu__pod_metric_unit" in conflict_text
    assert "ME__211" in conflict_text
    assert "XX_UNKNOWN_211" in conflict_text
    assert "ME__211,Success Rate(%)" in conflict_text
    assert "ME_211,CPU Usage(%)" in conflict_text

    non_kpi = members["KPI/README.md"]
    assert non_kpi.startswith(b"# KPI fixture\n")
