"""规则执行器：优先级顺序 + 源文件显式匹配 + 阶段内并行编排。

执行顺序固定为 EXTRACT → PREPARE → INSPECT → 收尾：EXTRACT 与收尾保持串行，
PREPARE / INSPECT 阶段内按 :class:`~app.services.parallel.ParallelPolicy` 决定
是否用固定并行度的进程池执行；阶段之间保留全局屏障。父进程是唯一的结果与日志写入者。
"""

import shutil
import time
from collections import Counter
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from app.core.metrics import RULES_TOTAL
from app.inspectors.base import Inspector, PrepareSpec
from app.inspectors.registry import RuleRegistry
from app.models.kpi_v7 import KpiUnitBundleRef
from app.models.schemas import RuleResult, RuleStatus
from app.services.extraction.manifest import read_manifest as read_manifest_v5
from app.services.kpi_v7 import selector
from app.services.kpi_v7.config_snapshot import load_config_snapshot
from app.services.parallel import STAGE_INSPECT, STAGE_PREPARE, ParallelPolicy, StageRunner, UnitPlan
from app.services.prepare import marker_path, rule_file_sha256
from app.services.scanning import validate_patterns
from app.services.unit_runtime import (
    PREPARE_FAILED,
    PREPARE_HIT,
    PREPARE_REBUILT,
    PREPARE_SKIP,
    RuleContext,
    UnitKind,
    UnitOutcome,
    UnitRequest,
    build_result,
    flush_logs,
    log_entry,
    make_result,
    run_inspect_call,
    validate_bundle_refs,
)

KPI_RULE_CODE = "kpi.measurement_units"

__all__ = [
    "Executor",
    "RuleContext",
    "RuleDependencyError",
    "build_no_match_reason",
    "make_result",
]

WORKER_RESULT_MISSING = "worker 未返回结果"


def build_no_match_reason(rule: Inspector, ctx: RuleContext) -> str:
    """构造无匹配跳过原因；只使用 manifest v5 的审计摘要，不回退扫描目录。"""
    manifest = read_manifest_v5(ctx.data_dir)
    profile = manifest["classification"]["profile"]
    config_fingerprint = manifest["classification"]["config_fingerprint"]
    ignored = manifest["ignored"]
    failures = manifest["failures"]
    ignored_reasons = Counter(str(item["reason"]) for item in ignored)
    failure_codes = Counter(str(item["error_code"]) for item in failures)

    def format_counts(counts: Counter[str]) -> str:
        return ", ".join(f"{key}={counts[key]}" for key in sorted(counts)) or "none"

    return (
        f"source_patterns 未匹配到文件: patterns={', '.join(rule.source_patterns or [])}；"
        f"profile={profile}；config={config_fingerprint}；"
        f"ignored={len(ignored)} ({format_counts(ignored_reasons)})；"
        f"failures={len(failures)} ({format_counts(failure_codes)})"
    )


class RuleDependencyError(ValueError):
    """执行规则前依赖门禁失败；携带稳定错误码与可展示详情。"""

    def __init__(self, code: str, message: str, *, detail: dict[str, Any]) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


