"""KPI v7 代表性合成包的固定身份、SC-012 场景与真实分类落位测试。"""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from app.core.archive import unpack
from app.core.checksum import sha256_file
from app.services.extraction.classification import classify_main_evidence
from app.services.scanning import TaskFileCatalog
from tests.fixtures.make_real_package import (
    KPI_V7_FIXTURE_ANCHOR_TIME,
    KPI_V7_FIXTURE_DATA_DATE,
    KPI_V7_FIXTURE_DATE,
    KPI_V7_FIXTURE_ID,
    KPI_V7_FIXTURE_MANIFEST_PATH,
    KPI_V7_FIXTURE_MISSING_FILE,
    KPI_V7_FIXTURE_PACKAGE_NAME,
    KPI_V7_FIXTURE_PERF_RESULT_NAME,
    KPI_V7_FIXTURE_SCENARIOS,
    KPI_V7_FIXTURE_WINDOW_END,
    KPI_V7_FIXTURE_WINDOW_START,
    UMF_SCENE_ROOT,
    build_kpi_v7_fixture,
)
from tests.manifest_helpers import write_catalog_manifest

# 由 T002 生成器冻结的代表性包哈希；生成器任何内容变化都必须同步更新该常量。
EXPECTED_PACKAGE_SHA256 = "84e7ce4f7ff6d4307471aae08af8d613b1fcb6ba39ef7ede7ac3efe5cb868fde"

EXPECTED_SCENARIOS = {
    "boundary-1440m-excluded",
    "boundary-cause-nonempty-excluded",
    "boundary-container-ports-excluded",
    "boundary-container-process-metric-unit-excluded",
    "boundary-corrupted-evidence",
    "boundary-display-only",
    "boundary-invalid-time",
    "boundary-no-matching-files",
    "boundary-node-metric-unit-excluded",
    "boundary-period-priority",
    "boundary-reliability-excluded",
    "boundary-volume-0-included",
    "boundary-volume-1-excluded",
    "boundary-volume-2-excluded",
    "boundary-window-inside",
    "boundary-window-outside",
    "scenario-cpu-normal",
    "scenario-cpu-over-baseline",
    "scenario-failure-count-gt-zero",
    "scenario-memory-trend",
    "scenario-missing-file",
    "scenario-multiple-periods",
    "scenario-no-baseline",
    "scenario-no-valid-points",
    "scenario-normal-path",
    "scenario-success-rate-below-100",
    "scenario-unknown-metric",
}

EXPECTED_MEMBER_NAMES = [
    "pod_metric_unit_15_0_202609180000.csv",
    "container_metric_unit_15_0_202609180000.csv",
    "ne333_Call_Session_API_Statistics_15_0_202609180000.csv",
    "pod_metric_unit_30_0_202609180000.csv",
    "pod_metric_unit_60_0_202609180000.csv",
    "pod_metric_unit_5_0_202609180000.csv",
    "container_metric_unit_30_0_202609180000.csv",
    "pod_metric_unit_1440_0_202609180000.csv",
    "container_metric_unit_1440_0_202609180000.csv",
    "pod_metric_unit_15_1_202609180000.csv",
    "pod_metric_unit_15_2_202609180000.csv",
    "container_metric_unit_15_1_202609180000.csv",
    "container_metric_unit_15_2_202609180000.csv",
    "node_metric_unit_15_0_202609180000.csv",
    "container_process_metric_unit_15_0_202609180000.csv",
    "container_ports_15_0_202609180000.csv",
]

POD_SELECTED = "pod_metric_unit_15_0_202609180000.csv"
CONTAINER_SELECTED = "container_metric_unit_15_0_202609180000.csv"
CALL_SELECTED = "ne333_Call_Session_API_Statistics_15_0_202609180000.csv"
ANCHOR_DAY = "2026-09-18"


def _load_fixture(package: Path) -> tuple[dict[str, object], dict[str, list[dict[str, str]]]]:
    with zipfile.ZipFile(package) as outer:
        manifest = json.loads(outer.read(KPI_V7_FIXTURE_MANIFEST_PATH))
        perf_name = f"{UMF_SCENE_ROOT}/Performance Measurement Results/{KPI_V7_FIXTURE_PERF_RESULT_NAME}"
        assert perf_name in outer.namelist()
        with zipfile.ZipFile(io.BytesIO(outer.read(perf_name))) as perf:
            files = {
                name: list(csv.DictReader(io.StringIO(perf.read(name).decode("utf-8"))))
                for name in perf.namelist()
                if name.endswith(".csv")
            }
    return manifest, files


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _valid_rows(rows: list[dict[str, str]], *, day: str | None = None) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for row in rows:
        if row["Reliability"] != "Reliable" or row["Cause"].strip():
            continue
        parsed = _parse_time(row["StarTime"])
        if parsed is None:
            continue
        if day is not None and parsed.strftime("%Y-%m-%d") != day:
            continue
        result.append(row)
    return result


