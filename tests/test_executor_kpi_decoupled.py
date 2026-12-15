"""KPI 规则使用通用执行器边界，不保留 selector / bundle 特殊分支。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.inspectors.base import Inspector, PrepareSpec
from app.inspectors.registry import RuleRegistry
from app.models.schemas import Priority, RuleCategory, RuleStatus, Severity
from app.services.executor import Executor, RuleContext
from app.services.prepare import marker_path
from app.services.scanning.catalog import CatalogEntry, TaskFileCatalog
from app.services.unit_runtime import PREPARE_REBUILT, make_result

RULE = "kpi.measurement_units"
FILES = [
    "kpi/call_session_5_0_15_0_202612140900.csv",
    "kpi/call_session_5_1_15_1_202612140900.csv",
    "kpi/pod_metric_unit_5_0_202612140900.csv",
]


def _catalog(tmp_path: Path) -> TaskFileCatalog:
    entries = []
    for relative in FILES:
        content = relative.encode()
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        entries.append(
            CatalogEntry(
                relative=Path(relative),
                sha256=hashlib.sha256(content).hexdigest(),
                size=len(content),
            )
        )
    return TaskFileCatalog(
        root=tmp_path,
        _entries=tuple(sorted(entries, key=lambda item: item.relative.as_posix())),
    )


def _rule(captured: list[list[Path]], registry: RuleRegistry) -> Inspector:
    inspector = Inspector(
        code=RULE,
        name="KPI",
        category=RuleCategory.KPI,
        severity=Severity.MEDIUM,
        priority=Priority.P1,
        rule_version="9.0.1",
        description="通用边界测试",
        recommendation="无",
        source_patterns=[r"^kpi/[^/]+\.csv$"],
        prepare=PrepareSpec(code="prepare.kpi.measurement_units", owner_code=RULE, run=None),
        run=lambda ctx: (
            captured.append(list(ctx.files)),
            make_result(registry.get(RULE), status=RuleStatus.PASS, summary="ok"),
        )[-1],
    )
    inspector.prepare.run = lambda ctx: PREPARE_REBUILT
    return inspector


def test_kpi_uses_normal_prepare_cache_and_all_matched_files(tmp_path: Path) -> None:
    captured: list[list[Path]] = []
    registry = RuleRegistry()
    registry.register(_rule(captured, registry))
    root = tmp_path / "data"
    root.mkdir()
    context = RuleContext(task_id="task-1", data_dir=root, log=lambda *_: None)
    context.catalog = _catalog(root)
    executor = Executor(registry)
    executor.run_all(context)

    assert captured == [[Path(item) for item in FILES]]
    assert marker_path(context, RULE).read_text(encoding="utf-8")

    second = RuleContext(task_id="task-1", data_dir=root, log=lambda *_: None)
    second.catalog = _catalog(root)
    executor.run_all(second)
    assert captured[-1] == [Path(item) for item in FILES]
    assert second.prepare_states[RULE] == "HIT"


def test_kpi_rule_context_has_no_bundle_ref_coupling(tmp_path: Path) -> None:
    registry = RuleRegistry()
    registry.register(_rule([], registry))
    context = RuleContext(task_id="task-1", data_dir=tmp_path, log=lambda *_: None)
    assert not hasattr(context, "bundle_refs")
    executor = Executor(registry)
    assert not hasattr(executor, "bundle_refs")
