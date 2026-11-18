"""KPI 点文件存储：代表性合成样例的任务级验收断言（T006）。

本文件定义 point store / 任务产物 API 的可重复合成样例验收语义。
目标 API 位于 ``app/services/kpi_point_store.py``。

覆盖（任务级语义，不重复 T002 的底层 Schema/清单/指纹单元断言）：
- 合法零点指标：``0.0`` 是合法有效值；零数据行生成合法空 generation。
- 单点与多点，并按稳定排序键返回。
- 重复测量时间逐点保留、不在点层去重。
- 多来源文件证据完整，来源文件集合不丢失。
- 多别名按表头顺序取首个有效值，全部别名证据进入 ``source_rows``。
- 非法/空测量时间进入 ``1970-01-01`` 哨兵分区（``invalid|empty``）。
- NaN/Inf 非有限值状态与原文保留。
- UTC+8 自然日分区边界。
- Unicode 对象键与列名。
- 相同输入可重复生成相同语义结果。

CSV 最小契约（与真实 KPI 测量单元 CSV 一致）：
1. 前导两行：``设备类型：<network_element_type>``、``测量单元名称：<unit>``。
2. 表头：``container,测量开始时间,测量结束时间,周期(分钟),<指标别名列...>``。
3. 数据行：第一列为对象键；测量开始时间为本地时间（无时区视为 UTC+8），
   带时区时按 UTC 规范化；空/非法时间保留行并进入哨兵分区。
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import app.services.kpi_point_store as kpi_point_store
from app.services.kpi_point_store import (
    PointGeneration,
    build_point_generation,
    iter_generation_points,
    read_generation_evidence,
    select_generation_files,
)

TASK_ID = "task-kpi-point-fixture"
NETWORK_ELEMENT_TYPE = "UMF"
SOURCE_RULE_CODE = "kpi.measurement_units"
RULE_VERSION = "3.4.0"
MEASUREMENT_UNIT_ID = "MU_MEDIA_FIXTURE"
MEASUREMENT_UNIT_NAME = "媒体面-测试单元"
CALL_MEASUREMENT_UNIT_ID = "MU_CALL_FIXTURE"
CALL_MEASUREMENT_UNIT_NAME = "语音面-测试单元"
VIDEO_MEASUREMENT_UNIT_ID = "MU_VIDEO_FIXTURE"
VIDEO_MEASUREMENT_UNIT_NAME = "视频面-测试单元"
SENTINEL_DATE = date(1970, 1, 1)
MEASURED_AT_FMT = "%Y-%m-%d %H:%M:%S"

BASE_HEADER = ["container", "测量开始时间", "测量结束时间", "周期(分钟)"]

# 指标 -> 按表头顺序的别名列名；多个别名只产生一个逻辑点，取首个有效值。
ALIAS_GROUPS: dict[str, list[str]] = {
    "ME_CREATION_REQUESTS": ["Number of Media Resource Creation Requests(times)"],
    "ME_CREATION_SUCCESS_RATE": ["Creation Success Rate A(%)", "Creation Success Rate B(%)"],
    "ME_MODIFICATION_REQUESTS": ["媒体资源修改请求数(次)"],
}

PERF_RESULT_PREFIX = "Performance Measurement Results"


def _header(*metric_resource_ids: str) -> list[str]:
    columns = list(BASE_HEADER)
    for metric_resource_id in metric_resource_ids:
        columns.extend(ALIAS_GROUPS[metric_resource_id])
    return columns


def _row(object_key: str, start: str, values: Sequence[str], *, period: str = "15") -> list[str]:
    """构造一行数据；结束时间 = 开始时间 + 周期，仅用于保持真实 CSV 形态。"""
    start_dt = datetime.strptime(start, MEASURED_AT_FMT)
    end_dt = start_dt + timedelta(minutes=int(period))
    return [object_key, start, end_dt.strftime(MEASURED_AT_FMT), period, *values]


def _csv_text(
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    measurement_unit_name: str = MEASUREMENT_UNIT_NAME,
) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([f"设备类型：{NETWORK_ELEMENT_TYPE}"])
    writer.writerow([f"测量单元名称：{measurement_unit_name}"])
    writer.writerow(list(header))
    writer.writerows(rows)
    return buffer.getvalue()


def _write_csv(
    tmp_path: Path,
    name: str,
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    measurement_unit_name: str = MEASUREMENT_UNIT_NAME,
) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        _csv_text(header, rows, measurement_unit_name=measurement_unit_name),
        encoding="utf-8-sig",
    )
    return path


def _scene_files(tmp_path: Path, *names: str) -> dict[str, Path]:
    """把已写入 tmp_path 的 CSV 组装为 相对路径 -> 绝对路径 的任务现场。"""
    return {f"{PERF_RESULT_PREFIX}/{name}": tmp_path / name for name in names}


def _build_generation(tmp_path: Path, csv_files: Mapping[str, Path]) -> tuple[Path, PointGeneration]:
    task_root = tmp_path / "output" / TASK_ID
    generation = build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        measurement_unit_id=MEASUREMENT_UNIT_ID,
        measurement_unit_name=MEASUREMENT_UNIT_NAME,
        csv_files=csv_files,
        alias_groups=ALIAS_GROUPS,
    )
    return task_root, generation


def _write_multi_measurement_unit_sources(tmp_path: Path) -> list[kpi_point_store.PointSource]:
    header = _header("ME_CREATION_REQUESTS")
    call_path = _write_csv(
        tmp_path / "call",
        "metrics.csv",
        header,
        [_row("call-node-a", "2026-11-16 23:00:00", ["11.0"])],
        measurement_unit_name=CALL_MEASUREMENT_UNIT_NAME,
    )
    video_path = _write_csv(
        tmp_path / "video",
        "metrics.csv",
        header,
        [_row("video-node-a", "2026-11-16 23:00:00", ["22.0"])],
        measurement_unit_name=VIDEO_MEASUREMENT_UNIT_NAME,
    )
    return [
        kpi_point_store.PointSource(
            source_file=f"{PERF_RESULT_PREFIX}/call/metrics.csv",
            path=call_path,
            measurement_unit_id=CALL_MEASUREMENT_UNIT_ID,
            measurement_unit_name=CALL_MEASUREMENT_UNIT_NAME,
        ),
        kpi_point_store.PointSource(
            source_file=f"{PERF_RESULT_PREFIX}/video/metrics.csv",
            path=video_path,
            measurement_unit_id=VIDEO_MEASUREMENT_UNIT_ID,
            measurement_unit_name=VIDEO_MEASUREMENT_UNIT_NAME,
        ),
    ]


def _build_multi_measurement_unit_generation(
    task_root: Path,
    point_sources: Sequence[kpi_point_store.PointSource],
) -> PointGeneration:
    return build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        point_sources=point_sources,
        alias_groups=ALIAS_GROUPS,
    )


def _read_points(task_root: Path, generation: PointGeneration, **filters: Any) -> list[dict[str, Any]]:
    return list(iter_generation_points(task_root, generation.generation_id, **filters))


def _stable_point_key(point: dict[str, Any]) -> tuple[Any, ...]:
    """数据模型定义的稳定排序键；None 测量时间排在同分区有效时间之后。"""
    measured_at = point["measured_at"] if point["measured_at"] is not None else datetime.max.replace(tzinfo=UTC)
    return (
        point["data_date"],
        point["object_key"],
        point["period_minutes"] is None,
        point["period_minutes"] or 0,
        measured_at,
        point["source_file"],
        point["line_number"],
        point["column_index"],
    )


def test_load_point_generation_round_trips_validated_manifest(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    _write_csv(tmp_path, "round-trip.csv", header, [_row("pod-a", "2026-11-16 23:00:00", ["42.0"])])
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "round-trip.csv"))

    loaded = kpi_point_store.load_point_generation(task_root, generation.generation_id)

    assert loaded == generation
    assert loaded.files[0].sha256 == generation.files[0].sha256
    assert len(_read_points(task_root, loaded)) == 1


def test_zero_value_points_are_legal_and_not_treated_as_empty(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    _write_csv(tmp_path, "zero-value.csv", header, [_row("pod-a", "2026-11-16 23:00:00", ["0.0"])])
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "zero-value.csv"))

    assert generation.point_count == 1
    points = _read_points(task_root, generation)
    assert len(points) == 1
    point = points[0]
    assert point["metric_resource_id"] == "ME_CREATION_REQUESTS"
    assert point["value"] is not None
    assert point["value"] == 0.0
    assert point["value_raw"] == "0.0"
    assert point["value_status"] == "valid"
    assert point["value_is_finite"] is True


def test_zero_point_metric_yields_legal_empty_generation(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    _write_csv(tmp_path, "no-data.csv", header, [])
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "no-data.csv"))

    # 零点必须生成合法空 generation（files=[]），不得把“没有 generation”当作零点。
    assert generation.point_count == 0
    assert generation.file_count == 0
    assert generation.files == ()
    assert _read_points(task_root, generation) == []


def test_empty_alias_scope_yields_legal_empty_generation(tmp_path: Path) -> None:
    task_root = tmp_path / "output" / TASK_ID
    generation = build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        point_sources=[],
        alias_groups={},
    )

    loaded = kpi_point_store.load_point_generation(task_root, generation.generation_id)
    assert loaded.point_count == 0
    assert loaded.file_count == 0
    assert loaded.byte_count == 0
    assert loaded.files == ()
    assert _read_points(task_root, loaded) == []


def test_single_point_generation(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    _write_csv(tmp_path, "single.csv", header, [_row("pod-a", "2026-11-16 23:00:00", ["88.5"])])
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "single.csv"))

    assert generation.point_count == 1
    assert generation.file_count == 1
    points = _read_points(task_root, generation)
    assert len(points) == 1
    point = points[0]
    assert point["task_id"] == TASK_ID
    assert point["network_element_type"] == NETWORK_ELEMENT_TYPE
    assert point["source_rule_code"] == SOURCE_RULE_CODE
    assert point["rule_version"] == RULE_VERSION
    assert point["measurement_unit_id"] == MEASUREMENT_UNIT_ID
    assert point["metric_resource_id"] == "ME_CREATION_REQUESTS"
    assert point["object_key"] == "pod-a"
    assert point["period_minutes"] == 15
    # 无时区 CSV 时间按 UTC+8 解析：23:00 +08 == 15:00 UTC。
    assert point["measured_at"] == datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
    assert point["measured_at_raw"] == "2026-11-16 23:00:00"
    assert point["time_status"] == "valid"
    assert point["data_date"] == date(2026, 11, 16)
    assert point["value"] == 88.5
    assert point["value_status"] == "valid"
    assert point["value_is_finite"] is True
    assert re.fullmatch(r"[0-9a-f]{64}", point["fingerprint"])
    assert point["source_file"] == f"{PERF_RESULT_PREFIX}/single.csv"
    # 前导 2 行 + 表头 1 行后，首条数据行是 CSV 物理第 4 行（1 基）。
    assert point["line_number"] == 4
    assert len(point["source_rows"]) == 1
    source = point["source_rows"][0]
    assert source["column_name"] == ALIAS_GROUPS["ME_CREATION_REQUESTS"][0]
    assert source["raw_value"] == "88.5"
    assert source["parsed_value"] == 88.5
    assert source["value_status"] == "valid"
    assert source["time_status"] == "valid"


def test_multiple_points_are_preserved_in_stable_order(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    rows = [
        _row("pod-b", "2026-11-17 00:15:00", ["10.0"]),
        _row("pod-a", "2026-11-17 00:00:00", ["20.0"]),
        _row("pod-a", "2026-11-16 23:00:00", ["30.0"]),
    ]
    _write_csv(tmp_path, "multi.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "multi.csv"))

    assert generation.point_count == 3
    points = _read_points(task_root, generation)
    assert len(points) == 3
    assert points == sorted(points, key=_stable_point_key)
    assert [point["value"] for point in points] == [30.0, 20.0, 10.0]


def test_duplicate_measured_at_rows_are_preserved_not_deduped(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    rows = [
        _row("pod-a", "2026-11-16 23:00:00", ["80.0"]),
        _row("pod-a", "2026-11-16 23:00:00", ["85.0"]),
    ]
    _write_csv(tmp_path, "duplicate.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "duplicate.csv"))

    # 点层不去重：同对象/周期/时间的重复事实全部保留，由日聚合层负责均值语义。
    assert generation.point_count == 2
    points = _read_points(task_root, generation)
    assert [point["value"] for point in points] == [80.0, 85.0]
    assert [point["line_number"] for point in points] == [4, 5]
    assert {point["measured_at"] for point in points} == {datetime(2026, 11, 16, 15, 0, tzinfo=UTC)}


def test_multiple_source_files_keep_all_source_evidence(tmp_path: Path) -> None:
    header = _header("ME_CREATION_SUCCESS_RATE")
    _write_csv(
        tmp_path,
        "source-a.csv",
        header,
        [_row("pod-a", "2026-11-16 23:00:00", ["98.5", ""])],
    )
    _write_csv(
        tmp_path,
        "source-b.csv",
        header,
        [_row("pod-a", "2026-11-16 23:00:00", ["", "97.0"])],
    )
    task_root, generation = _build_generation(
        tmp_path,
        _scene_files(tmp_path, "source-a.csv", "source-b.csv"),
    )

    # 来源文件集合来自所有去重前证据：两个文件的点都必须存在，不得只保留第一个文件。
    assert generation.point_count == 2
    points = _read_points(task_root, generation)
    assert {point["source_file"] for point in points} == {
        f"{PERF_RESULT_PREFIX}/source-a.csv",
        f"{PERF_RESULT_PREFIX}/source-b.csv",
    }
    by_source = {point["source_file"]: point for point in points}
    assert by_source[f"{PERF_RESULT_PREFIX}/source-a.csv"]["value"] == 98.5
    assert by_source[f"{PERF_RESULT_PREFIX}/source-b.csv"]["value"] == 97.0
    for point in points:
        assert {row["source_file"] for row in point["source_rows"]} == {point["source_file"]}


def test_one_generation_keeps_sources_from_multiple_measurement_units(tmp_path: Path) -> None:
    point_sources = _write_multi_measurement_unit_sources(tmp_path)
    task_root = tmp_path / "output" / TASK_ID
    generation = _build_multi_measurement_unit_generation(task_root, point_sources)

    assert generation.point_count == 2
    assert generation.file_count == 2
    points = _read_points(task_root, generation)
    assert {point["measurement_unit_id"] for point in points} == {
        CALL_MEASUREMENT_UNIT_ID,
        VIDEO_MEASUREMENT_UNIT_ID,
    }
    by_source = {point["source_file"]: point for point in points}
    call_point = by_source[f"{PERF_RESULT_PREFIX}/call/metrics.csv"]
    video_point = by_source[f"{PERF_RESULT_PREFIX}/video/metrics.csv"]
    assert call_point["measurement_unit_id"] == CALL_MEASUREMENT_UNIT_ID
    assert call_point["value"] == 11.0
    assert video_point["measurement_unit_id"] == VIDEO_MEASUREMENT_UNIT_ID
    assert video_point["value"] == 22.0


def test_manifest_partitions_same_metric_date_by_each_files_measurement_unit(tmp_path: Path) -> None:
    point_sources = _write_multi_measurement_unit_sources(tmp_path)
    task_root = tmp_path / "output" / TASK_ID
    generation = _build_multi_measurement_unit_generation(task_root, point_sources)

    manifest = json.loads((task_root / generation.manifest_path).read_text(encoding="utf-8"))
    files = manifest["files"]
    assert len(files) == 2
    assert {(item["partition"]["metric_resource_id"], item["partition"]["data_date"]) for item in files} == {
        ("ME_CREATION_REQUESTS", "2026-11-16")
    }
    partitions_by_unit = {item["partition"]["measurement_unit_id"]: item["partition"] for item in files}
    assert partitions_by_unit[CALL_MEASUREMENT_UNIT_ID]["measurement_unit_name"] == CALL_MEASUREMENT_UNIT_NAME
    assert partitions_by_unit[VIDEO_MEASUREMENT_UNIT_ID]["measurement_unit_name"] == VIDEO_MEASUREMENT_UNIT_NAME
    assert len({item["file_id"] for item in files}) == 2
    assert len({item["relative_path"] for item in files}) == 2


def test_generation_files_and_points_can_filter_by_measurement_unit(tmp_path: Path) -> None:
    point_sources = _write_multi_measurement_unit_sources(tmp_path)
    task_root = tmp_path / "output" / TASK_ID
    generation = _build_multi_measurement_unit_generation(task_root, point_sources)

    selected = select_generation_files(
        task_root,
        generation.generation_id,
        measurement_unit_id=CALL_MEASUREMENT_UNIT_ID,
    )
    assert len(selected) == 1
    assert selected[0].partition["measurement_unit_id"] == CALL_MEASUREMENT_UNIT_ID

    points = _read_points(task_root, generation, measurement_unit_id=CALL_MEASUREMENT_UNIT_ID)
    assert len(points) == 1
    assert points[0]["measurement_unit_id"] == CALL_MEASUREMENT_UNIT_ID
    assert points[0]["source_file"] == f"{PERF_RESULT_PREFIX}/call/metrics.csv"


def test_multi_measurement_unit_manifest_digest_is_stable_for_source_order(tmp_path: Path) -> None:
    point_sources = _write_multi_measurement_unit_sources(tmp_path)
    first = _build_multi_measurement_unit_generation(
        tmp_path / "first-output" / TASK_ID,
        point_sources,
    )
    second = _build_multi_measurement_unit_generation(
        tmp_path / "second-output" / TASK_ID,
        list(reversed(point_sources)),
    )

    assert first.manifest_digest == second.manifest_digest


def test_multi_alias_first_valid_value_wins_by_header_order(tmp_path: Path) -> None:
    header = _header("ME_CREATION_SUCCESS_RATE")
    rows = [
        # 首列空值 -> 取第二列；两列均有效 -> 取首列（表头顺序）。
        _row("pod-a", "2026-11-16 23:00:00", ["", "95.5"]),
        _row("pod-b", "2026-11-16 23:00:00", ["91.0", "88.0"]),
    ]
    _write_csv(tmp_path, "aliases.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "aliases.csv"))

    assert generation.point_count == 2
    points = {point["object_key"]: point for point in _read_points(task_root, generation)}

    first = points["pod-a"]
    assert first["value"] == 95.5
    assert first["value_raw"] == "95.5"
    assert first["column_index"] == 5  # 表头中第二个别名列的位置
    assert [row["column_name"] for row in first["source_rows"]] == ALIAS_GROUPS["ME_CREATION_SUCCESS_RATE"]
    assert [row["raw_value"] for row in first["source_rows"]] == ["", "95.5"]
    assert [row["value_status"] for row in first["source_rows"]] == ["empty", "valid"]

    second = points["pod-b"]
    assert second["value"] == 91.0
    assert second["value_raw"] == "91.0"
    assert second["column_index"] == 4
    assert [row["raw_value"] for row in second["source_rows"]] == ["91.0", "88.0"]
    assert [row["value_status"] for row in second["source_rows"]] == ["valid", "valid"]


def test_invalid_time_rows_go_to_sentinel_partition(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    rows = [
        _row("pod-a", "2026-11-16 23:00:00", ["88.0"]),
        ["pod-b", "not-a-time", "not-a-time", "15", "77.0"],
    ]
    _write_csv(tmp_path, "invalid-time.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "invalid-time.csv"))

    assert generation.point_count == 2
    sentinel = _read_points(task_root, generation, data_date=SENTINEL_DATE)
    valid = _read_points(task_root, generation, data_date=date(2026, 11, 16))
    assert len(sentinel) == 1
    assert len(valid) == 1
    point = sentinel[0]
    assert point["object_key"] == "pod-b"
    assert point["measured_at"] is None
    assert point["measured_at_raw"] == "not-a-time"
    assert point["time_status"] == "invalid"
    assert point["value_status"] == "invalid_time"
    # 有效数值但时间非法：保留原值与来源。
    assert point["value"] == 77.0
    assert point["data_date"] == SENTINEL_DATE


def test_empty_time_rows_go_to_sentinel_partition_with_empty_status(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    rows = [["pod-c", "", "", "15", "66.0"]]
    _write_csv(tmp_path, "empty-time.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "empty-time.csv"))

    assert generation.point_count == 1
    point = _read_points(task_root, generation, data_date=SENTINEL_DATE)[0]
    assert point["measured_at"] is None
    assert point["time_status"] == "empty"
    assert point["value_status"] == "invalid_time"
    assert point["data_date"] == SENTINEL_DATE


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("NaN", float("nan")),
        ("Infinity", float("inf")),
        ("-Infinity", float("-inf")),
    ],
    ids=["nan", "positive-infinity", "negative-infinity"],
)
def test_non_finite_values_are_marked_and_preserved(tmp_path: Path, raw: str, expected: float) -> None:
    header = _header("ME_CREATION_REQUESTS")
    _write_csv(tmp_path, "non-finite.csv", header, [_row("pod-a", "2026-11-16 23:00:00", [raw])])
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "non-finite.csv"))

    assert generation.point_count == 1
    point = _read_points(task_root, generation)[0]
    assert point["value_raw"] == raw
    assert point["value_status"] == "non_finite"
    assert point["value_is_finite"] is False
    assert point["time_status"] == "valid"
    if math.isnan(expected):
        assert math.isnan(point["value"])
    else:
        assert point["value"] == expected


def test_utc_plus_8_day_boundary_partitions_points(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS")
    rows = [
        _row("pod-a", "2026-11-16 23:59:00", ["1.0"]),  # +08 仍是 11-16
        _row("pod-b", "2026-11-17 00:00:00", ["2.0"]),  # +08 已跨入 11-17
        # 带时区输入按 UTC 规范化：16:00 UTC == +08 次日 00:00，分区为 11-17。
        ["pod-c", "2026-11-16T16:00:00Z", "2026-11-16T16:15:00Z", "15", "3.0"],
    ]
    _write_csv(tmp_path, "day-boundary.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "day-boundary.csv"))

    assert generation.point_count == 3
    points = _read_points(task_root, generation)
    assert {point["data_date"] for point in points} == {date(2026, 11, 16), date(2026, 11, 17)}

    day16 = {point["object_key"]: point for point in _read_points(task_root, generation, data_date=date(2026, 11, 16))}
    day17 = {point["object_key"]: point for point in _read_points(task_root, generation, data_date=date(2026, 11, 17))}
    assert set(day16) == {"pod-a"}
    assert set(day17) == {"pod-b", "pod-c"}
    assert day17["pod-c"]["measured_at"] == datetime(2026, 11, 16, 16, 0, tzinfo=UTC)
    assert day17["pod-c"]["data_date"] == date(2026, 11, 17)

    # 清单文件分区必须覆盖两个自然日。
    manifest = json.loads((task_root / generation.manifest_path).read_text(encoding="utf-8"))
    manifest_dates = {item["partition"]["data_date"] for item in manifest["files"]}
    assert manifest_dates == {date(2026, 11, 16).isoformat(), date(2026, 11, 17).isoformat()}


def test_file_ids_are_unique_across_dates_and_generations(tmp_path: Path) -> None:
    """同一指标跨自然日、跨 generation 的文件 ID 都必须全局唯一。"""

    header = _header("ME_CREATION_REQUESTS")
    rows = [_row("pod-a", f"2026-11-{day:02d} 23:00:00", [str(float(day))]) for day in range(10, 17)]
    _write_csv(tmp_path, "daily.csv", header, rows)
    task_root = tmp_path / "output" / TASK_ID
    csv_files = _scene_files(tmp_path, "daily.csv")

    first = build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        measurement_unit_id=MEASUREMENT_UNIT_ID,
        measurement_unit_name=MEASUREMENT_UNIT_NAME,
        csv_files=csv_files,
        alias_groups=ALIAS_GROUPS,
        generation_id="gen-daily-first",
    )
    second = build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        measurement_unit_id=MEASUREMENT_UNIT_ID,
        measurement_unit_name=MEASUREMENT_UNIT_NAME,
        csv_files=csv_files,
        alias_groups=ALIAS_GROUPS,
        generation_id="gen-daily-second",
    )

    assert first.file_count == second.file_count == 7
    first_ids = {item.file_id for item in first.files}
    second_ids = {item.file_id for item in second.files}
    assert len(first_ids) == 7
    assert len(second_ids) == 7
    assert first_ids.isdisjoint(second_ids)


def test_unicode_object_keys_and_column_names_are_preserved(tmp_path: Path) -> None:
    header = _header("ME_MODIFICATION_REQUESTS")
    _write_csv(
        tmp_path,
        "unicode.csv",
        header,
        [_row("广东-媒体面-节点01", "2026-11-16 23:00:00", ["7.0"])],
    )
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "unicode.csv"))

    assert generation.point_count == 1
    point = _read_points(task_root, generation)[0]
    assert point["object_key"] == "广东-媒体面-节点01"
    assert point["metric_resource_id"] == "ME_MODIFICATION_REQUESTS"
    assert point["source_rows"][0]["column_name"] == "媒体资源修改请求数(次)"


def test_generation_is_repeatable_for_identical_input(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS", "ME_CREATION_SUCCESS_RATE")
    rows = [
        _row("pod-a", "2026-11-16 23:00:00", ["88.0", "98.5", ""]),
        _row("pod-b", "2026-11-17 00:00:00", ["", "95.0", "94.0"]),
    ]
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_csv = _write_csv(first_dir, "repeat.csv", header, rows)
    second_csv = _write_csv(second_dir, "repeat.csv", header, rows)
    first_root, first = _build_generation(first_dir, _scene_files(first_dir, "repeat.csv"))
    second_root, second = _build_generation(second_dir, _scene_files(second_dir, "repeat.csv"))
    first_csv.unlink()
    second_csv.unlink()

    assert first.point_count == second.point_count == 4
    assert first.manifest_digest == second.manifest_digest
    first_points = _read_points(first_root, first)
    second_points = _read_points(second_root, second)
    assert [point["fingerprint"] for point in first_points] == [point["fingerprint"] for point in second_points]
    assert {(point["data_date"], point["object_key"], point["value"]) for point in first_points} == {
        (point["data_date"], point["object_key"], point["value"]) for point in second_points
    }


def test_generation_reuses_identical_input_in_same_task_root(tmp_path: Path) -> None:
    """同一任务现场重复执行相同输入时，必须复用同一 generation 目录。"""
    header = _header("ME_CREATION_REQUESTS")
    _write_csv(tmp_path, "reuse.csv", header, [_row("pod-a", "2026-11-16 23:00:00", ["42.0"])])
    csv_files = _scene_files(tmp_path, "reuse.csv")
    task_root, first = _build_generation(tmp_path, csv_files)

    second = build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        measurement_unit_id=MEASUREMENT_UNIT_ID,
        measurement_unit_name=MEASUREMENT_UNIT_NAME,
        csv_files=csv_files,
        alias_groups=ALIAS_GROUPS,
    )

    assert second.generation_id == first.generation_id
    assert second.manifest_path == first.manifest_path
    assert second.manifest_digest == first.manifest_digest
    assert second.files == first.files
    points_root = task_root / "kpi" / "points"
    assert sorted(path.name for path in points_root.iterdir()) == [first.generation_id]
    assert not any(path.name.startswith(".tmp-") for path in points_root.iterdir())


def test_read_api_filters_points_by_metric_and_date(tmp_path: Path) -> None:
    header = _header("ME_CREATION_REQUESTS", "ME_MODIFICATION_REQUESTS")
    rows = [
        _row("pod-a", "2026-11-16 23:00:00", ["88.0", "7.0"]),
        _row("pod-a", "2026-11-17 00:00:00", ["89.0", "8.0"]),
    ]
    _write_csv(tmp_path, "filter.csv", header, rows)
    task_root, generation = _build_generation(tmp_path, _scene_files(tmp_path, "filter.csv"))

    assert generation.point_count == 4
    creation = _read_points(task_root, generation, metric_resource_id="ME_CREATION_REQUESTS")
    modification = _read_points(task_root, generation, metric_resource_id="ME_MODIFICATION_REQUESTS")
    assert len(creation) == 2
    assert len(modification) == 2
    assert {point["metric_resource_id"] for point in creation} == {"ME_CREATION_REQUESTS"}
    assert {point["metric_resource_id"] for point in modification} == {"ME_MODIFICATION_REQUESTS"}

    day16_creation = _read_points(
        task_root,
        generation,
        metric_resource_id="ME_CREATION_REQUESTS",
        data_date=date(2026, 11, 16),
    )
    assert [point["value"] for point in day16_creation] == [88.0]


def test_evidence_read_filters_measurement_unit_before_reading_files(tmp_path: Path) -> None:
    point_sources = _write_multi_measurement_unit_sources(tmp_path)
    task_root = tmp_path / "output" / TASK_ID
    generation = _build_multi_measurement_unit_generation(task_root, point_sources)

    evidence = read_generation_evidence(
        task_root,
        generation.generation_id,
        measurement_unit_id=CALL_MEASUREMENT_UNIT_ID,
        metric_resource_id="ME_CREATION_REQUESTS",
    )

    assert evidence.stats.selected_files == 1
    assert len(evidence.points) == 1
    assert evidence.points[0]["measurement_unit_id"] == CALL_MEASUREMENT_UNIT_ID
    assert evidence.points[0]["source_file"] == f"{PERF_RESULT_PREFIX}/call/metrics.csv"


def test_point_sources_use_only_their_own_alias_groups(tmp_path: Path) -> None:
    call_path = _write_csv(
        tmp_path / "call",
        "metrics.csv",
        [*BASE_HEADER, "Bar"],
        [_row("call-node-a", "2026-11-16 23:00:00", ["11.0"])],
        measurement_unit_name=CALL_MEASUREMENT_UNIT_NAME,
    )
    video_path = _write_csv(
        tmp_path / "video",
        "metrics.csv",
        [*BASE_HEADER, "Foo"],
        [_row("video-node-a", "2026-11-16 23:00:00", ["22.0"])],
        measurement_unit_name=VIDEO_MEASUREMENT_UNIT_NAME,
    )
    point_sources = [
        kpi_point_store.PointSource(
            source_file=f"{PERF_RESULT_PREFIX}/call/metrics.csv",
            path=call_path,
            measurement_unit_id=CALL_MEASUREMENT_UNIT_ID,
            measurement_unit_name=CALL_MEASUREMENT_UNIT_NAME,
            alias_groups={"ME_CALL_ALIAS": ["Foo"]},
        ),
        kpi_point_store.PointSource(
            source_file=f"{PERF_RESULT_PREFIX}/video/metrics.csv",
            path=video_path,
            measurement_unit_id=VIDEO_MEASUREMENT_UNIT_ID,
            measurement_unit_name=VIDEO_MEASUREMENT_UNIT_NAME,
            alias_groups={"ME_VIDEO_ALIAS": ["Bar"]},
        ),
    ]

    generation = build_point_generation(
        tmp_path / "output" / TASK_ID,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        point_sources=point_sources,
        alias_groups={"ME_CALL_ALIAS": ["Foo"], "ME_VIDEO_ALIAS": ["Bar"]},
    )

    assert generation.point_count == 0
    assert generation.files == ()