def _object_rows(rows: list[dict[str, str]], pod: str, container: str = "") -> list[dict[str, str]]:
    return [row for row in rows if row["Pod Name"] == pod and row["Container Name"] == container]


def test_kpi_v7_fixture_is_deterministic_with_fixed_identity_and_timestamps(tmp_path: Path) -> None:
    first = build_kpi_v7_fixture(tmp_path / "first")
    second = build_kpi_v7_fixture(tmp_path / "second")

    assert first.name == second.name == KPI_V7_FIXTURE_PACKAGE_NAME
    assert first.read_bytes() == second.read_bytes()
    assert sha256_file(first) == EXPECTED_PACKAGE_SHA256
    assert list((tmp_path / "first").glob("KPI_V7_*.zip")) == [first]

    with zipfile.ZipFile(first) as outer:
        assert all(info.date_time == KPI_V7_FIXTURE_DATE for info in outer.infolist())
        perf_name = f"{UMF_SCENE_ROOT}/Performance Measurement Results/{KPI_V7_FIXTURE_PERF_RESULT_NAME}"
        with zipfile.ZipFile(io.BytesIO(outer.read(perf_name))) as perf:
            assert perf.namelist() == EXPECTED_MEMBER_NAMES
            assert all(info.date_time == KPI_V7_FIXTURE_DATE for info in perf.infolist())
        manifest = json.loads(outer.read(KPI_V7_FIXTURE_MANIFEST_PATH))

    assert manifest["schema_version"] == 1
    assert manifest["package_kind"] == "kpi_v7_representative"
    assert manifest["fixture_id"] == KPI_V7_FIXTURE_ID
    assert manifest["package_name"] == KPI_V7_FIXTURE_PACKAGE_NAME
    assert manifest["synthetic"] is True
    assert manifest["git_allowed"] is False
    assert manifest["real_data"] is False
    assert manifest["call_session_metric_count"] == 32
    assert manifest["call_session_team_focus_count"] == 32


