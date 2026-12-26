"""KPI 代表性样例包看护：既有样例只增不减，生成必须固定时间戳且幂等。"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from tests.fixtures.make_real_package import (
    build_kpi_046_unit_base_fixture,
    build_kpi_047_fixture,
    build_kpi_daily_health_fixture,
    build_kpi_v6_log_supplement_fixture,
    build_kpi_v6_workbench_fixture,
    build_kpi_v7_fixture,
    build_kpi_v8_boundary_fixture,
    build_real_package,
)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_idempotent(builder) -> Path:
    directory = Path()
    first = builder(directory)
    second = builder(directory)
    assert first == second
    assert _digest(first) == _digest(second)
    return first


def test_kpi_046_unit_base_fixture_is_idempotent_and_has_fixed_timestamp() -> None:
    """046 英文包必须覆盖候选、周期、格式错误与网元不匹配边界。"""
    package = _assert_idempotent(build_kpi_046_unit_base_fixture)
    assert package.name == "KPI_046_Unit_Base_UMF_20261214.zip"
    with zipfile.ZipFile(package) as archive:
        assert archive.namelist()
        assert all(info.date_time == (2026, 12, 14, 9, 0, 0) for info in archive.infolist())


def test_kpi_046_chinese_placeholder_fixture_is_idempotent() -> None:
    """中文表头路径保留固定占位包，英文仍是当前正确解析路径。"""
    package = _assert_idempotent(lambda directory: build_kpi_046_unit_base_fixture(directory, zh=True))
    assert package.name == "KPI_046_Unit_Base_UMF_zh_20261214.zip"
    with zipfile.ZipFile(package) as archive:
        assert archive.namelist()
        assert all(info.date_time == (2026, 12, 14, 9, 0, 0) for info in archive.infolist())


def test_existing_representative_packages_still_generate_idempotently() -> None:
    """既有样例包只增不减，重复生成不改变字节。"""
    for builder in (
        build_real_package,
        build_kpi_daily_health_fixture,
        build_kpi_v7_fixture,
        lambda directory: build_kpi_v6_workbench_fixture(directory, network_element_type="UMF"),
        lambda directory: build_kpi_v6_workbench_fixture(directory, network_element_type="CSP"),
        build_kpi_v6_log_supplement_fixture,
        build_kpi_v8_boundary_fixture,
        build_kpi_047_fixture,
    ):
        assert _assert_idempotent(builder).is_file()
