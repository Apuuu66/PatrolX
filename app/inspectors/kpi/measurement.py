"""kpi.measurement_units：046 测量单元与指标判定入口。

prepare 冻结文件归属、候选与指标；inspect 只消费快照。空库或候选未确认时
任务明确跳过，而不是伪装为通过。
"""

from __future__ import annotations

from typing import Any

from app.inspectors.base import Inspector, PrepareSpec
from app.inspectors.registry import registry
from app.models.kpi import TaskKpiStatus
from app.models.schemas import Priority, RuleCategory, RuleStatus, Severity
from app.services.executor import RuleContext, make_result
from app.services.kpi.cache import kpi_asset_signature
from app.services.kpi.evaluator import evaluate_snapshot
from app.services.kpi.snapshot import RULE_VERSION, build_snapshot, load_snapshot

inspector = Inspector(
    code="kpi.measurement_units",
    name="KPI 测量单元检查",
    category=RuleCategory.KPI,
    severity=Severity.MEDIUM,
    priority=Priority.P1,
    rule_version=RULE_VERSION,
    description="按测量单元冻结 KPI 输入并执行可配置阈值判定",
    recommendation="先确认候选测量单元，再为需要判定的指标配置阈值",
    source_refs=["kpi_all"],
    run_on_no_match=True,
    outputs_metrics=[
        {"key": "matched_units", "label": "匹配单元数", "unit": "个"},
        {"key": "files_matched", "label": "匹配文件数", "unit": "个"},
        {"key": "files_pending_candidate", "label": "待确认文件数", "unit": "个"},
        {"key": "new_metrics", "label": "新登记指标数", "unit": "个"},
        {"key": "judged_metrics", "label": "判定指标数", "unit": "个"},
        {"key": "display_only_metrics", "label": "仅展示指标数", "unit": "个"},
    ],
    prepare=PrepareSpec(
        code="prepare.kpi.measurement_units",
        owner_code="kpi.measurement_units",
        run=None,
        cache_signature=kpi_asset_signature,
    ),
)


def _prepare(ctx: RuleContext) -> str:
    """执行任务快照冻结。"""
    ne_type = str(ctx.product or "").upper()
    if not ne_type:
        raise ValueError("KPI 巡检缺少任务网元类型")
    build_snapshot(
        task_id=ctx.task_id,
        data_dir=ctx.data_dir,
        prepared_dir=ctx.prepared_dir,
        paths=list(ctx.files),
        ne_type=ne_type,
    )
    return "REBUILT"


def _status(value: TaskKpiStatus) -> RuleStatus:
    """KPI 领域状态收敛到通用规则状态；无可用判定值按 skip 展示。"""
    if value is TaskKpiStatus.NO_DATA:
        return RuleStatus.SKIP
    return RuleStatus(value.value)


def _run(ctx: RuleContext) -> Any:
    """按冻结快照返回本故事阶段的占位结果；不允许空输入通过。"""
    try:
        snapshot = load_snapshot(ctx.prepared_dir)
    except Exception as exc:
        return make_result(
            inspector,
            status=RuleStatus.ERROR,
            summary="KPI 快照不可读取",
            skip_reason=None,
            duration_ms=0,
            metadata={"error": str(exc)},
        )

    evaluation = evaluate_snapshot(snapshot, ctx.data_dir)
    evaluation_summary = evaluation.summary

    metadata: dict[str, Any] = {
        "kpi_summary": evaluation_summary.model_dump(mode="json", by_alias=True),
        "snapshot_format_config_sha256": snapshot.format_config_sha256,
        "kpi_counts": snapshot.counts.model_dump(mode="json"),
    }
    if not snapshot.units:
        summary_text = "没有可用测量单元，等待导入或确认候选"
        metrics = [
            {"key": "matched_units", "label": "匹配单元数", "value": 0, "unit": "个"},
            {
                "key": "files_matched",
                "label": "匹配文件数",
                "value": evaluation_summary.counts.files_matched,
                "unit": "个",
            },
            {
                "key": "files_pending_candidate",
                "label": "待确认文件数",
                "value": evaluation_summary.counts.files_pending_candidate,
                "unit": "个",
            },
            {"key": "new_metrics", "label": "新登记指标数", "value": 0, "unit": "个"},
            {"key": "judged_metrics", "label": "判定指标数", "value": 0, "unit": "个"},
            {"key": "display_only_metrics", "label": "仅展示指标数", "value": 0, "unit": "个"},
        ]
        return make_result(
            inspector,
            status=_status(TaskKpiStatus.SKIP),
            summary=summary_text,
            skip_reason="没有可用测量单元，请先导入或确认候选",
            metrics=metrics,
            metadata=metadata,
        )

    judged_metrics = sum(unit.judged_metrics for unit in evaluation_summary.units)
    display_only_metrics = sum(unit.display_only_metrics for unit in evaluation_summary.units)
    if judged_metrics == 0:
        return make_result(
            inspector,
            status=_status(TaskKpiStatus.SKIP),
            summary=f"测量单元已匹配：{len(snapshot.units)} 个；{display_only_metrics} 个指标未配置阈值，仅展示",
            skip_reason="threshold_judgment_not_ready",
            metrics=[
                {"key": "matched_units", "label": "匹配单元数", "value": len(snapshot.units), "unit": "个"},
                {
                    "key": "files_matched",
                    "label": "匹配文件数",
                    "value": evaluation_summary.counts.files_matched,
                    "unit": "个",
                },
                {
                    "key": "files_pending_candidate",
                    "label": "待确认文件数",
                    "value": evaluation_summary.counts.files_pending_candidate,
                    "unit": "个",
                },
                {
                    "key": "new_metrics",
                    "label": "新登记指标数",
                    "value": evaluation_summary.counts.new_metrics,
                    "unit": "个",
                },
                {"key": "judged_metrics", "label": "判定指标数", "value": judged_metrics, "unit": "个"},
                {"key": "display_only_metrics", "label": "仅展示指标数", "value": display_only_metrics, "unit": "个"},
            ],
            metadata=metadata,
        )

    metrics = [
        {"key": "matched_units", "label": "匹配单元数", "value": len(evaluation_summary.units), "unit": "个"},
        {"key": "files_matched", "label": "匹配文件数", "value": evaluation_summary.counts.files_matched, "unit": "个"},
        {
            "key": "files_pending_candidate",
            "label": "待确认文件数",
            "value": evaluation_summary.counts.files_pending_candidate,
            "unit": "个",
        },
        {"key": "new_metrics", "label": "新登记指标数", "value": evaluation_summary.counts.new_metrics, "unit": "个"},
        {"key": "judged_metrics", "label": "判定指标数", "value": judged_metrics, "unit": "个"},
        {"key": "display_only_metrics", "label": "仅展示指标数", "value": display_only_metrics, "unit": "个"},
    ]
    rule_status = _status(evaluation_summary.rule_status)
    return make_result(
        inspector,
        status=rule_status,
        summary=f"KPI 判定完成：{evaluation_summary.rule_status.value}",
        skip_reason=(
            evaluation_summary.skip_reason
            or ("threshold_judgment_not_ready" if rule_status is RuleStatus.SKIP else None)
        ),
        metrics=metrics,
        metadata=metadata,
    )


inspector.prepare.run = _prepare
inspector.run = _run
registry.register(inspector)


if __name__ == "__main__":
    from app.cli import run_single_rule

    run_single_rule(inspector.code)
