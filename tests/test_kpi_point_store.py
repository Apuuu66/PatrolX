"""KPI 点文件完整性校验与按需读取预算边界。"""

from __future__ import annotations

import csv
import io
from dataclasses import replace
from pathlib import Path

import pytest

import app.services.kpi_point_store as kpi_point_store
from app.services.kpi_point_store import (
    KpiPointStoreError,
    PointGeneration,
    build_point_generation,
    read_generation_evidence,
    validate_point_file,
)

TASK_ID = "task-kpi-point-store-boundaries"
NETWORK_ELEMENT_TYPE = "UMF"
SOURCE_RULE_CODE = "kpi.measurement_units"
RULE_VERSION = "1.0.0"
MEASUREMENT_UNIT_ID = "MU_BOUNDARY"
MEASUREMENT_UNIT_NAME = "边界测试测量单元"
METRIC_RESOURCE_ID = "ME_BOUNDARY"
ALIAS_GROUPS = {METRIC_RESOURCE_ID: ["boundary_metric"]}


def _write_csv(tmp_path: Path, *, objects: int = 1, row_group_size: int = 32_768) -> tuple[Path, PointGeneration]:
    source = tmp_path / "boundary.csv"
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([f"设备类型：{NETWORK_ELEMENT_TYPE}"])
    writer.writerow([f"测量单元名称：{MEASUREMENT_UNIT_NAME}"])
    writer.writerow(["container", "测量开始时间", "测量结束时间", "周期(分钟)", "boundary_metric"])
    for index in range(objects):
        writer.writerow(
            [
                f"object-{index:03d}",
                "2026-11-17 08:00:00",
                "2026-11-17 08:15:00",
                "15",
                str(index + 1),
            ]
        )
    source.write_text(buffer.getvalue(), encoding="utf-8-sig")
    task_root = tmp_path / "output" / TASK_ID
    generation = build_point_generation(
        task_root,
        task_id=TASK_ID,
        network_element_type=NETWORK_ELEMENT_TYPE,
        source_rule_code=SOURCE_RULE_CODE,
        rule_version=RULE_VERSION,
        measurement_unit_id=MEASUREMENT_UNIT_ID,
        measurement_unit_name=MEASUREMENT_UNIT_NAME,
        csv_files={"Performance Measurement Results/boundary.csv": source},
        alias_groups=ALIAS_GROUPS,
        row_group_size=row_group_size,
    )
    return task_root, generation


def test_validate_point_file_rejects_truncated_parquet(tmp_path: Path) -> None:
    task_root, generation = _write_csv(tmp_path)
    point_file = generation.files[0]
    path = task_root / point_file.relative_path
    path.write_bytes(path.read_bytes()[:10])

    with pytest.raises(KpiPointStoreError) as caught:
        validate_point_file(task_root, point_file)

    assert caught.value.reason == "file_corrupt"
    assert caught.value.retryable is False


@pytest.mark.parametrize(
    ("field_name", "changed_field"),
    [
        ("sha256", "0" * 64),
        ("byte_count", -1),
        ("row_count", 2),
        ("row_group_count", 2),
        ("data_date", "2026-11-18"),
    ],
    ids=["hash", "byte-count", "row-count", "row-group-count", "partition"],
)
def test_validate_point_file_rejects_manifest_mismatch(
    tmp_path: Path,
    field_name: str,
    changed_field: object,
) -> None:
    task_root, generation = _write_csv(tmp_path)
    point_file = generation.files[0]
    if field_name == "data_date":
        corrupted = replace(point_file, partition={**point_file.partition, "data_date": str(changed_field)})
    else:
        corrupted = replace(point_file, **{field_name: changed_field})

    with pytest.raises(KpiPointStoreError) as caught:
        validate_point_file(task_root, corrupted)

    assert caught.value.reason == "file_corrupt"
    assert caught.value.retryable is False


def test_evidence_read_enforces_110_percent_scan_budget(tmp_path: Path) -> None:
    task_root, generation = _write_csv(tmp_path, objects=12, row_group_size=4)

    unbudgeted = read_generation_evidence(
        task_root,
        generation.generation_id,
        metric_resource_id=METRIC_RESOURCE_ID,
        object_key="object-000",
        enforce_budget=False,
    )
    assert unbudgeted.stats.selected_files == 1
    assert unbudgeted.stats.selected_row_groups == 1
    assert unbudgeted.stats.required_rows == 1
    assert unbudgeted.stats.scanned_rows == 4
    assert unbudgeted.stats.scan_ratio == pytest.approx(4.0)
    assert unbudgeted.stats.within_budget is False

    with pytest.raises(KpiPointStoreError) as caught:
        read_generation_evidence(
            task_root,
            generation.generation_id,
            metric_resource_id=METRIC_RESOURCE_ID,
            object_key="object-000",
        )

    assert caught.value.code == "kpi_evidence_read_budget_exceeded"
    assert caught.value.reason == "read_failed"
    assert caught.value.retryable is True
    assert caught.value.detail == {"scanned_rows": 4, "required_rows": 1}


def test_generation_does_not_renormalize_already_normalized_points(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """分片和最终落盘只能复用规范化结果，避免对每个点重复构建指纹。"""
    calls = 0
    normalize = kpi_point_store.normalize_kpi_point

    def record_normalize(point: dict[str, object]) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return normalize(point)

    monkeypatch.setattr(kpi_point_store, "normalize_kpi_point", record_normalize)

    task_root, generation = _write_csv(tmp_path, objects=3)

    assert generation.point_count == 3
    assert len(list(kpi_point_store.iter_generation_points(task_root, generation.generation_id))) == 3
    assert calls == 3