def test_kpi_v7_fixture_covers_all_sc_012_scenarios_and_boundaries(tmp_path: Path) -> None:
    package = build_kpi_v7_fixture(tmp_path)
    manifest, files = _load_fixture(package)

    assert set(KPI_V7_FIXTURE_SCENARIOS) == EXPECTED_SCENARIOS
    assert set(manifest["scenarios"]) == EXPECTED_SCENARIOS
    assert manifest["data_date"] == KPI_V7_FIXTURE_DATA_DATE
    assert manifest["window"] == {
        "start_date": KPI_V7_FIXTURE_WINDOW_START,
        "end_date": KPI_V7_FIXTURE_WINDOW_END,
        "timezone": "Asia/Shanghai",
        "anchor_start_time": KPI_V7_FIXTURE_ANCHOR_TIME,
    }
    assert KPI_V7_FIXTURE_MISSING_FILE not in files

    call_rows = files[CALL_SELECTED]
    call_metric_columns = set(call_rows[0]) - {
        "Service Name",
        "Reliability",
        "Cause",
        "StarTime",
        "EndTime",
        "Period(Minute)",
    }
    assert len(call_metric_columns) == 32
    assert "Media Resource Creation Success Rate(%)" in call_metric_columns
    assert "DC Resource Update Success Rate(%)" in call_metric_columns
    assert {row["Service Name"] for row in call_rows} == {"UMF_Basic_KPI(Basic service indicators for new calling)"}
    assert all(row["Reliability"] == "Reliable" and not row["Cause"] for row in call_rows)

    pod_rows = files[POD_SELECTED]
    container_rows = files[CONTAINER_SELECTED]
    container_cpu_high = _valid_rows(
        _object_rows(container_rows, "pod-container", "container-cpu-high"), day=ANCHOR_DAY
    )
    container_cpu_normal = _valid_rows(
        _object_rows(container_rows, "pod-container", "container-cpu-normal"), day=ANCHOR_DAY
    )
    assert max(float(row["CPU Max Usage(%)"]) for row in container_cpu_high) == 91.0
    assert max(float(row["CPU Max Usage(%)"]) for row in container_cpu_normal) == 70.0
    container_success = _valid_rows(
        _object_rows(container_rows, "pod-container", "container-success-low"), day=ANCHOR_DAY
    )
    assert min(float(row["Success Rate(%)"]) for row in container_success) == 97.5
    container_failures = _valid_rows(
        _object_rows(container_rows, "pod-container", "container-failures"), day=ANCHOR_DAY
    )
    assert sum(int(row["Failure Count"]) for row in container_failures) == 9
    container_memory = _valid_rows(_object_rows(container_rows, "pod-container", "container-memory"))
    assert [
        max(float(row["Physical Memory Usage(%)"]) for row in container_memory if row["StarTime"].startswith(day))
        for day in ("2026-09-16", "2026-09-17", "2026-09-18")
    ] == [60.0, 68.0, 80.0]

    # CPU 当天最大值严格超过冻结基线；未超基线对象保持正常。
    cpu_high = _valid_rows(_object_rows(pod_rows, "pod-cpu-high"), day=ANCHOR_DAY)
    cpu_normal = _valid_rows(_object_rows(pod_rows, "pod-cpu-normal"), day=ANCHOR_DAY)
    assert max(float(row["CPU Max Usage(%)"]) for row in cpu_high) == 92.5
    assert max(float(row["CPU Max Usage(%)"]) for row in cpu_normal) == 75.0
    assert {item["object_key"]: item for item in manifest["baselines"]}["default/pod-cpu-high"]["value"] == 80.0
    assert {item["object_key"]: item for item in manifest["baselines"]}["default/pod-cpu-normal"]["value"] == 80.0

    # 成功率当天最低值低于 100%。
    success_rows = _valid_rows(_object_rows(pod_rows, "pod-success-low"), day=ANCHOR_DAY)
    assert min(float(row["Success Rate(%)"]) for row in success_rows) == 98.5

    # 失败数当天合计大于 0。
    failure_rows = _valid_rows(_object_rows(pod_rows, "pod-failures"), day=ANCHOR_DAY)
    assert sum(int(row["Failure Count"]) for row in failure_rows) == 12

    # 内存只展示三天趋势，不进入需处理。
    memory_rows = _valid_rows(_object_rows(pod_rows, "pod-memory"))
    daily_memory = [
        max(float(row["Physical Memory Usage(%)"]) for row in memory_rows if row["StarTime"].startswith(day))
        for day in ("2026-09-16", "2026-09-17", "2026-09-18")
    ]
    assert daily_memory == [55.0, 62.0, 78.0]

    # 无基线、无有效点与仅展示对象同时存在。
    baseline_keys = {item["object_key"] for item in manifest["baselines"]}
    assert "default/pod-no-baseline" not in baseline_keys
    assert "default/pod-container/container-no-baseline" not in baseline_keys
    assert _valid_rows(_object_rows(pod_rows, "pod-no-points")) == []
    assert "default/pod-display-only" in manifest["expected"]["display_only_objects"]

    # 未知指标列存在但未进入指标定义。
    assert "Custom Unknown Metric" in pod_rows[0]
    assert "Custom Unknown Metric" not in {item["source_column"] for item in manifest["metric_definitions"]}
    assert manifest["unknown_metrics"][0]["source_column"] == "Custom Unknown Metric"
    behaviors = {item["metric_id"]: item["behavior"] for item in manifest["metric_definitions"]}
    assert behaviors["session_count"] == "display_only"
    assert behaviors["physical_memory_usage"] == "display_only"

    # 缺失文件只在 manifest 中声明，压缩包内不存在且对象无数据行。
    missing_file = next(item for item in manifest["files"] if item["role"] == "missing")
    assert missing_file["present"] is False
    assert missing_file["name"] == KPI_V7_FIXTURE_MISSING_FILE
    assert _object_rows(pod_rows, "pod-missing") == []
    assert manifest["expected"]["missing_file_objects"] == ["default/pod-missing"]

    # 多周期与排除反例齐全。
    pod_periods = {
        int(name.split("_")[3]) for name in files if name.startswith("pod_metric_unit_") and name.split("_")[4] == "0"
    }
    assert pod_periods == {5, 15, 30, 60, 1440}
    roles = {item["name"]: item["role"] for item in manifest["files"]}
    assert roles["pod_metric_unit_1440_0_202609180000.csv"] == "excluded_period"
    assert roles["pod_metric_unit_15_1_202609180000.csv"] == "excluded_volume"
    assert roles["pod_metric_unit_15_2_202609180000.csv"] == "excluded_volume"
    assert roles["node_metric_unit_15_0_202609180000.csv"] == "out_of_scope"
    assert roles["container_process_metric_unit_15_0_202609180000.csv"] == "out_of_scope"
    assert roles["container_ports_15_0_202609180000.csv"] == "out_of_scope"
    assert files["pod_metric_unit_30_0_202609180000.csv"][0]["CPU Max Usage(%)"] == "10"
    assert files["pod_metric_unit_1440_0_202609180000.csv"][0]["CPU Max Usage(%)"] == "99.9"
    assert files["pod_metric_unit_15_1_202609180000.csv"][0]["CPU Max Usage(%)"] == "99.9"

    # 窗口外、非 Reliable、非空 Cause、非法时间均不参与当天判定，且不改变窗口锚点。
    high_rows = _object_rows(pod_rows, "pod-cpu-high")
    outside = next(row for row in high_rows if row["StarTime"] == "2026-09-15 23:00:00")
    assert float(outside["CPU Max Usage(%)"]) == 99.9
    assert next(row for row in high_rows if row["Reliability"] == "Unreliable")["StarTime"] == "2026-09-18 07:00:00"
    assert next(row for row in high_rows if row["Cause"].strip())["StarTime"] == "2026-09-18 07:30:00"
    assert next(row for row in high_rows if row["StarTime"] == "not-a-valid-time")
    assert max(_parse_time(row["StarTime"]) for row in _valid_rows(pod_rows)) == datetime.strptime(
        KPI_V7_FIXTURE_ANCHOR_TIME, "%Y-%m-%d %H:%M:%S"
    )

    # 仅展示指标的无效数值不进入需处理；重复点不重复计数。
    display_rows = _object_rows(pod_rows, "pod-display-only")
    assert any(row["CPU Max Usage(%)"] == "" for row in display_rows)
    duplicate = manifest["duplicate_points"]
    assert duplicate["object_key"] == "default/pod-cpu-normal"
    assert (
        sum(1 for row in pod_rows if row["StarTime"] == duplicate["start_time"] and row["Pod Name"] == "pod-cpu-normal")
        == 2
    )

    # 运行时边界探针必须有明确、可重复的操作说明。
    probes = manifest["derived_probes"]
    assert probes["boundary-no-matching-files"]
    assert probes["boundary-corrupted-evidence"]


