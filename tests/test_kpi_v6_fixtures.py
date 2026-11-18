"""041 T006：v6 合成数据库与任务快照夹具可用性测试。"""

from __future__ import annotations

import json
import os
import sqlite3

from app.models.db import (
    KpiTeamFocusItem,
    KpiV6MeasurementResource,
    TaskKpiMetricResultV6,
    TaskKpiPointFile,
    TaskKpiScopeItem,
    TaskKpiScopeSnapshot,
    session_factory,
)
from tests.fixtures.kpi_v6_seed import clone_kpi_v6_seed


def test_kpi_v6_seed_exposes_type_isolated_shared_focus_and_failure_cases(kpi_v6_seed) -> None:
    seed = kpi_v6_seed
    assert seed.umf.network_element_type == "UMF"
    assert seed.csp.network_element_type == "CSP"
    assert len(seed.umf.metric_resource_ids) == 20
    assert len(seed.umf.team_focus_metric_resource_ids) == 10
    assert seed.umf.metric_resource_ids == seed.csp.metric_resource_ids
    assert seed.umf.team_focus_metric_resource_ids == seed.csp.team_focus_metric_resource_ids
    assert seed.umf.package_path.is_file()
    assert seed.csp.package_path.is_file()

    with session_factory() as session:
        for task in (seed.umf, seed.csp):
            resources = (
                session.query(KpiV6MeasurementResource)
                .filter_by(network_element_type=task.network_element_type, kind="me")
                .all()
            )
            focus_rows = session.query(KpiTeamFocusItem).filter_by(network_element_type=task.network_element_type).all()
            snapshot = session.get(TaskKpiScopeSnapshot, task.task_id)
            scope_items = (
                session.query(TaskKpiScopeItem)
                .filter_by(task_id=task.task_id, network_element_type=task.network_element_type)
                .all()
            )
            results = session.query(TaskKpiMetricResultV6).filter_by(task_id=task.task_id).all()

            assert {row.resource_id for row in resources} == set(task.metric_resource_ids)
            assert {(row.measurement_unit_id, row.metric_resource_id) for row in focus_rows} == {
                (task.measurement_unit_id, metric_id) for metric_id in task.team_focus_metric_resource_ids
            }
            assert snapshot is not None
            assert snapshot.network_element_type == task.network_element_type
            assert snapshot.team_focus_revision == task.team_focus_revision
            assert len(scope_items) == 20
            assert len(results) == 20
            assert task.stale_team_focus_revision != task.team_focus_revision

        failure_result = (
            session.query(TaskKpiMetricResultV6)
            .filter_by(
                task_id=seed.umf.task_id,
                network_element_type="UMF",
                metric_resource_id=seed.evidence_failure_metric_resource_id,
            )
            .one()
        )
        assert failure_result.result_payload["evidence_available"] is False
        assert failure_result.result_payload["missing_reason"] == "合成证据不可读"


def test_kpi_v6_seed_manifest_file_ids_match_sqlite_manifest(kpi_v6_seed) -> None:
    seed = kpi_v6_seed
    with session_factory() as session:
        for generation in seed.point_generations.values():
            manifest_path = seed.point_task_roots[generation.task_id] / generation.manifest_path
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_files = {(str(item["file_id"]), str(item["relative_path"])) for item in manifest["files"]}
            indexed_files = {
                (row.file_id, row.relative_path)
                for row in session.query(TaskKpiPointFile).filter_by(generation_id=generation.generation_id)
            }

            assert indexed_files == manifest_files


def test_kpi_v6_seed_does_not_generate_an_unused_replay_copy(kpi_v6_seed) -> None:
    """共享夹具只生成测试实际读取的点文件，避免每个用例重复写入数百个 Parquet 文件。"""

    assert not any(key.endswith(":replay") for key in kpi_v6_seed.point_generation_ids)
    assert all(
        generation.source_rule_code != "kpi.measurement_units_replay"
        for generation in kpi_v6_seed.point_generations.values()
    )


def test_kpi_v6_seed_clone_isolates_database_and_point_files(kpi_v6_golden_seed, tmp_path) -> None:
    """每个用例从只读 golden 现场复制可写副本，数据库和 Parquet 均不得共享。"""

    cloned = clone_kpi_v6_seed(kpi_v6_golden_seed, tmp_path / "clone")

    assert cloned.db_path.is_relative_to(tmp_path)
    assert cloned.db_path != kpi_v6_golden_seed.db_path
    assert cloned.umf.package_path.is_file()
    assert cloned.umf.package_path != kpi_v6_golden_seed.umf.package_path

    generation = next(iter(cloned.point_generations.values()))
    cloned_manifest = cloned.point_task_roots[generation.task_id] / generation.manifest_path
    golden_manifest = kpi_v6_golden_seed.point_task_roots[generation.task_id] / generation.manifest_path
    assert cloned_manifest.is_file()
    assert not os.path.samefile(cloned_manifest, golden_manifest)
    golden_bytes = golden_manifest.read_bytes()
    cloned_manifest.write_bytes(b"{}")
    assert golden_manifest.read_bytes() == golden_bytes

    point_file = generation.files[0]
    cloned_point_file = cloned.point_task_roots[generation.task_id] / point_file.relative_path
    golden_point_file = kpi_v6_golden_seed.point_task_roots[generation.task_id] / point_file.relative_path
    assert not os.path.samefile(cloned_point_file, golden_point_file)

    with sqlite3.connect(cloned.db_path) as connection:
        connection.execute("DELETE FROM tasks WHERE task_id = ?", (cloned.umf.task_id,))
        connection.commit()
    with sqlite3.connect(kpi_v6_golden_seed.db_path) as connection:
        remaining = connection.execute(
            "SELECT COUNT(*) FROM tasks WHERE task_id = ?",
            (cloned.umf.task_id,),
        ).fetchone()
    assert remaining == (1,)
