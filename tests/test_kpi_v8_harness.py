"""KPI v8 真实包验收 harness 集成测试。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import run_lock
from app.services.kpi_v8.harness import HarnessError, run_real_package
from tests.fixtures.make_real_package import build_kpi_v7_fixture


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_summary(summary: dict[str, object]) -> dict[str, object]:
    payload = dict(summary)
    payload.pop("duration_ms", None)
    return payload


def test_harness_isolates_runtime_and_exports_repeatable_summary(tmp_path: Path, monkeypatch) -> None:
    """真实包在仓库外隔离运行，摘要两次运行事实一致且耗时被 golden 对比忽略。"""
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path / "locks"))
    package = build_kpi_v7_fixture(tmp_path / "original-input")
    before_sha = sha256_file(package)

    first = run_real_package(package, tmp_path / "runtime-1")
    second = run_real_package(package, tmp_path / "runtime-2")

    assert before_sha == sha256_file(package)
    assert first.output_root == (tmp_path / "runtime-1" / "output").resolve()
    assert first.input_package.parent == (tmp_path / "runtime-1" / "input").resolve()
    assert (tmp_path / "runtime-1" / "db" / "patrolx.db").is_file()
    assert first.package_sha256 == before_sha

    summary = json.loads(first.summary_path.read_text(encoding="utf-8"))
    assert summary["schema_version"] == "patrolx.kpi.harness.v1/1"
    assert summary["task_status"] == "completed"
    assert summary["package_sha256"] == before_sha
    assert summary["counts"]["units_total"] == 3
    assert summary["counts"]["objects_total"] == 14
    assert summary["counts"]["metric_results_total"] == 84
    assert summary["counts"]["needs_attention_total"] == 4
    assert len(summary["units"]) == 3

    unit = next(item for item in summary["units"] if item["unit_id"] == "MU_POD_METRIC_UNIT")
    assert unit["resource_directory_hit_rate"] == 0.0
    assert {"raw_header": "CPU Max Usage(%)", "source_column_key": "cpu_max_usage"} in unit["missed_columns"]

    assert stable_summary(first.summary) == stable_summary(second.summary)
    assert json.loads(second.summary_path.read_text(encoding="utf-8"))["duration_ms"] >= 0


def test_harness_rejects_runtime_inside_repository(tmp_path: Path) -> None:
    """验收现场强制仓库外，避免真实包或派生数据落入 Git 工作区。"""
    package = build_kpi_v7_fixture(tmp_path / "input")
    inside_repo = Path(__file__).resolve().parents[1] / ".tmp-real-package" / "harness-must-not-exist"

    with pytest.raises(HarnessError, match="仓库外"):
        run_real_package(package, inside_repo)
    assert not inside_repo.exists()


def test_harness_fails_when_copied_package_sha_changes(tmp_path: Path, monkeypatch) -> None:
    """运行后复核复制包 SHA，不一致时不得导出通过摘要。"""
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path / "locks"))
    package = build_kpi_v7_fixture(tmp_path / "input")
    before_sha = sha256_file(package)

    def mutate_copied_package(package_path: Path, **kwargs) -> object:  # noqa: ARG001
        with package_path.open("ab") as handle:
            handle.write(b"corrupted")

        return SimpleNamespace(task_id="task-mutated", status=SimpleNamespace(value="completed"))

    monkeypatch.setattr("app.services.kpi_v8.harness._run_task", mutate_copied_package)
    with pytest.raises(HarnessError, match="SHA-256 不一致"):
        run_real_package(package, tmp_path / "runtime")
    assert before_sha == sha256_file(package)
    assert not (tmp_path / "runtime" / "verification" / "harness-summary.json").exists()


def test_harness_golden_mismatch_fails(tmp_path: Path, monkeypatch) -> None:
    """黄金期望不一致必须返回稳定错误；duration 不影响对比。"""
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path / "locks"))
    package = build_kpi_v7_fixture(tmp_path / "input")
    result = run_real_package(package, tmp_path / "runtime")
    golden = stable_summary(result.summary)
    golden["counts"] = {**golden["counts"], "units_total": 99}  # type: ignore[index]

    with pytest.raises(HarnessError, match="黄金期望不一致"):
        run_real_package(package, tmp_path / "runtime-golden", golden=golden)


def test_harness_honours_global_run_lock(tmp_path: Path, monkeypatch) -> None:
    """全局运行锁被占用时立即失败，不复制输入也不启动巡检。"""
    monkeypatch.setenv(run_lock.RUN_LOCK_DIR_ENV, str(tmp_path / "locks"))
    package = build_kpi_v7_fixture(tmp_path / "input")

    with run_lock.acquire_run_lock():
        with pytest.raises(run_lock.RunLockBusyError, match="运行锁已被其他进程持有"):
            run_real_package(package, tmp_path / "runtime")
    assert not (tmp_path / "runtime" / "input").exists()


def test_verify_real_package_cli_reports_summary_and_error(tmp_path, monkeypatch, capsys) -> None:
    """CLI 透传隔离参数、输出关键摘要；验收失败时以非零退出。"""
    from tools import verify_real_package

    summary = {"counts": {"units_total": 3, "metrics_total": 12, "objects_total": 14, "needs_attention_total": 4}}
    result = SimpleNamespace(
        task_id="task-verify",
        summary_path=tmp_path / "summary.json",
        summary=summary,
        duration_ms=123,
    )
    captured: dict[str, object] = {}

    def fake_run(package, runtime_root, **kwargs):
        captured["package"] = package
        captured["runtime_root"] = runtime_root
        captured.update(kwargs)
        return result

    monkeypatch.setattr(verify_real_package, "run_real_package", fake_run)
    golden = tmp_path / "golden.json"
    golden.write_text("{}", encoding="utf-8")

    exit_code = verify_real_package.main(
        [
            "--package",
            str(tmp_path / "package.zip"),
            "--runtime-root",
            str(tmp_path / "runtime"),
            "--product",
            "umf",
            "--golden",
            str(golden),
        ]
    )

    assert exit_code == 0
    assert captured["package"] == tmp_path / "package.zip"
    assert captured["runtime_root"] == tmp_path / "runtime"
    assert captured["product"] == "umf"
    assert captured["golden"] == golden
    assert "units=3" in capsys.readouterr().out

    def fail_run(*args, **kwargs) -> object:  # noqa: ARG001
        raise HarnessError("黄金期望不一致")

    monkeypatch.setattr(verify_real_package, "run_real_package", fail_run)
    assert verify_real_package.main(["--package", str(golden), "--runtime-root", str(tmp_path / "runtime")]) == 1
    assert "黄金期望不一致" in capsys.readouterr().err


def test_verify_real_package_cli_requires_arguments() -> None:
    """CLI 必须显式提供包与隔离现场。"""
    from tools import verify_real_package

    with pytest.raises(SystemExit) as exc_info:
        verify_real_package.main([])
    assert exc_info.value.code == 2