def test_kpi_v7_fixture_runs_through_real_classification(tmp_path: Path) -> None:
    """合成包必须按真实 UMF 场景结构把 PerfResult 成员展开到 kpi/。"""
    package = build_kpi_v7_fixture(tmp_path / "input")
    extracted = tmp_path / "extracted"
    unpack(package, extracted)
    data_dir = tmp_path / "task"
    shutil.copytree(extracted / UMF_SCENE_ROOT, data_dir / ".main" / UMF_SCENE_ROOT)

    run = classify_main_evidence(data_dir, product="UMF")
    write_catalog_manifest(data_dir, [entry.path for entry in run.catalog])
    kpi_paths = {Path(entry.path) for entry in run.catalog if entry.path.startswith("kpi/")}

    assert len(kpi_paths) == len(EXPECTED_MEMBER_NAMES)
    assert Path(f"kpi/{POD_SELECTED}") in kpi_paths
    assert Path(f"kpi/{CONTAINER_SELECTED}") in kpi_paths
    assert Path("kpi/node_metric_unit_15_0_202609180000.csv") in kpi_paths
    assert Path("kpi/container_process_metric_unit_15_0_202609180000.csv") in kpi_paths
    assert Path("kpi/container_ports_15_0_202609180000.csv") in kpi_paths
    catalog_paths = TaskFileCatalog.build(data_dir).paths()
    assert kpi_paths <= set(catalog_paths)


def test_kpi_v7_fixture_contains_no_real_data_paths(tmp_path: Path) -> None:
    package = build_kpi_v7_fixture(tmp_path)
    manifest, files = _load_fixture(package)

    text = (
        json.dumps(manifest, ensure_ascii=False)
        + "\n"
        + "\n".join("\n".join(",".join(row.values()) for row in rows) for rows in files.values())
    )
    for forbidden in ("/Users/", "/home/", "/tmp/", "uploads/", "output/", "local_run/", "data/"):
        assert forbidden not in text
    assert re.search(r"[A-Za-z]:\\", text) is None
    assert manifest["real_data"] is False
    assert manifest["call_session_metric_count"] == 32
    assert manifest["call_session_team_focus_count"] == 32
    assert all(not Path(name).is_absolute() and ".." not in Path(name).parts for name in files)
