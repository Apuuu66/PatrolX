"""本地/CLI KPI 巡检生成点文件，历史趋势仅读 SQLite 日聚合。"""

from __future__ import annotations

from pathlib import Path

from app.services.kpi_history import get_history_trend
from app.services.kpi_measurement_units import (
    discover_measurement_bindings,
    import_resource_csv,
    inspect_measurement_files,
    io,
)
from app.services.kpi_point_store import iter_generation_points
from app.services.store import save_task_meta
from tests.baseline_helpers import setup_env
from tests.kpi_history_helpers import write_daily_history
from tests.test_kpi_device_history import _meta

HEADER = "container,测量开始时间,测量结束时间,周期(分钟),呼叫请求次数(次)\n"


def _prepare_resources() -> None:
    import_resource_csv(
        io.StringIO("资源id,中文描述,英文描述\nMU_CALL,呼叫统计,Call Statistics\nME_CALL,呼叫请求次数,Call Requests\n")
    )


def _files(tmp_path: Path, task_id: str) -> list[tuple[str, Path]]:
    path = tmp_path / "ne333_Call_Statistics_15_0_202609020000.csv"
    path.write_text(
        HEADER + "pod-a,2026-09-02 00:00:00,2026-09-02 00:15:00,15,1\n",
        encoding="utf-8",
    )
    files = [(path.name, path)]
    discover_measurement_bindings(task_id, files)
    return files


def test_local_inspection_publishes_points_and_missing_device_degrades_trend(tmp_path, monkeypatch) -> None:
    env = setup_env(tmp_path, monkeypatch)
    _prepare_resources()
    task_id = "task-local-history"
    meta = _meta(task_id)
    meta.system.customer["device_id"] = ""
    save_task_meta(env.output, meta)

    result = inspect_measurement_files(task_id, _files(tmp_path, task_id), network_element_type="UMF")

    assert result["measurement_units"][0]["status"] == "pass"
    generation = result["point_generation"]
    points = list(iter_generation_points(env.output / task_id, generation["generation_id"]))
    assert generation["point_count"] == len(points) == 1
    point = points[0]
    assert point["object_key"] == "pod-a"
    assert point["value"] == 1.0
    assert not (env.task_dir(task_id) / "kpi" / "history" / "index.jsonl").exists()

    write_daily_history(
        task_id,
        [
            {
                "task_id": task_id,
                "measurement_unit_id": point["measurement_unit_id"],
                "metric_resource_id": point["metric_resource_id"],
                "object_key": point["object_key"],
                "period_minutes": point["period_minutes"],
                "measured_at": point["measured_at"].isoformat(),
                "value": point["value"],
                "source_file": point["source_file"],
                "line_number": point["line_number"],
            }
        ],
        output=env.output,
    )

    trend = get_history_trend(
        task_id,
        rule_code="kpi.measurement_units",
        measurement_unit_id=point["measurement_unit_id"],
        metric_resource_id=point["metric_resource_id"],
        object_key=point["object_key"],
        period_minutes=point["period_minutes"],
        output=env.output,
    )
    assert trend.match.status == "degraded"
    assert trend.match.reason_code == "device_id_missing"
