"""任务终态 v7 发布门禁测试。"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

from app.models.schemas import InspectionTask, RuleResult, Summary, SystemInspection, TaskStats
from app.services import store, task_db
from app.services.kpi_v7 import snapshot
from app.services.tasks import task_service
from tests.baseline_helpers import setup_env

CREATED_AT = datetime(2026, 9, 10, 8, tzinfo=UTC)
COMPLETED_AT = datetime(2026, 9, 10, 12, tzinfo=UTC)
KPI_CODE = "kpi.measurement_units"
GENERATION_ID = "g_20260910T120000Z_000000000001"


def _rule(metadata: dict[str, object] | None = None) -> RuleResult:
    return RuleResult(
        code=KPI_CODE,
        name="KPI 测量单元",
        category="kpi",
        priority=1,
        execution_order=1,
        status="pass",
        severity="medium",
        executed_at=COMPLETED_AT,
        metadata=metadata or {},
    )


def _task(task_id: str, rule: RuleResult) -> InspectionTask:
    summary = store.compute_summary([rule])
    return InspectionTask(
        task_id=task_id,
        name=task_id,
        mode="online",
        status="completed",
        trigger="api",
        created_at=CREATED_AT,
        completed_at=COMPLETED_AT,
        last_run_at=CREATED_AT,
        duration_ms=240_000,
        stats=TaskStats.model_validate({**summary.model_dump(by_alias=True), "systems": 1}),
        package_kind="inspection",
        system=SystemInspection(
            package_file=f"{task_id}.zip",
            package_checksum="a" * 64,
            version="V3",
            status="completed",
            summary=Summary.model_validate(summary.model_dump(by_alias=True)),
            rules=[rule],
            customer={"province": "北京", "product": "UMF"},
        ),
    )


def _publish(task_id: str, task: InspectionTask, publisher: str) -> None:
    if publisher == "cli":
        from app.cli import _publish_terminal

        _publish_terminal(task, None)
    else:
        task_service._publish_terminal(task)


def _publish_snapshot(task_id: str, output: Path) -> snapshot.PublishResult:
    """用共享 v7 快照 fixture 构造一个真实完整 generation。"""
    helper_path = Path(__file__).resolve().parent / "test_kpi_v7_snapshot.py"
    spec = importlib.util.spec_from_file_location("kpi_v7_snapshot_fixture", helper_path)
    assert spec is not None and spec.loader is not None
    helper = importlib.util.module_from_spec(spec)
    assert isinstance(helper, ModuleType)
    spec.loader.exec_module(helper)
    helper.TASK_ID = task_id
    return snapshot.publish_snapshot(output / task_id, helper._draft(GENERATION_ID))


def _mark_kpi_attempted(output: Path, task_id: str) -> None:
    """模拟 prepare 已建立 KPI 快照，而后续 v7 publication 未完成。"""
    path = output / task_id / "prepared" / KPI_CODE / "config-snapshot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")


@pytest.mark.parametrize("publisher", ["cli", "service"])
def test_kpi_v7_snapshot_success_gates_terminal_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publisher: str,
) -> None:
    """v7 current/publish-commit/DB 投影一致时，在线与 CLI 才可收敛 completed。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = f"task-v7-gate-{publisher}"
    result = _publish_snapshot(task_id, env.output)
    rule = _rule({"generation_id": GENERATION_ID})
    task = _task(task_id, rule)
    store.save_system(env.output, task_id, task.system)
    store.save_rule_result(env.output, task_id, rule)

    _publish(task_id, task, publisher)

    saved = store.load_task_meta(env.output, task_id)
    summary = task_db.get_task_summary(task_id)
    assert saved is not None and saved.status.value == "completed"
    assert summary is not None and summary.status.value == "completed"
    state = task_db.get_kpi_v7_publication_state(task_id)
    assert state is not None
    assert state["publish_state"] == "completed"
    assert state["snapshot_schema_version"] == snapshot.SNAPSHOT_SCHEMA_VERSION
    assert state["current_generation_id"] == GENERATION_ID
    assert state["transaction_id"] == result.transaction_id
    assert state["last_publish_commit_marker"] == result.commit_marker


@pytest.mark.parametrize("publisher", ["cli", "service"])
def test_kpi_v7_first_publish_failure_blocks_terminal_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publisher: str,
) -> None:
    """首次 v7 发布失败不得完成任务，必须返回稳定 not-ready 错误。"""
    env = setup_env(tmp_path, monkeypatch)
    task_id = f"task-v7-not-ready-{publisher}"
    rule = _rule({"generation_id": GENERATION_ID})
    task = _task(task_id, rule)
    store.save_system(env.output, task_id, task.system)
    store.save_rule_result(env.output, task_id, rule)
    _mark_kpi_attempted(env.output, task_id)

    with pytest.raises(snapshot.KpiResultNotReady) as raised:
        _publish(task_id, task, publisher)

    assert raised.value.code == "kpi_result_not_ready"
    assert raised.value.detail.get("reason") == "publish_failed"
    assert not (env.task_dir(task_id) / "task.json").exists()
    summary = task_db.get_task_summary(task_id)
    assert summary is None or summary.status.value != "completed"


def test_kpi_v7_publication_state_is_not_accepted_without_commit(tmp_path: Path) -> None:
    """DB completed 不能替代 publish-commit；只有文件与投影互相证明才可通过。"""
    task_id = "task-v7-state-without-commit"
    task_root = tmp_path / "output" / task_id
    kpi_root = task_root / "kpi"
    kpi_root.mkdir(parents=True, exist_ok=True)
    (kpi_root / "current.json").write_text(
        json.dumps(
            {
                "schema_version": snapshot.CURRENT_SCHEMA_VERSION,
                "task_id": task_id,
                "generation_id": GENERATION_ID,
            }
        ),
        encoding="utf-8",
    )
    task_db.create_kpi_v7_publication_state(
        task_id,
        transaction_id="tx-state",
        current_generation_id=GENERATION_ID,
        publish_state="completed",
        snapshot_schema_version=snapshot.SNAPSHOT_SCHEMA_VERSION,
    )

    from app.cli import _verify_kpi_v7_snapshot

    with pytest.raises((snapshot.KpiResultNotReady, snapshot.KpiPublishUncertain)):
        _verify_kpi_v7_snapshot(task_id, output_root=tmp_path / "output")


def test_old_v6_terminal_publication_is_not_wired() -> None:
    """tasks.py 与 cli.py 不得再导入或调用旧 v6 terminal publication。"""
    for source in (Path("app/services/tasks.py"), Path("app/cli.py")):
        text = source.read_text(encoding="utf-8")
        assert "kpi_v6_terminal_publish" not in text
        assert "_publish_kpi_v6_safely" not in text
