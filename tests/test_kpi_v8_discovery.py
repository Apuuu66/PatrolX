"""KPI v8 任务发现服务单元测试。"""

from __future__ import annotations

from pathlib import Path

from app.services.kpi_v8.discovery import (
    AliasInput,
    DiscoveryMetricResourceInput,
    DiscoveryUnitInput,
    discover_task,
)


def _unit(
    unit_id: str = "MU_POD_METRIC_UNIT",
    name_en: str = "Pod Metric Unit",
    fragments: tuple[str, ...] = ("pod_metric_unit",),
    enabled: bool = True,
) -> DiscoveryUnitInput:
    return DiscoveryUnitInput(
        unit_id=unit_id,
        code=name_en.lower().replace(" ", "_"),
        name_zh=f"{name_en} 中文",
        name_en=name_en,
        fragments=fragments,
        enabled=enabled,
    )


def _file(path: str, content: str | bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


def _header(
    unit: str = "Pod Metric Unit", dimensions: str = "Namespace,Pod Name", metrics: str = "CPU Usage(%)"
) -> str:
    return f"{unit},{dimensions},StarTime,EndTime,Period(Minute),Reliability,Cause,{metrics}"


def _rows(unit: str = "Pod Metric Unit", dimensions: str = "ns-a,pod-a", metrics: str = "88.40") -> str:
    return f"{unit},{dimensions},2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,{metrics}"


def test_discovers_unit_by_word_boundary_fragment(tmp_path: Path) -> None:
    _file(tmp_path / "pod_metric_unit_15_0_202612030000.csv", f"{_header()}\n{_rows()}\n")
    _file(tmp_path / "collector_pod_metric_unit_15_0_202612030000.csv", f"{_header()}\n{_rows()}\n")
    _file(tmp_path / "pod_metric_unit_export_15_0_202612030000.csv", f"{_header()}\n{_rows()}\n")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])

    files = {item.path: item.status for item in result.files}
    assert files["pod_metric_unit_15_0_202612030000.csv"] == "matched"
    assert files["collector_pod_metric_unit_15_0_202612030000.csv"] == "unrecognized_unit"
    assert files["pod_metric_unit_export_15_0_202612030000.csv"] == "unrecognized_unit"
    assert result.units["MU_POD_METRIC_UNIT"].candidate_files == ("pod_metric_unit_15_0_202612030000.csv",)


def test_discovers_unit_after_device_prefix(tmp_path: Path) -> None:
    """真实导出文件常带设备前缀；下划线分词边界必须继续命中单元片段。"""
    _file(tmp_path / "KPI/ne331_Pod_Metric_Unit_5_0_202610251728.csv", f"{_header()}\n{_rows()}\n")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])

    assert result.files[0].status == "matched"
    assert result.units["MU_POD_METRIC_UNIT"].candidate_files == ("KPI/ne331_Pod_Metric_Unit_5_0_202610251728.csv",)


def test_ignores_non_kpi_structure_without_pending(tmp_path: Path) -> None:
    _file(tmp_path / "KPI/README.csv", "name,value\nCPU,CPU Usage\n")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])

    assert result.files[0].status == "ignored_non_kpi"
    assert result.files[0].reason == "non_kpi_structure"
    assert result.pending == ()


def test_unrecognized_kpi_file_enters_pending(tmp_path: Path) -> None:
    _file(tmp_path / "unknown_unit_15_0_202612030000.csv", f"{_header('Unknown Unit')}\n{_rows('Unknown Unit')}\n")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])

    assert result.files[0].status == "unrecognized_unit"
    assert result.pending[0].kind == "unrecognized_unit"
    assert result.pending[0].path == "unknown_unit_15_0_202612030000.csv"


