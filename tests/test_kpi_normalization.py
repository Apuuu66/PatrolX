"""名称与列名归一化、建议编码的单元测试。"""

import pytest

from app.services.kpi.normalization import (
    normalize_column_name,
    normalize_name,
    suggest_unit_code,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Pod Metric Unit", "pod metric unit"),
        ('  "Pod Metric Unit"  ', "pod metric unit"),
        ("“Pod Metric Unit”", "pod metric unit"),
        ("‘Pod Metric Unit’", "pod metric unit"),
        ("Ｐｏｄ　Ｍｅｔｒｉｃ　Ｕｎｉｔ", "pod metric unit"),
        ("Pod   Metric\tUnit", "pod metric unit"),
        ("POD METRIC UNIT", "pod metric unit"),
        ("呼叫会话", "呼叫会话"),
        ("呼叫  会话", "呼叫 会话"),
        ("Pod『Metric』Unit", "pod『metric』unit"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_name(raw: str, expected: str) -> None:
    assert normalize_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CPU Usage(%)", "cpuusage"),
        ("CPU Usage（%）", "cpuusage"),
        ("Call Success Rate(%)", "callsuccessrate"),
        ("Call  Success-Rate", "callsuccessrate"),
        ("Failed Call Requests(times)", "failedcallrequests"),
        ("呼叫成功率(%)", "呼叫成功率"),
        ("", ""),
    ],
)
def test_normalize_column_name(raw: str, expected: str) -> None:
    assert normalize_column_name(raw) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Call Session", "call_session"),
        ("Call_Session", "call_session"),
        ("Media-Resource 2", "media_resource_2"),
        ("---", "unit"),
        ("1A bc", "u_1a_bc"),
        ("UPPER CASE", "upper_case"),
    ],
)
def test_suggest_unit_code(name: str, expected: str) -> None:
    assert suggest_unit_code(name) == expected


def test_suggest_unit_code_avoids_conflicts() -> None:
    first = suggest_unit_code("Call Session")
    second = suggest_unit_code("Call Session", existing={first})
    third = suggest_unit_code("Call Session", existing={first, second})
    assert [first, second, third] == ["call_session", "call_session_2", "call_session_3"]


def test_suggest_unit_code_truncates() -> None:
    long_name = "x" * 200
    code = suggest_unit_code(long_name)
    assert len(code) <= 64
    assert suggest_unit_code(long_name, existing={code}).startswith("x" * 50)
