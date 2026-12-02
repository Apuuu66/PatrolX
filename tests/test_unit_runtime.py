"""执行单元运行时的 product/package kind 传播测试。"""

import hashlib
import pickle
from pathlib import Path

import pytest

from app.inspectors.base import Inspector
from app.inspectors.registry import RuleRegistry
from app.models.schemas import PackageKind, Priority, Product, RuleCategory, RuleStatus, Severity
from app.services.unit_runtime import RuleContext, UnitKind, UnitRequest, execute_unit, make_result


def _log(_level: str, _message: str, _detail: dict | None = None) -> None:
    return None


def test_rule_context_and_request_carry_normalized_task_metadata(tmp_path: Path) -> None:
    ctx = RuleContext(
        task_id="task-context",
        data_dir=tmp_path,
        log=_log,
        product=" umf ",
        package_kind="inspection",
    )
    assert ctx.product == Product.UMF
    assert ctx.package_kind == PackageKind.INSPECTION

    request = UnitRequest(
        unit_kind=UnitKind.INSPECT,
        code="rule.context",
        owner_code="rule.context",
        task_id="task-context",
        data_dir=str(tmp_path),
        prepared_dir=str(tmp_path / "prepared"),
        product=None,
        package_kind="log_supplement",
    )
    restored = pickle.loads(pickle.dumps(request))
    assert restored == request
    assert restored.product is None
    assert restored.package_kind == "log_supplement"


@pytest.mark.parametrize("product", ["XYZ", "UMF2021", ""])
def test_rule_context_rejects_unknown_product(tmp_path: Path, product: str) -> None:
    """非法 product 不得静默保留为任意历史字符串。"""
    with pytest.raises(ValueError, match="product"):
        RuleContext(
            task_id="task-invalid-product",
            data_dir=tmp_path,
            log=_log,
            product=product,
        )


def test_rule_context_normalizes_legacy_umf2020_product(tmp_path: Path) -> None:
    """历史持久化值 UMF2020 只作为明确兼容值保留。"""
    ctx = RuleContext(
        task_id="task-legacy-product",
        data_dir=tmp_path,
        log=_log,
        product=" umf2020 ",
    )

    assert ctx.product == "UMF2020"


def test_worker_uses_request_metadata_despite_reverse_path_and_package_hints(tmp_path: Path) -> None:
    source = tmp_path / "UMF" / "inspection-package-umf.log"
    source.parent.mkdir(parents=True)
    source.write_text("payload", encoding="utf-8")
    captured: list[tuple[Product | None, PackageKind]] = []
    registry = RuleRegistry()

    def inspect(ctx: RuleContext) -> object:
        captured.append((ctx.product, ctx.package_kind))
        return make_result(registry.get("rule.context"), status=RuleStatus.PASS, summary="ok")

    registry.register(
        Inspector(
            code="rule.context",
            name="上下文传播",
            category=RuleCategory.OTHER,
            severity=Severity.LOW,
            priority=Priority.P1,
            rule_version="1.0.0",
            description="验证 worker 只使用请求元数据",
            recommendation="无",
            source_patterns=[r"UMF/inspection-package-umf\.log"],
            run=inspect,
        )
    )
    request = UnitRequest(
        unit_kind=UnitKind.INSPECT,
        code="rule.context",
        owner_code="rule.context",
        task_id="task-worker",
        data_dir=str(tmp_path),
        prepared_dir=str(tmp_path / "prepared"),
        product="CSP",
        package_kind="inspection",
        files=("UMF/inspection-package-umf.log",),
    )

    outcome = execute_unit(request, registry)

    assert outcome.result is not None
    assert outcome.result.status == RuleStatus.PASS
    assert captured == [(Product.CSP, PackageKind.INSPECTION)]


def _write_bundle(path: Path, rows: int = 1) -> bytes:
    payload = b"".join(b'{"row":%d}\n' % index for index in range(rows))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return payload


