"""KPI 巡检产物只写 Parquet generation，不再生成长期 JSONL 点索引。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.kpi_measurement_units import (
    discover_measurement_bindings,
    import_resource_csv,
    inspect_measurement_files,
    io,
)
from app.services.kpi_point_store import iter_generation_points
from tests.baseline_helpers import setup_env

HEADER = "container,测量开始时间,测量结束时间,周期(分钟),呼叫请求次数(次)\n"
EXPORT_HEADERS = (
    "服务名,实例,测量开始时间,测量结束时间,周期(分钟),呼叫请求次数\n",
    "Service Name,Instance,StarTime,EndTime,Period(Minute),Call Requests\n",
)


def _prepare() -> None:
    import_resource_csv(
        io.StringIO("资源id,中文描述,英文描述\nMU_CALL,呼叫统计,Call Statistics\nME_CALL,呼叫请求次数,Call Requests\n")
    )


def _files(tmp_path: Path, body: str):
    path = tmp_path / "ne333_Call_Statistics_15_0_202609020000.csv"
    path.write_text(HEADER + body, encoding="utf-8")
    files = [(path.name, path)]
    discover_measurement_bindings("task-index", files)
    return files


def test_inspection_publishes_point_generation_without_jsonl(tmp_path, monkeypatch) -> None:
    env = setup_env(tmp_path, monkeypatch)
    _prepare()
    files = _files(tmp_path, "pod-a,2026-09-02 00:00:00,2026-09-02 00:15:00,15,1\n")

    result = inspect_measurement_files("task-index", files, network_element_type="UMF")

    assert result["measurement_units"][0]["status"] == "pass"
    point_generation = result["point_generation"]
    assert point_generation["point_count"] == 1
    manifest_path = env.task_dir("task-index") / point_generation["manifest_path"]
    assert manifest_path.is_file()
    points = list(iter_generation_points(env.output / "task-index", point_generation["generation_id"]))
    assert [(point["object_key"], point["value"]) for point in points] == [("pod-a", 1.0)]
    assert not (env.task_dir("task-index") / "kpi" / "history" / "index.jsonl").exists()


def test_identical_inspection_reuses_generation_without_creating_jsonl(tmp_path, monkeypatch) -> None:
    env = setup_env(tmp_path, monkeypatch)
    _prepare()
    files = _files(tmp_path, "pod-a,2026-09-02 00:00:00,2026-09-02 00:15:00,15,1\n")

    first = inspect_measurement_files("task-index", files, network_element_type="UMF")["point_generation"]
    second = inspect_measurement_files("task-index", files, network_element_type="UMF")["point_generation"]

    assert second["generation_id"] == first["generation_id"]
    assert second["manifest_path"] == first["manifest_path"]
    generation_dirs = [path for path in (env.task_dir("task-index") / "kpi" / "points").iterdir() if path.is_dir()]
    assert [path.name for path in generation_dirs] == [first["generation_id"]]
    assert not (env.task_dir("task-index") / "kpi" / "history" / "index.jsonl").exists()


@pytest.mark.parametrize("header", EXPORT_HEADERS)
def test_export_object_header_publishes_points(tmp_path: Path, monkeypatch, header: str) -> None:
    env = setup_env(tmp_path, monkeypatch)
    _prepare()
    path = tmp_path / "ne333_Call_Statistics_15_0_202609020000.csv"
    path.write_text(
        header + "UMF-Core,umf-node-01,2026-09-02 00:00:00,2026-09-02 00:15:00,15,1162\n",
        encoding="utf-8",
    )
    files = [(path.name, path)]
    discover_measurement_bindings("task-export-header", files)

    result = inspect_measurement_files("task-export-header", files, network_element_type="UMF")

    point_generation = result["point_generation"]
    assert point_generation["point_count"] == 1
    points = list(
        iter_generation_points(
            env.output / "task-export-header",
            point_generation["generation_id"],
        )
    )
    assert [(point["object_key"], point["value"]) for point in points] == [("UMF-Core", 1162.0)]