def test_cross_checks_csv_unit_name(tmp_path: Path) -> None:
    _file(
        tmp_path / "pod_metric_unit_15_0_202612030000.csv",
        f"测量单元名称：Wrong Unit\n{_header('Wrong Unit')}\n{_rows('Wrong Unit')}\n",
    )
    _file(
        tmp_path / "pod_metric_unit_30_0_202612030000.csv",
        f"Measurement Unit Name: Pod Metric Unit\n{_header()}\n{_rows()}\n",
    )
    _file(
        tmp_path / "no_unit_name_15_0_202612030000.csv",
        "Namespace,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Usage(%)\n",
    )

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    by_path = {item.path: item for item in result.files}

    assert by_path["pod_metric_unit_15_0_202612030000.csv"].status == "unit_name_conflict"
    assert by_path["pod_metric_unit_30_0_202612030000.csv"].csv_unit_name == "Pod Metric Unit"
    assert by_path["no_unit_name_15_0_202612030000.csv"].csv_unit_name_present is False
    assert result.units["MU_POD_METRIC_UNIT"].status == "unit_name_conflict"
    assert any(item.kind == "unit_name_conflict" for item in result.pending)


def test_ambiguous_fragment_does_not_guess_unit(tmp_path: Path) -> None:
    _file(tmp_path / "pod_metric_unit_15_0_202612030000.csv", f"{_header()}\n{_rows()}\n")

    result = discover_task(
        root=tmp_path,
        task_id="task-1",
        units=[
            _unit("MU_A"),
            _unit("MU_B", name_en="Another Pod Metric Unit", fragments=("pod_metric_unit",)),
        ],
    )

    assert result.files[0].status == "fragment_ambiguity"
    assert result.pending[0].kind == "fragment_ambiguity"
    assert set(result.pending[0].unit_ids) == {"MU_A", "MU_B"}


def test_builds_header_union_and_marks_out_of_evaluated_period(tmp_path: Path) -> None:
    _file(
        tmp_path / "pod_metric_unit_15_0_202612030000.csv",
        f"{_header(metrics='CPU Usage(%),Physical Memory Usage(%)')}\n{_rows(metrics='88.40,72.10')}\n",
    )
    _file(
        tmp_path / "pod_metric_unit_60_0_202612030000.csv",
        f"{_header(dimensions='Pod Name,Node Name', metrics='CPU Usage(%),Session Count')}\n"
        f"{_rows(dimensions='pod-a,node-a', metrics='92.70,123')}\n",
    )

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]
    columns = {item.source_column_key: item for item in unit.columns}

    assert set(columns) == {"cpu_usage", "physical_memory_usage", "session_count"}
    assert unit.evaluated_period == "15m"
    assert not unit.evaluated_period_degraded
    assert columns["cpu_usage"].data_status == "with_data"
    assert columns["session_count"].data_status == "out_of_evaluated_period"
    assert columns["cpu_usage"].source_files == (
        "pod_metric_unit_15_0_202612030000.csv",
        "pod_metric_unit_60_0_202612030000.csv",
    )


def test_reports_duplicate_and_normalized_collision_columns(tmp_path: Path) -> None:
    header = f"{_header(metrics='CPU Usage(%),CPU Usage(%),CPU Usage（%）')}"
    _file(tmp_path / "pod_metric_unit_15_0_202612030000.csv", f"{header}\n{_rows(metrics='80.00,81.00,82.00')}\n")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]

    assert unit.status == "format_error"
    assert [item.code for item in unit.column_conflicts] == ["duplicate_column", "semantic_key_collision"]
    assert unit.columns == ()
    assert result.pending[0].kind == "format_error"


