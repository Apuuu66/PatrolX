"""表头与元数据对照配置加载与校验的单元测试（FR-020~022）。"""

from pathlib import Path

import pytest

from app.services.kpi.formats import KpiFormatError, ResolvedFormatSpec, load_formats

NE_TYPES = {"UMF", "CSP", "GENERIC"}


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "kpi_formats.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_config_rejected(tmp_path: Path) -> None:
    with pytest.raises(KpiFormatError) as excinfo:
        load_formats(tmp_path / "missing.yaml", NE_TYPES)
    assert "missing.yaml" in str(excinfo.value)


def test_load_shipped_default_config() -> None:
    bundle = load_formats(None, NE_TYPES)
    spec = bundle.resolve("UMF")
    assert isinstance(spec, ResolvedFormatSpec)
    assert spec.file_format == "wide"
    assert spec.period_keys
    assert "period" in spec.period_keys
    assert spec.is_time_column("StarTime")
    assert spec.is_time_column("EndTime")
    assert spec.is_quality_column("Reliability")
    assert spec.is_quality_column("Cause")
    assert spec.matches_unit_name_line('Measurement Unit Name:"Pod Metric Unit"')


def test_profile_override_merges(tmp_path: Path) -> None:
    text = """
version: 1
defaults:
  file_format: wide
  measurement_unit_name_lines:
    en: ["Measurement Unit Name"]
    zh: []
  ne_type_lines:
    en: ["NE Type"]
    zh: []
  period_columns:
    en: ["Period(Minute)"]
    zh: []
  time_columns:
    en: ["StarTime", "EndTime"]
    zh: []
  quality_columns:
    en: ["Reliability"]
    zh: []
profiles:
  UMF:
    file_format: wide
    measurement_unit_name_lines:
      en: ["Measurement Unit Name"]
      zh: ["测量单元名称"]
    ne_type_lines:
      en: ["NE Type"]
      zh: ["网元类型"]
    period_columns:
      en: ["Period(Minute)"]
      zh: ["周期(分钟)"]
    time_columns:
      en: ["StarTime", "EndTime"]
      zh: []
    quality_columns:
      en: ["Reliability"]
      zh: ["可靠性"]
"""
    path = _write(tmp_path, text)
    bundle = load_formats(path, NE_TYPES)
    umf = bundle.resolve("UMF")
    assert umf.matches_period_column("Period(Minute)")
    assert umf.matches_period_column("周期(分钟)")
    assert umf.is_quality_column("可靠性")
    # 未覆盖的网元类型仍使用 defaults。
    csp = bundle.resolve("CSP")
    assert not csp.matches_period_column("周期(分钟)")


def test_unknown_profile_rejected(tmp_path: Path) -> None:
    text = """
version: 1
defaults:
  file_format: wide
  measurement_unit_name_lines: {en: ["Measurement Unit Name"], zh: []}
  ne_type_lines: {en: ["NE Type"], zh: []}
  period_columns: {en: ["Period(Minute)"], zh: []}
  time_columns: {en: ["StarTime", "EndTime"], zh: []}
  quality_columns: {en: ["Reliability"], zh: []}
profiles:
  XXX:
    file_format: wide
    measurement_unit_name_lines: {en: ["Measurement Unit Name"], zh: []}
    ne_type_lines: {en: ["NE Type"], zh: []}
    period_columns: {en: ["Period(Minute)"], zh: []}
    time_columns: {en: ["StarTime", "EndTime"], zh: []}
    quality_columns: {en: ["Reliability"], zh: []}
"""
    path = _write(tmp_path, text)
    with pytest.raises(KpiFormatError) as excinfo:
        load_formats(path, NE_TYPES)
    assert "XXX" in str(excinfo.value)


def test_unknown_field_rejected(tmp_path: Path) -> None:
    text = """
version: 1
defaults:
  file_format: wide
  unknown_field: true
  measurement_unit_name_lines: {en: ["Measurement Unit Name"], zh: []}
  ne_type_lines: {en: ["NE Type"], zh: []}
  period_columns: {en: ["Period(Minute)"], zh: []}
  time_columns: {en: ["StarTime", "EndTime"], zh: []}
  quality_columns: {en: ["Reliability"], zh: []}
profiles: {}
"""
    path = _write(tmp_path, text)
    with pytest.raises(KpiFormatError) as excinfo:
        load_formats(path, NE_TYPES)
    assert "unknown_field" in str(excinfo.value)


def test_long_format_rejected(tmp_path: Path) -> None:
    text = """
version: 1
defaults:
  file_format: long
  measurement_unit_name_lines: {en: ["Measurement Unit Name"], zh: []}
  ne_type_lines: {en: ["NE Type"], zh: []}
  period_columns: {en: ["Period(Minute)"], zh: []}
  time_columns: {en: ["StarTime", "EndTime"], zh: []}
  quality_columns: {en: ["Reliability"], zh: []}
profiles: {}
"""
    path = _write(tmp_path, text)
    with pytest.raises(KpiFormatError) as excinfo:
        load_formats(path, NE_TYPES)
    assert "long" in str(excinfo.value)


def test_empty_period_columns_rejected(tmp_path: Path) -> None:
    text = """
version: 1
defaults:
  file_format: wide
  measurement_unit_name_lines: {en: ["Measurement Unit Name"], zh: []}
  ne_type_lines: {en: ["NE Type"], zh: []}
  period_columns: {en: [], zh: []}
  time_columns: {en: ["StarTime", "EndTime"], zh: []}
  quality_columns: {en: ["Reliability"], zh: []}
profiles: {}
"""
    path = _write(tmp_path, text)
    with pytest.raises(KpiFormatError) as excinfo:
        load_formats(path, NE_TYPES)
    assert "period_columns" in str(excinfo.value)


def test_cache_reloads_on_content_change(tmp_path: Path) -> None:
    text = """
version: 1
defaults:
  file_format: wide
  measurement_unit_name_lines: {en: ["Measurement Unit Name"], zh: []}
  ne_type_lines: {en: ["NE Type"], zh: []}
  period_columns: {en: ["Period(Minute)"], zh: []}
  time_columns: {en: ["StarTime", "EndTime"], zh: []}
  quality_columns: {en: ["Reliability"], zh: []}
profiles: {}
"""
    path = _write(tmp_path, text)
    first = load_formats(path, NE_TYPES).resolve("UMF")
    assert not first.is_quality_column("可靠性")
    path.write_text(
        text.replace(
            'quality_columns: {en: ["Reliability"], zh: []}', 'quality_columns: {en: ["Reliability"], zh: ["可靠性"]}'
        ),
        encoding="utf-8",
    )
    second = load_formats(path, NE_TYPES).resolve("UMF")
    assert second.is_quality_column("可靠性")
