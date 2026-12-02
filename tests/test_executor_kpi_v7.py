"""KPI v7 执行器 selector 与 bundle ref 边界测试。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.core.checksum import sha256_file
from app.inspectors.base import Inspector, PrepareSpec
from app.inspectors.registry import RuleRegistry
from app.models.kpi_v7 import KpiUnitBundleRef
from app.models.schemas import Priority, RuleCategory, RuleStatus, Severity
from app.services.executor import Executor, RuleContext
from app.services.scanning.catalog import CatalogEntry, TaskFileCatalog
from app.services.unit_runtime import PREPARE_REBUILT, make_result

TASK_ID = "task_20260918_001"


def _config_snapshot() -> dict[str, object]:
    units: list[dict[str, object]] = []
    for unit_id in ("pod_metric_unit", "container_metric_unit", "call_session_api_statistics"):
        units.append(
            {
                "measurement_unit_id": unit_id,
                "measurement_unit_type": unit_id,
                "name_zh": unit_id,
                "name_en": unit_id,
                "inspection_enabled": True,
                "revision": 0,
                "objects": [{"object_key": "obj", "display_name": "Obj", "revision": 0}],
                "metrics": [
                    {
                        "metric_definition_id": "metric-x",
                        "metric_id": "X",
                        "name_zh": "X",
                        "name_en": "X",
                        "unit_code": "percent",
                        "display_unit": None,
                        "primary_behavior": "cpu_guard",
                        "revision": 0,
                        "additional_tags": [],
                    }
                ],
                "bindings": [
                    {
                        "binding_id": "bind",
                        "object_key": "obj",
                        "metric_definition_id": "metric-x",
                        "source_column": "X",
                        "source_path_patterns": [r"kpi/.*\.csv"],
                        "revision": 0,
                    }
                ],
                "baselines": [],
            }
        )
    return {
        "schema_version": "patrolx.kpi.config-snapshot/1",
        "task_id": TASK_ID,
        "generation_id": "g_1",
        "frozen_at": "2026-09-18T09:59:58.000Z",
        "rule_version": "7.0.1",
        "timezone": "Asia/Shanghai",
        "version_key": "UNVERSIONED",
        "task_context": {"province": None, "operator": None, "product": None, "version": "R24.1"},
        "selection_policy": {
            "window_days": 3,
            "window_anchor": "latest_valid_star_at",
            "period_priority_minutes": [15, 30, 60, 5],
            "excluded_period_minutes": [1440],
            "volume": 0,
        },
        "measurement_units": units,
    }


def _catalog(tmp_path: Path, files: dict[str, bytes]) -> TaskFileCatalog:
    entries = []
    for relative, content in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        entries.append(
            CatalogEntry(relative=Path(relative), sha256=hashlib.sha256(content).hexdigest(), size=len(content))
        )
    return TaskFileCatalog(root=tmp_path, _entries=tuple(sorted(entries, key=lambda entry: entry.relative.as_posix())))


def _bundle_ref(tmp_path: Path, *, corrupt: bool = False) -> KpiUnitBundleRef:
    relative = Path("prepared/kpi.measurement_units/bundle.jsonl")
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = b'{"row":0}\n'
    if corrupt:
        path.write_bytes(payload + b"corrupt")
    else:
        path.write_bytes(payload)
    return KpiUnitBundleRef(
        prepared_relative_path=relative.as_posix(),
        size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        row_count=1,
    )


def _make_executor(captured: list[list[Path]]) -> Executor:
    registry = RuleRegistry()
    registry.register(
        Inspector(
            code="kpi.measurement_units",
            name="KPI",
            category=RuleCategory.KPI,
            severity=Severity.MEDIUM,
            priority=Priority.P1,
            rule_version="7.0.1",
            description="测试目标文件选择",
            recommendation="无",
            source_patterns=[r"kpi/.*\.csv"],
            run=lambda ctx: (
                captured.append(list(ctx.files)),
                make_result(registry.get("kpi.measurement_units"), status=RuleStatus.PASS, summary="ok"),
            )[-1],
        )
    )
    return Executor(registry)


def test_executor_uses_kpi_selector_and_passes_only_selected_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """selector 接入后，范围外周期/分卷/其他单元不进入 worker，也不被摘要校验。"""
    files = {
        "kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15",
        "kpi/pod_metric_unit_30_0_202609180000.csv": b"pod-30",
        "kpi/pod_metric_unit_1440_0_202609180000.csv": b"pod-1440",
        "kpi/container_metric_unit_15_0_202609180000.csv": b"container-15",
        "kpi/node_metric_unit_15_0_202609180000.csv": b"node",
    }
    root = tmp_path / "output" / TASK_ID
    prepared = root / "prepared" / "kpi.measurement_units"
    prepared.mkdir(parents=True)
    (prepared / "config-snapshot.json").write_bytes(__import__("json").dumps(_config_snapshot()).encode("utf-8"))
    catalog = _catalog(root, files)
    hashed: list[str] = []

    def record_sha(path: Path) -> str:
        hashed.append(path.relative_to(catalog.root).as_posix())
        return hashlib.sha256(path.read_bytes()).hexdigest()

    monkeypatch.setattr("app.services.scanning.catalog.sha256_file", record_sha)
    captured: list[list[Path]] = []
    ctx = RuleContext(task_id=TASK_ID, data_dir=root, log=lambda *_: None)
    ctx.catalog = catalog
    executor = _make_executor(captured)

    result = executor.run_one("kpi.measurement_units", ctx)

    assert result.status == RuleStatus.PASS
    assert [path.as_posix() for path in captured[0]] == [
        "kpi/container_metric_unit_15_0_202609180000.csv",
        "kpi/pod_metric_unit_15_0_202609180000.csv",
    ]
    assert sorted(hashed) == [
        "kpi/container_metric_unit_15_0_202609180000.csv",
        "kpi/pod_metric_unit_15_0_202609180000.csv",
    ]


def test_executor_reopens_and_verifies_inspect_bundle_refs(tmp_path: Path) -> None:
    """父进程在接收 inspect 单元结果前必须校验 bundle ref，损坏文件不得进入后续发布。"""
    root = tmp_path / "output" / TASK_ID
    root.mkdir(parents=True)
    captured: list[list[Path]] = []
    executor = _make_executor(captured)
    ctx = RuleContext(task_id=TASK_ID, data_dir=root, log=lambda *_: None)
    ctx.catalog = _catalog(
        root,
        {"kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15"},
    )

    def capture(ctx: RuleContext) -> list[Path]:
        captured.append(list(ctx.files))
        ref = _bundle_ref(root)
        ctx.bundle_refs.append(ref)
        return make_result(executor.registry.get("kpi.measurement_units"), status=RuleStatus.PASS, summary="ok")

    executor.registry.get("kpi.measurement_units").run = capture
    result = executor.run_one("kpi.measurement_units", ctx)

    assert result.status == RuleStatus.PASS
    assert executor.bundle_refs == {"kpi.measurement_units": (_bundle_ref(root),)}

    def corrupt(ctx: RuleContext) -> object:
        captured.append(list(ctx.files))
        ctx.bundle_refs.append(_bundle_ref(root, corrupt=True))
        return make_result(executor.registry.get("kpi.measurement_units"), status=RuleStatus.PASS, summary="ok")

    executor.registry.get("kpi.measurement_units").run = corrupt
    ctx.bundle_refs.clear()
    result = executor.run_one("kpi.measurement_units", ctx)

    assert result.status == RuleStatus.ERROR
    assert "bundle_ref" in str(result.metadata.get("error"))
    assert executor.bundle_refs.get("kpi.measurement_units") is None


def test_bundle_ref_is_rejected_when_outside_owner_directory(tmp_path: Path) -> None:
    """执行器不得接收其他 owner 目录下的 bundle 引用。"""
    root = tmp_path / "output" / TASK_ID
    root.mkdir(parents=True)
    captured: list[list[Path]] = []
    executor = _make_executor(captured)
    ctx = RuleContext(task_id=TASK_ID, data_dir=root, log=lambda *_: None)
    ctx.catalog = _catalog(
        root,
        {"kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15"},
    )

    def inject_outside_owner(ctx: RuleContext) -> object:
        captured.append(list(ctx.files))
        ref = _bundle_ref(root).model_copy(update={"prepared_relative_path": "prepared/other.owner/bundle.jsonl"})
        ctx.bundle_refs.append(ref)
        return make_result(executor.registry.get("kpi.measurement_units"), status=RuleStatus.PASS, summary="ok")

    executor.registry.get("kpi.measurement_units").run = inject_outside_owner

    result = executor.run_one("kpi.measurement_units", ctx)

    assert result.status == RuleStatus.ERROR
    assert "owner" in str(result.metadata.get("error"))


def _make_kpi_prepare_rule(registry: RuleRegistry, calls: list[str]) -> Inspector:
    def prepare(ctx: RuleContext) -> None:
        calls.append("prepare")
        target = ctx.prepared_dir / "kpi.measurement_units"
        target.mkdir(parents=True, exist_ok=True)
        (target / "rows.jsonl").write_text('{"row":0}\n', encoding="utf-8")

    def inspect(ctx: RuleContext) -> object:
        calls.append("inspect")
        assert (ctx.prepared_dir / "kpi.measurement_units" / "rows.jsonl").is_file()
        return make_result(registry.get("kpi.measurement_units"), status=RuleStatus.PASS, summary="ok")

    rule = Inspector(
        code="kpi.measurement_units",
        name="KPI",
        category=RuleCategory.KPI,
        severity=Severity.MEDIUM,
        priority=Priority.P1,
        rule_version="7.0.1",
        description="测试 KPI prepare 缓存边界",
        recommendation="无",
        source_patterns=[r"kpi/.*\.csv"],
        run=inspect,
        prepare=PrepareSpec(code="prepare.kpi.measurement_units", owner_code="kpi.measurement_units", run=prepare),
    )
    return rule


def test_kpi_prepare_bypasses_owner_sha_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """KPI prepare 必须每次重建，不得探测 marker 或按 owner Python SHA 命中缓存。"""
    registry = RuleRegistry()
    calls: list[str] = []
    rule = _make_kpi_prepare_rule(registry, calls)
    registry.register(rule)
    owner_file = tmp_path / "owner_rule.py"
    owner_file.write_text("version = 1\n", encoding="utf-8")
    assert rule.prepare is not None
    monkeypatch.setitem(rule.prepare.run.__globals__, "__file__", str(owner_file))

    root = tmp_path / "output" / TASK_ID
    catalog = _catalog(root, {"kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15"})
    prepared = root / "prepared" / "kpi.measurement_units"
    prepared.mkdir(parents=True)
    (prepared / "rows.jsonl").write_text('{"row":0}\n', encoding="utf-8")
    marker = prepared / ".prepare.sha256"
    marker.write_text(sha256_file(owner_file), encoding="utf-8")
    ctx = RuleContext(task_id=TASK_ID, data_dir=root, log=lambda *_: None)
    ctx.catalog = catalog

    executor = Executor(registry)
    executor.run_all(ctx)
    executor.run_all(ctx)

    assert calls == ["prepare", "inspect", "prepare", "inspect"]
    assert not marker.exists()


def test_kpi_verify_one_path_forces_prepare_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """verify-one 与在线单规则共用 run_rule_with_deps，且 KPI prepare 不走通用缓存。"""
    registry = RuleRegistry()
    calls: list[str] = []
    rule = _make_kpi_prepare_rule(registry, calls)
    registry.register(rule)
    owner_file = tmp_path / "owner_rule.py"
    owner_file.write_text("version = 1\n", encoding="utf-8")
    assert rule.prepare is not None
    monkeypatch.setitem(rule.prepare.run.__globals__, "__file__", str(owner_file))

    root = tmp_path / "output" / TASK_ID
    catalog = _catalog(root, {"kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15"})
    prepared = root / "prepared" / "kpi.measurement_units"
    prepared.mkdir(parents=True)
    (prepared / "rows.jsonl").write_text('{"row":0}\n', encoding="utf-8")
    marker = prepared / ".prepare.sha256"
    marker.write_text(sha256_file(owner_file), encoding="utf-8")
    ctx = RuleContext(task_id=TASK_ID, data_dir=root, log=lambda *_: None)
    ctx.catalog = catalog

    result = Executor(registry).run_rule_with_deps("kpi.measurement_units", ctx)

    assert result.status == RuleStatus.PASS
    assert calls == ["prepare", "inspect"]
    assert ctx.prepare_states["kpi.measurement_units"] == PREPARE_REBUILT
    assert not marker.exists()


def test_kpi_prepare_does_not_stat_out_of_scope_csv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """KPI prepare 规划不得为并行阈值触盘范围外 CSV；selector 只校验选中文件。"""
    files = {
        "kpi/pod_metric_unit_15_0_202609180000.csv": b"pod-15",
        "kpi/pod_metric_unit_30_0_202609180000.csv": b"pod-30",
        "kpi/node_metric_unit_15_0_202609180000.csv": b"node",
    }
    root = tmp_path / "output" / TASK_ID
    prepared = root / "prepared" / "kpi.measurement_units"
    prepared.mkdir(parents=True)
    (prepared / "config-snapshot.json").write_bytes(json.dumps(_config_snapshot()).encode("utf-8"))
    catalog = _catalog(root, files)
    csv_stats: list[str] = []
    original_stat = Path.stat

    def record_stat(path: Path, *args: object, **kwargs: object):
        if path.suffix == ".csv":
            rel = path.relative_to(catalog.root).as_posix()
            csv_stats.append(rel)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", record_stat)
    calls: list[list[Path]] = []
    registry = RuleRegistry()
    rule = _make_kpi_prepare_rule(registry, calls := calls)
    registry.register(rule)

    ctx = RuleContext(task_id=TASK_ID, data_dir=root, log=lambda *_: None)
    ctx.catalog = catalog
    Executor(registry).run_all(ctx)

    assert "kpi/node_metric_unit_15_0_202609180000.csv" not in csv_stats
    assert "kpi/pod_metric_unit_30_0_202609180000.csv" not in csv_stats