def test_matches_metric_resources_in_priority_order(tmp_path: Path) -> None:
    _file(
        tmp_path / "pod_metric_unit_15_0_202612030000.csv",
        f"{_header(metrics='CPU Usage(%),CPU使用率,Unknown Metric')}\n{_rows(metrics='70,71,72')}\n",
    )
    resources = [
        DiscoveryMetricResourceInput(
            resource_id="ME_211",
            name_zh="CPU使用率",
            name_en="CPU Usage(%)",
            semantic_key="cpu_usage",
            uom_code="%",
        ),
        DiscoveryMetricResourceInput(
            resource_id="ME_212",
            name_zh="Other CPU Usage",
            name_en="Other CPU Usage",
            semantic_key="other_cpu_usage",
        ),
    ]
    aliases = [AliasInput(metric_resource_id="ME_212", normalized_alias="cpu_usage")]

    result = discover_task(
        root=tmp_path,
        task_id="task-1",
        units=[_unit()],
        metric_resources=resources,
        aliases=aliases,
    )
    columns = {item.source_column_key: item for item in result.units["MU_POD_METRIC_UNIT"].columns}

    assert columns["cpu_usage"].match_state == "conflict"
    assert columns["cpu_usage"].candidate_metric_resource_ids == ("ME_211", "ME_212")
    assert columns["unknown_metric"].match_state == "discovered"
    assert columns["unknown_metric"].display_only is True
    assert any(item.kind == "metric_conflict" and item.detail == "cpu_usage" for item in result.pending)
    assert any(item.kind == "discovered_metric" and item.detail == "unknown_metric" for item in result.pending)


def test_requires_reliability_and_discovers_objects(tmp_path: Path) -> None:
    _file(
        tmp_path / "pod_metric_unit_15_0_202612030000.csv",
        "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),CPU Usage(%)\n"
        "Pod Metric Unit,pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,88.40\n"
        "Pod Metric Unit,pod-b,2026-12-03 09:00:00,2026-12-03 09:15:00,15,89.40\n"
        "Pod Metric Unit,pod-c,2026-12-03 09:00:00,2026-12-03 09:15:00,15,90.40\n",
    )

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]
    assert unit.status == "format_error"
    assert "reliability_column_missing" in [item.code for item in unit.errors]
    assert unit.objects == ()
    assert unit.quality.total_rows == 3
    assert unit.quality.reliable_rows == 0


def test_discovers_objects_quality_and_empty_dimension_identity(tmp_path: Path) -> None:
    _file(
        tmp_path / "pod_metric_unit_15_0_202612030000.csv",
        f"{_header(dimensions='Namespace,Pod Name', metrics='CPU Usage(%),Physical Memory Usage(%)')}\n"
        f"{_rows(dimensions='ns-a,', metrics='88.40,72.10')}\n"
        f"{_rows(dimensions='ns-a,pod-a', metrics=',72.20')}\n"
        f"{_rows(dimensions='ns-a,pod-b', metrics='90.00,73.00')}\n"
        + _rows(dimensions="ns-a,pod-c", metrics="91.00,74.00").replace("Reliable", "Unreliable")
        + "\n",
    )

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]
    objects = {item.object_key: item for item in unit.objects}
    columns = {item.source_column_key: item for item in unit.columns}

    assert unit.evaluated_period == "15m"
    assert len(objects) == 4
    assert any(item.missing_dimensions == ("pod_name",) for item in objects.values())
    assert columns["cpu_usage"].data_status == "partial_data"
    assert columns["physical_memory_usage"].data_status == "with_data"
    assert unit.quality == unit.quality.__class__(total_rows=4, reliable_rows=3, invalid_rows=1, missing_rows=0)


def test_decodes_gb18030_and_fullwidth_metadata(tmp_path: Path) -> None:
    content = (
        "测量单元名称：Pod Metric Unit\n"
        "测量单元名称,服务名,测量开始时间,测量结束时间,周期(分钟),可靠性,原因,CPU最大使用率(%)\n"
        "Pod Metric Unit,gdk-pod,2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,68.00\n"
    ).encode("gb18030")
    _file(tmp_path / "pod_metric_unit_15_0_202612030000.csv", content)

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    record = result.files[0]
    unit = result.units["MU_POD_METRIC_UNIT"]

    assert record.encoding == "gb18030"
    assert record.encoding_fallback is True
    assert record.csv_unit_name == "Pod Metric Unit"
    assert "cpu最大使用率" in {item.source_column_key for item in unit.columns}


def test_degrades_when_only_1440m_exists(tmp_path: Path) -> None:
    _file(tmp_path / "pod_metric_unit_1440_0_202612030000.csv", f"{_header()}\n{_rows(metrics='78.00')}\n")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]

    assert unit.evaluated_period == "1440m"
    assert unit.evaluated_period_degraded is True
    assert unit.columns[0].data_status == "with_data"