class Executor:
    def __init__(
        self,
        registry: RuleRegistry,
        frozen_rule_codes: set[str] | frozenset[str] | None = None,
        *,
        policy: ParallelPolicy | None = None,
        worker_setup: Callable[[], None] | None = None,
    ) -> None:
        self.registry = registry
        self.frozen_rule_codes = frozenset(frozen_rule_codes) if frozen_rule_codes is not None else None
        self.collected: dict[str, RuleResult] = {}
        self.policy = policy or ParallelPolicy()
        self._worker_setup = worker_setup
        self.bundle_refs: dict[str, tuple[KpiUnitBundleRef, ...]] = {}

    def extract_plan(self) -> list[str]:
        """解压阶段计划：主包最先，其余 pkg.extract.* 按 code 排序。"""
        extract_codes = [code for code in self.registry.codes() if code.startswith("pkg.extract.")]
        return sorted(
            extract_codes,
            key=lambda code: (0 if code == "pkg.extract.main" else 1, code),
        )

    def _owner_in_scope(self, owner_code: str) -> bool:
        return self.frozen_rule_codes is None or owner_code in self.frozen_rule_codes

    def prepare_plan(self) -> list[str]:
        """prepare 阶段计划：owner priority → owner code → prepare code。"""
        return [prepare.code for owner, prepare in self.registry.prepares() if self._owner_in_scope(owner.code)]

    def inspect_plan(self) -> list[str]:
        """普通规则 inspect 计划：priority → code。"""
        return [rule.code for rule in self.registry.all() if not rule.hidden and self._owner_in_scope(rule.code)]

    def plan(self) -> list[str]:
        """兼容旧调用：返回 extract + inspect 的完整规则序列。"""
        return self.extract_plan() + self.inspect_plan()

    def assign_order(self, results: dict[str, RuleResult]) -> None:
        for index, code in enumerate(self.plan()):
            if code in results:
                results[code].execution_order = index

    def _matched_files(
        self,
        rule: Inspector,
        ctx: RuleContext,
        *,
        sink: list[dict[str, Any]] | None = None,
    ) -> list[Path]:
        """匹配规则源文件；sink 非空时规划期日志先进缓冲，由父进程按计划序 flush。"""
        if not rule.source_patterns:
            return []

        def emit(level: str, message: str, detail: dict[str, Any]) -> None:
            if sink is None:
                ctx.log(level, message, **detail)
            else:
                sink.append(log_entry(level, message, detail))

        catalog = ctx.ensure_catalog()
        for pattern in rule.source_patterns:
            try:
                validate_patterns([pattern])
            except ValueError as exc:
                emit(
                    "error",
                    "pattern_rejected",
                    {
                        "task_id": ctx.task_id,
                        "rule_code": rule.code,
                        "pattern": pattern,
                        "error": str(exc),
                    },
                )
                raise
        return catalog.match(rule.source_patterns)

    @staticmethod
    def _matched_bytes(ctx: RuleContext, files: Sequence[Path]) -> int:
        """匹配文件字节总量；用于并行阈值判定与阶段可观测。"""
        total = 0
        for relative in files:
            try:
                total += (ctx.data_dir / relative).stat().st_size
            except OSError:
                continue
        return total

    def _no_match_reason(self, rule: Inspector, ctx: RuleContext) -> str:
        """兼容内部调用；统一使用 manifest v5 审计原因构造。"""
        return build_no_match_reason(rule, ctx)

    def _kpi_selected_files(self, code: str, ctx: RuleContext) -> list[Path] | None:
        """KPI 规则接入冻结 selector；未冻结配置时保持既有匹配行为。"""
        if code != KPI_RULE_CODE:
            return None
        snapshot_path = ctx.prepared_dir / code / "config-snapshot.json"
        if not snapshot_path.is_file():
            return None
        snapshot = load_config_snapshot(snapshot_path)
        selections = selector.select_measurement_units(snapshot, ctx.ensure_catalog(), task_id=ctx.task_id)
        selected: list[Path] = []
        for result in selections.values():
            if result.selection is None:
                continue
            selected.extend(Path(item.relative_path) for item in result.selection.source_files)
        return sorted(set(selected), key=lambda path: path.as_posix())

    def _plan_prepare(
        self,
        owner: Inspector,
        prepare: PrepareSpec,
        ctx: RuleContext,
        *,
        force_rebuild: bool = False,
    ) -> UnitPlan:
        """规划一个私有 prepare：匹配文件、缓存命中判定与载荷组装。"""
        plan = UnitPlan(unit_kind=UnitKind.PREPARE, code=prepare.code, owner_code=owner.code)
        force_rebuild = force_rebuild or owner.code == KPI_RULE_CODE
        try:
            matched = self._matched_files(owner, ctx, sink=plan.logs)
        except ValueError:
            plan.prepare_state = PREPARE_FAILED
            ctx.prepare_states[owner.code] = PREPARE_FAILED
            return plan
        if not matched:
            plan.prepare_state = PREPARE_SKIP
            ctx.prepare_states[owner.code] = PREPARE_SKIP
            plan.logs.append(
                log_entry(
                    "info",
                    "prepare_skip",
                    {
                        "task_id": ctx.task_id,
                        "rule_code": owner.code,
                        "prepare_code": prepare.code,
                        "reason": "未发现匹配源文件",
                        "prepare_state": PREPARE_SKIP,
                    },
                )
            )
            return plan

        # KPI 范围由 selector 在快照冻结后收敛；prepare 规划不得为并行阈值
        # 触盘 source_patterns 覆盖的范围外 CSV。
        if owner.code != KPI_RULE_CODE:
            plan.matched_bytes = self._matched_bytes(ctx, matched)
        marker = marker_path(ctx, owner.code)
        expected_sha256 = rule_file_sha256(owner)
        if not force_rebuild and marker.exists() and marker.read_text(encoding="utf-8") == expected_sha256:
            plan.prepare_state = PREPARE_HIT
            ctx.prepare_states[owner.code] = PREPARE_HIT
            plan.logs.append(
                log_entry(
                    "info",
                    "prepare_cache_hit",
                    {
                        "task_id": ctx.task_id,
                        "rule_code": owner.code,
                        "prepare_code": prepare.code,
                        "prepare_state": PREPARE_HIT,
                    },
                )
            )
            return plan

        owner_dir = ctx.prepared_dir / owner.code
        shutil.rmtree(owner_dir, ignore_errors=True)
        owner_dir.mkdir(parents=True, exist_ok=True)
        plan.request = UnitRequest(
            unit_kind=UnitKind.PREPARE,
            code=prepare.code,
            owner_code=owner.code,
            task_id=ctx.task_id,
            data_dir=str(ctx.data_dir),
            prepared_dir=str(ctx.prepared_dir),
            files=tuple(path.as_posix() for path in matched),
            product=str(ctx.product) if ctx.product is not None else None,
            package_kind=ctx.package_kind.value,
        )
        return plan

    def _finish_prepare(self, ctx: RuleContext, plan: UnitPlan, outcome: UnitOutcome) -> None:
        """prepare 结束后由父进程写缓存 marker 与状态：worker 不写任何结果产物。"""
        if outcome.prepare_state == PREPARE_REBUILT:
            owner = self.registry.get(plan.owner_code)
            if plan.owner_code != KPI_RULE_CODE:
                marker_path(ctx, plan.owner_code).write_text(rule_file_sha256(owner), encoding="utf-8")
            ctx.prepare_states[plan.owner_code] = PREPARE_REBUILT
            ctx.log(
                "info",
                "prepare_cache_rebuild",
                task_id=ctx.task_id,
                rule_code=plan.owner_code,
                prepare_code=plan.code,
                prepare_state=PREPARE_REBUILT,
            )
            return
        ctx.prepare_states[plan.owner_code] = PREPARE_FAILED

    def _plan_inspect(self, code: str, ctx: RuleContext) -> UnitPlan:
        """规划一条规则：prepare 状态短路、源文件匹配、skip 原因与载荷组装。"""
        rule = self.registry.get(code)
        plan = UnitPlan(unit_kind=UnitKind.INSPECT, code=code, owner_code=code)
        prepare_state = ctx.prepare_states.get(rule.code) if rule.prepare is not None else None
        plan.prepare_state = prepare_state
        if prepare_state in {PREPARE_SKIP, PREPARE_FAILED}:
            summary = "预处理未就绪" if prepare_state == PREPARE_FAILED else "未发现匹配源文件"
            if prepare_state == PREPARE_FAILED:
                plan.logs.append(
                    log_entry(
                        "info",
                        "inspect_skip_prepare_not_ready",
                        {
                            "task_id": ctx.task_id,
                            "rule_code": rule.code,
                            "prepare_state": prepare_state,
                        },
                    )
                )
            plan.short_circuit = build_result(
                rule,
                status=RuleStatus.SKIP,
                summary=summary,
                skip_reason="no_matching_files" if prepare_state == PREPARE_SKIP else summary,
                duration_ms=0,
            )
            return plan

        try:
            matched = self._matched_files(rule, ctx, sink=plan.logs)
            selected = self._kpi_selected_files(code, ctx)
            if selected is not None:
                selected_set = set(selected)
                matched = [path for path in matched if path in selected_set]
        except ValueError as exc:
            plan.short_circuit = build_result(
                rule,
                status=RuleStatus.ERROR,
                summary="source_patterns 执行异常",
                duration_ms=0,
                metadata={"error": str(exc)},
            )
            return plan

        # KPI 范围由 selector 在快照冻结后收敛；inspect 规划不得为并行阈值
        # 触盘 source_patterns 覆盖的范围外 CSV。
        if code != KPI_RULE_CODE:
            plan.matched_bytes = self._matched_bytes(ctx, matched)
        plan.logs.append(
            log_entry(
                "info",
                f"执行规则 {code}",
                {
                    "priority": rule.priority.value,
                    "version": rule.rule_version,
                    "matched_files": [path.as_posix() for path in matched],
                },
            )
        )
        if rule.source_patterns and not matched and not rule.run_on_no_match:
            plan.logs.append(
                log_entry(
                    "info",
                    "inspect_skip_no_match",
                    {
                        "task_id": ctx.task_id,
                        "rule_code": rule.code,
                        "source_patterns": rule.source_patterns,
                    },
                )
            )
            plan.short_circuit = build_result(
                rule,
                status=RuleStatus.SKIP,
                summary="未发现匹配源文件",
                skip_reason=self._no_match_reason(rule, ctx),
                duration_ms=0,
            )
            return plan

        plan.request = UnitRequest(
            unit_kind=UnitKind.INSPECT,
            code=code,
            owner_code=code,
            task_id=ctx.task_id,
            data_dir=str(ctx.data_dir),
            prepared_dir=str(ctx.prepared_dir),
            files=tuple(path.as_posix() for path in matched),
            prepare_state=prepare_state,
            product=str(ctx.product) if ctx.product is not None else None,
            package_kind=ctx.package_kind.value,
        )
        return plan

    def _bundle_ref_error(self, rule: Inspector, ctx: RuleContext, error: str) -> RuleResult:
        """把父进程 bundle 校验失败转为稳定单元 error。"""
        ctx.log("error", "bundle_ref_invalid", task_id=ctx.task_id, rule_code=rule.code, error=error)
        return build_result(
            rule,
            status=RuleStatus.ERROR,
            summary="bundle ref 校验失败",
            duration_ms=0,
            metadata={"error": f"bundle_ref_invalid: {error}"},
        )

    def _set_bundle_refs(
        self, rule: Inspector, ctx: RuleContext, refs: Sequence[KpiUnitBundleRef]
    ) -> RuleResult | None:
        """父进程校验并保存单个 inspect 单元的 bundle refs。"""
        try:
            verified = validate_bundle_refs(ctx.data_dir, rule.code, refs)
        except ValueError as exc:
            self.bundle_refs.pop(rule.code, None)
            return self._bundle_ref_error(rule, ctx, str(exc))
        self.bundle_refs[rule.code] = verified
        return None

    def _store_result(self, result: RuleResult, *, collect: bool = True) -> RuleResult:
        """结果收集与 RULES_TOTAL 自增只发生在父进程。"""
        if collect:
            self.collected[result.code] = result
        RULES_TOTAL.labels(rule=result.code, status=result.status.value).inc()
        return result

    def run_one(self, code: str, ctx: RuleContext, *, collect: bool = True) -> RuleResult:
        """父进程串行执行单个规则；EXTRACT、隐藏规则与单规则重跑都走这条路径。"""
        plan = self._plan_inspect(code, ctx)
        flush_logs(ctx, plan.logs)
        if plan.short_circuit is not None:
            return self._store_result(plan.short_circuit, collect=collect)
        rule = self.registry.get(code)
        ctx.files = [Path(item) for item in (plan.request.files if plan.request is not None else ())]
        ctx.bundle_refs.clear()
        logs: list[dict[str, Any]] = []
        started = time.monotonic()
        result = run_inspect_call(rule, ctx, logs, started)
        flush_logs(ctx, logs)
        validation_error = self._set_bundle_refs(rule, ctx, tuple(ctx.bundle_refs))
        if validation_error is not None:
            result = validation_error
        return self._store_result(result, collect=collect)

    def _stage_runner(self) -> StageRunner:
        return StageRunner(registry=self.registry, policy=self.policy, worker_setup=self._worker_setup)

    def run_all(self, ctx: RuleContext, after_extract: Callable[[], None] | None = None) -> dict[str, RuleResult]:
        """按 EXTRACT → PREPARE → INSPECT 固定屏障执行任务；阶段内最多 4 进程并行。"""
        results: dict[str, RuleResult] = {}
        for code in self.extract_plan():
            result = self.run_one(code, ctx)
            results[code] = result

        failed_units = [code for code in self.extract_plan() if results[code].status == RuleStatus.ERROR]
        if failed_units:
            ctx.log(
                "error",
                "解压失败，阻断 prepare 和 inspect",
                task_id=ctx.task_id,
                failed_units=failed_units,
            )
            return results

        if after_extract is not None:
            after_extract()

        try:
            ctx.ensure_catalog()
        except Exception as exc:  # noqa: BLE001 - 构建清单异常必须保留原因并继续传播
            ctx.log("error", "catalog_error", task_id=ctx.task_id, error=str(exc))
            raise

        runner = self._stage_runner()
        try:
            prepare_plans = [
                self._plan_prepare(owner, prepare, ctx)
                for owner, prepare in self.registry.prepares()
                if self._owner_in_scope(owner.code)
            ]
            runner.run_stage(STAGE_PREPARE, prepare_plans, ctx, on_outcome=partial(self._finish_prepare, ctx))
            inspect_plans = [self._plan_inspect(code, ctx) for code in self.inspect_plan()]
            outcomes = runner.run_stage(STAGE_INSPECT, inspect_plans, ctx)
        finally:
            runner.close()

        for plan, outcome in zip(inspect_plans, outcomes, strict=True):
            rule = self.registry.get(plan.code)
            result = plan.short_circuit if outcome is None else outcome.result
            if result is None:
                result = build_result(
                    rule,
                    status=RuleStatus.ERROR,
                    summary="规则执行异常",
                    duration_ms=0,
                    metadata={"error": WORKER_RESULT_MISSING},
                )
            if outcome is not None and outcome.result is result:
                validation_error = self._set_bundle_refs(rule, ctx, outcome.bundle_refs)
                if validation_error is not None:
                    result = validation_error
            results[plan.code] = self._store_result(result)
        return results

    def _ensure_extraction_site(self, ctx: RuleContext) -> None:
        """单规则重跑前只经生产主包单元确保证据现场与 v5 复用矩阵。"""
        if ctx.package_path is None or not ctx.package_path.exists():
            return
        main_code = "pkg.extract.main"
        if main_code not in self.registry.codes():
            return
        result = self.run_one(main_code, ctx, collect=False)
        if result.status == RuleStatus.ERROR:
            raise ValueError(f"单规则重跑前主包解压失败: {result.summary or 'pkg.extract.main error'}")

    def ensure_rule_dependencies(self, code: str, ctx: RuleContext) -> None:
        """确保普通规则执行前的解压与分类 catalog 门禁一致通过。"""
        if code.startswith("pkg.extract."):
            return
        try:
            self._ensure_extraction_site(ctx)
        except Exception as exc:  # noqa: BLE001 - 统一转换为稳定依赖错误
            raise RuleDependencyError(
                "extraction_failed",
                f"规则依赖的主包解压失败: {exc}",
                detail={"failed_units": ["pkg.extract.main"], "error": str(exc)},
            ) from exc

        classification_code = "pkg.extract.classification"
        if classification_code in self.registry.codes():
            classification = self.run_one(classification_code, ctx, collect=False)
            if classification.status == RuleStatus.ERROR:
                raise RuleDependencyError(
                    "classification_error",
                    f"解压分类门禁失败，阻断执行: failed_units=[{classification_code}] | "
                    f"{classification.summary or 'classification error'}",
                    detail={
                        "failed_units": [classification_code],
                        "classification": classification.model_dump(mode="json"),
                    },
                )
        try:
            ctx.ensure_catalog()
        except Exception as exc:  # noqa: BLE001 - catalog 异常必须保留稳定错误详情
            raise RuleDependencyError(
                "catalog_build_failed",
                f"catalog 构建失败: {exc}",
                detail={"failed_units": [classification_code], "error": str(exc)},
            ) from exc

    def run_rule_with_deps(
        self,
        code: str,
        ctx: RuleContext,
        *,
        force_prepare_rebuild: bool = False,
    ) -> RuleResult:
        """单规则重跑：先保证解压现场与 owner prepare 就绪，再只执行目标 inspect。

        该路径永不建进程池（契约 C10），只改动目标规则的产物。
        """
        rule = self.registry.get(code)
        if not rule.hidden and not self._owner_in_scope(code):
            raise ValueError(f"规则不在任务冻结范围内: {code}")
        if code.startswith("pkg.extract."):
            return self.run_one(code, ctx)
        self.ensure_rule_dependencies(code, ctx)
        if rule.prepare is not None:
            runner = self._stage_runner()
            try:
                plan = self._plan_prepare(rule, rule.prepare, ctx, force_rebuild=force_prepare_rebuild)
                runner.run_single(plan, ctx, on_outcome=partial(self._finish_prepare, ctx))
            finally:
                runner.close()
        return self.run_one(code, ctx)

    def run_rule(self, code: str, ctx: RuleContext) -> RuleResult:
        return self.run_rule_with_deps(code, ctx)