def test_inspect_outcome_returns_bundle_refs_and_no_bundle_payload(tmp_path: Path) -> None:
    """worker 只回传受限文件引用，完整 bundle 数据不进入返回值。"""
    relative = "prepared/rule.bundle/bundle.jsonl"
    _write_bundle(tmp_path / relative)
    registry = RuleRegistry()

    def inspect(ctx: RuleContext) -> object:
        ctx.add_bundle_ref(relative, row_count=1)
        return make_result(registry.get("rule.bundle"), status=RuleStatus.PASS, summary="ok")

    registry.register(
        Inspector(
            code="rule.bundle",
            name="Bundle",
            category=RuleCategory.OTHER,
            severity=Severity.LOW,
            priority=Priority.P1,
            rule_version="1.0.0",
            description="验证 bundle ref 通道",
            recommendation="无",
            source_patterns=[r"prepared/rule\.bundle/.*\.jsonl"],
            run=inspect,
        )
    )
    request = UnitRequest(
        unit_kind=UnitKind.INSPECT,
        code="rule.bundle",
        owner_code="rule.bundle",
        task_id="task-bundle",
        data_dir=str(tmp_path),
        prepared_dir=str(tmp_path / "prepared"),
    )

    outcome = execute_unit(request, registry)
    restored = pickle.loads(pickle.dumps(outcome))

    assert restored.bundle_refs is not None
    assert len(restored.bundle_refs) == 1
    ref = restored.bundle_refs[0]
    assert ref.prepared_relative_path == relative
    assert ref.bundle_schema == "patrolx.kpi.unit-bundle/1"
    assert ref.size == 10
    assert ref.row_count == 1
    assert b'{"row"' not in pickle.dumps(outcome)


def test_bundle_ref_validation_checks_file_identity_row_count_and_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """父进程必须重开普通文件并校验 size/hash/row count 和 outcome 预算。"""
    from app.models.kpi_v7 import KpiUnitBundleRef
    from app.services import unit_runtime

    def make_ref(relative: str, *, row_count: int) -> KpiUnitBundleRef:
        path = tmp_path / relative
        payload = _write_bundle(path, rows=row_count)
        return KpiUnitBundleRef(
            prepared_relative_path=relative,
            size=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(),
            row_count=row_count,
        )

    valid = make_ref("prepared/rule.bundle/valid.jsonl", row_count=1)
    assert unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", (valid,)) == (valid,)

    missing_owner = KpiUnitBundleRef(
        prepared_relative_path="prepared/other.owner/valid.jsonl",
        size=14,
        sha256="0" * 64,
        row_count=1,
    )
    with pytest.raises(ValueError, match="owner"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", (missing_owner,))

    wrong_size = KpiUnitBundleRef(
        prepared_relative_path=valid.prepared_relative_path,
        size=valid.size + 1,
        sha256=valid.sha256,
        row_count=1,
    )
    with pytest.raises(ValueError, match="size"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", (wrong_size,))

    wrong_hash = KpiUnitBundleRef(
        prepared_relative_path=valid.prepared_relative_path,
        size=valid.size,
        sha256="f" * 64,
        row_count=1,
    )
    with pytest.raises(ValueError, match="sha256"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", (wrong_hash,))

    wrong_rows = KpiUnitBundleRef(
        prepared_relative_path=valid.prepared_relative_path,
        size=valid.size,
        sha256=valid.sha256,
        row_count=2,
    )
    with pytest.raises(ValueError, match="row_count"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", (wrong_rows,))

    symlink = tmp_path / "prepared" / "rule.bundle" / "link.jsonl"
    symlink.parent.mkdir(parents=True, exist_ok=True)
    symlink.symlink_to(tmp_path / valid.prepared_relative_path)
    link_ref = KpiUnitBundleRef(
        prepared_relative_path="prepared/rule.bundle/link.jsonl",
        size=valid.size,
        sha256=valid.sha256,
        row_count=1,
    )
    with pytest.raises(ValueError, match="普通文件"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", (link_ref,))

    too_many = tuple(
        KpiUnitBundleRef(
            prepared_relative_path=f"prepared/rule.bundle/item-{index:02d}.jsonl",
            size=1,
            sha256="0" * 64,
            row_count=0,
        )
        for index in range(65)
    )
    with pytest.raises(ValueError, match="64"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", too_many)

    def fake_verify(_root: Path, ref: KpiUnitBundleRef) -> tuple[int, int]:
        return ref.size, ref.row_count

    monkeypatch.setattr(unit_runtime, "_verify_bundle_file", fake_verify)
    huge_size = tuple(
        KpiUnitBundleRef(
            prepared_relative_path=f"prepared/rule.bundle/item-{index:02d}.jsonl",
            size=1024**3,
            sha256="0" * 64,
            row_count=1,
        )
        for index in range(5)
    )
    with pytest.raises(ValueError, match="4 GiB"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", huge_size)

    huge_rows = tuple(
        KpiUnitBundleRef(
            prepared_relative_path=f"prepared/rule.bundle/item-{index:02d}.jsonl",
            size=1,
            sha256="0" * 64,
            row_count=10_000_000,
        )
        for index in range(3)
    )
    with pytest.raises(ValueError, match="20,000,000|20000000"):
        unit_runtime.validate_bundle_refs(tmp_path, "rule.bundle", huge_rows)