def test_single_invalid_file_does_not_stop_valid_file(tmp_path: Path) -> None:
    _file(tmp_path / "pod_metric_unit_15_0_202612030000.csv", f"{_header()}\n{_rows()}\n")
    (tmp_path / "pod_metric_unit_30_0_202612030000.csv").write_bytes(b"\xff\xfe\x00invalid")

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]

    assert unit.columns[0].data_status == "with_data"
    assert result.files[1].status == "format_error"
    assert result.files[1].reason == "invalid_csv_encoding"


def test_representative_boundary_fixture_discovery(tmp_path: Path) -> None:
    """使用既有代表性边界包验证片段、编码、周期降级和忽略行为。"""
    import zipfile

    from tests.fixtures.make_real_package import (
        KPI_V8_BOUNDARY_PERF_MEMBER,
        build_kpi_v8_boundary_fixture,
    )

    package_root = tmp_path / "package"
    extracted_root = tmp_path / "extracted"
    package_path = build_kpi_v8_boundary_fixture(package_root)
    with zipfile.ZipFile(package_path) as archive:
        archive.extractall(package_root)
    with zipfile.ZipFile(package_root / KPI_V8_BOUNDARY_PERF_MEMBER) as archive:
        archive.extractall(extracted_root)

    result = discover_task(
        root=extracted_root,
        task_id="fixture-v8-boundary",
        units=[
            _unit(),
            DiscoveryUnitInput(
                unit_id="MU_GBK_UNIT",
                code="gbk_unit",
                name_zh="GBK 测量单元",
                name_en="Pod Metric Unit",
                fragments=("gbk_unit",),
            ),
            DiscoveryUnitInput(
                unit_id="MU_NODE_METRIC_UNIT",
                code="node_metric_unit",
                name_zh="Node 指标测量单元",
                name_en="Node Metric Unit",
                fragments=("node_metric_unit",),
            ),
            DiscoveryUnitInput(
                unit_id="MU_CALL_SESSION",
                code="call_session",
                name_zh="呼叫会话统计",
                name_en="Call Session API Statistics",
                fragments=("call_session",),
            ),
        ],
    )
    files = {item.path: item for item in result.files}
    units = result.units

    assert files["KPI/resource_import/conflicts.csv"].status == "ignored_non_kpi"
    assert files["collector_pod_metric_unit_15_0_202612030000.csv"].status == "unrecognized_unit"
    assert files["runtime_export_15_0_202612030000.csv"].status == "unrecognized_unit"
    assert files["gbk_unit_15_0_202612030000.csv"].encoding == "gb18030"
    assert files["gbk_unit_15_0_202612030000.csv"].encoding_fallback is True
    assert units["MU_POD_METRIC_UNIT"].evaluated_period == "15m"
    assert units["MU_POD_METRIC_UNIT"].status == "format_error"
    assert units["MU_NODE_METRIC_UNIT"].evaluated_period == "1440m"
    assert units["MU_NODE_METRIC_UNIT"].evaluated_period_degraded is True
    assert units["MU_GBK_UNIT"].status == "matched"
    assert units["MU_CALL_SESSION"].status == "format_error"
    assert any(item.kind == "format_error" for item in result.pending)


def test_treats_starttime_aliases_as_metadata_not_object_dimension(tmp_path: Path) -> None:
    """StarTime 是真实包既有时间列写法，不得因规范化结果拼入对象身份。"""
    _file(
        tmp_path / "pod_metric_unit_15_0_202612030000.csv",
        f"{_header()}\n{_rows()}\n",
    )

    result = discover_task(root=tmp_path, task_id="task-1", units=[_unit()])
    unit = result.units["MU_POD_METRIC_UNIT"]

    assert "startime" not in unit.dimensions
    assert "starttime" not in unit.dimensions
    assert result.units["MU_POD_METRIC_UNIT"].objects[0].object_key == "namespace=ns_a|pod_name=pod_a"
