"""KPI 文件发现与状态机的单元测试（FR-006/007/016/023）。"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.kpi.files import (
    FileOutcome,
    discover_files,
    parse_file_name,
)
from app.services.kpi.formats import load_formats

NE_TYPES = frozenset({"UMF", "CSP"})


@dataclass(frozen=True)
class Unit:
    unit_id: str
    unit_code: str
    name_en: str
    enabled: bool = True
    network_element_types: tuple[str, ...] = ("UMF",)


class Matcher:
    """测试用资产匹配器：返回指定单元或无法归入的状态。"""

    def __init__(self, units: list[Unit], ignored_norms: set[str] | None = None) -> None:
        self.units = {unit.name_en.casefold(): unit for unit in units}
        self.ignored_norms = ignored_norms or set()

    def resolve(self, name_norm: str, ne_type: str) -> tuple[str, Unit | None]:
        if name_norm in self.ignored_norms:
            return "ignored_unit", None
        unit = self.units.get(name_norm)
        if unit is None:
            return "pending_candidate", None
        if ne_type not in unit.network_element_types:
            return "unit_out_of_scope", unit
        if not unit.enabled:
            return "unit_disabled", unit
        return "matched", unit


def _csv(
    unit: str | None = "Pod Metric Unit",
    ne_type: str | None = "UMF",
    period: int = 15,
    metrics: str = "CPU Usage(%)",
) -> bytes:
    lines: list[str] = []
    if ne_type:
        lines.append(f"NE Type:{ne_type}")
    if unit is not None:
        lines.append(f'Measurement Unit Name:"{unit}"')
    lines.append(f"Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,{metrics}")
    lines.append(f"pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,{period},Reliable,,70")
    return "\n".join(lines).encode("utf-8")


def _write(root, path: str, content: bytes) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def test_parse_file_name_supports_real_metadata_file_name() -> None:
    parsed = parse_file_name("kpi/ne331_Call_Session_API_Statistics_5_1_202610251728.csv")
    assert parsed is not None
    assert parsed.period_minutes == 5
    assert parsed.fragment == 1
    assert parsed.timestamp == "202610251728"
    assert parsed.unit_hint == "Call Session API Statistics"


def test_discover_selects_fragment_zero_and_period_priority(tmp_path) -> None:
    _write(tmp_path, "kpi/pod_15_0_202612140900.csv", _csv())
    _write(tmp_path, "kpi/pod_5_0_202612140900.csv", _csv(period=5))
    _write(tmp_path, "kpi/pod_30_0_202612140900.csv", _csv(period=30))
    _write(tmp_path, "kpi/pod_1440_0_202612140900.csv", _csv(period=1440))
    _write(tmp_path, "kpi/pod_15_1_202612140900.csv", _csv())
    _write(tmp_path, "kpi/pod_60_0_202612140900.csv", _csv(period=60))
    formats = load_formats(None, NE_TYPES)
    result = discover_files(
        data_dir=tmp_path,
        paths=[
            "kpi/pod_15_0_202612140900.csv",
            "kpi/pod_5_0_202612140900.csv",
            "kpi/pod_30_0_202612140900.csv",
            "kpi/pod_1440_0_202612140900.csv",
            "kpi/pod_15_1_202612140900.csv",
            "kpi/pod_60_0_202612140900.csv",
        ],
        ne_type="UMF",
        formats=formats.resolve("UMF"),
        matcher=Matcher([Unit("u1", "pod_metric_unit", "Pod Metric Unit")]),
    )
    assert result.selected_periods == {"pod metric unit": 15}
    by_path = {item.path: item for item in result.files}
    assert by_path["kpi/pod_15_0_202612140900.csv"].outcome is FileOutcome.MATCHED
    assert by_path["kpi/pod_15_0_202612140900.csv"].excluded_reason is None
    assert by_path["kpi/pod_5_0_202612140900.csv"].excluded_reason == "other_period"
    assert by_path["kpi/pod_15_1_202612140900.csv"].excluded_reason == "other_fragment"
    assert by_path["kpi/pod_60_0_202612140900.csv"].excluded_reason == "other_period"


def test_discover_groups_quote_and_whitespace_names(tmp_path) -> None:
    _write(tmp_path, "kpi/a_15_0_202612140900.csv", _csv(' "Pod Metric Unit" '))
    _write(tmp_path, "kpi/b_15_0_202612140900.csv", _csv("Pod   Metric Unit"))
    formats = load_formats(None, NE_TYPES)
    result = discover_files(
        data_dir=tmp_path,
        paths=["kpi/a_15_0_202612140900.csv", "kpi/b_15_0_202612140900.csv"],
        ne_type="UMF",
        formats=formats.resolve("UMF"),
        matcher=Matcher([]),
    )
    assert result.candidates == ["Pod Metric Unit"]


def test_ne_type_mismatch_has_highest_priority(tmp_path) -> None:
    path = "kpi/pod_15_0_202612140900.csv"
    _write(tmp_path, path, _csv(ne_type="CSP"))
    formats = load_formats(None, NE_TYPES)
    result = discover_files(
        data_dir=tmp_path,
        paths=[path],
        ne_type="UMF",
        formats=formats.resolve("UMF"),
        matcher=Matcher([Unit("u1", "pod_metric_unit", "Pod Metric Unit")]),
    )
    assert result.files[0].outcome is FileOutcome.NE_TYPE_MISMATCH
    assert result.files[0].excluded_reason is None
    assert result.candidates == []


def test_filename_fallback_when_metadata_missing(tmp_path) -> None:
    path = "kpi/ne331_Pod_Metric_Unit_15_0_202612140900.csv"
    _write(
        tmp_path,
        path,
        b"Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n"
        b"pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,70",
    )
    formats = load_formats(None, NE_TYPES)
    result = discover_files(
        data_dir=tmp_path,
        paths=[path],
        ne_type="UMF",
        formats=formats.resolve("UMF"),
        matcher=Matcher([]),
    )
    assert result.files[0].outcome is FileOutcome.PENDING_CANDIDATE
    assert result.candidates == ["Pod Metric Unit"]


def test_format_error_and_unrecognized_do_not_stop_task(tmp_path) -> None:
    missing_period = "kpi/no_period_15_0_202612140900.csv"
    unrecognized = "kpi/unknown.txt"
    _write(tmp_path, missing_period, b'NE Type:UMF\nMeasurement Unit Name:"Pod Metric Unit"\nPod Name,Value\npod-a,70')
    _write(tmp_path, unrecognized, b"not a kpi csv")
    formats = load_formats(None, NE_TYPES)
    result = discover_files(
        data_dir=tmp_path,
        paths=[missing_period, unrecognized],
        ne_type="UMF",
        formats=formats.resolve("UMF"),
        matcher=Matcher([]),
    )
    by_path = {item.path: item for item in result.files}
    assert by_path[missing_period].outcome is FileOutcome.FORMAT_ERROR
    assert by_path[unrecognized].outcome is FileOutcome.UNRECOGNIZED
