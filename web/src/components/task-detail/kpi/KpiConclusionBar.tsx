import { Card, Typography } from "antd";
import type { KpiTaskSummary, KpiTaskSummaryUnit } from "../../../api/kpi046";
import { formatKpiTime } from "./kpiDisplay";

const TASK_STATUS_META: Record<string, { label: string; className: string; text: string }> = {
  pass: { label: "整体通过", className: "pass", text: "本次判定范围内无失败、无告警" },
  warn: { label: "整体告警", className: "warn", text: "存在告警指标，请按严重程度确认" },
  fail: { label: "整体失败", className: "fail", text: "存在失败指标，请立即关注失败项" },
  no_data: { label: "无 KPI 数据", className: "no-data", text: "本次任务没有可判定的 KPI 数据" },
  skip: { label: "已跳过", className: "skip", text: "本任务未执行 KPI 巡检" },
};

type Props = {
  summary: KpiTaskSummary;
  unit?: KpiTaskSummaryUnit | null;
};

export function KpiConclusionBar({ summary, unit }: Props) {
  const status = TASK_STATUS_META[summary.rule_status] ?? TASK_STATUS_META.no_data;
  const judged = unit?.judged_metrics ?? summary.judged_metrics;
  const displayOnly = unit?.display_only_metrics ?? summary.display_only_metrics;
  const sampleRows = unit?.sample_rows ?? summary.sample_rows;
  const unreliable = unit?.unreliable_rows ?? summary.unreliable_rows;
  const statusCards = [
    {
      label: "失败指标",
      value: unit?.fail_metrics ?? summary.fail_metrics,
      hint: (unit?.fail_metrics ?? summary.fail_metrics) === 0 ? "失败必须为 0" : "达到失败阈值",
      className: "fail",
    },
    {
      label: "告警指标",
      value: unit?.warn_metrics ?? summary.warn_metrics,
      hint: (unit?.warn_metrics ?? summary.warn_metrics) === 0 ? "无阈值命中" : "达到告警阈值",
      className: "warn",
    },
    {
      label: "业务判定",
      value: judged,
      hint: `共 ${judged + displayOnly} 个可展示指标`,
      className: "judged",
    },
    {
      label: "不可靠",
      value: unreliable,
      hint: "保留证据，不影响业务结论",
      className: "unreliable",
    },
    {
      label: "采样范围",
      value: sampleRows,
      hint: `共 ${summary.counts?.files_matched ?? 0} 个匹配文件`,
      className: "sample",
    },
  ];

  return (
    <Card className="task-detail-panel kpi-conclusion-hero" data-testid="kpi-conclusion-bar">
      <div className="kpi-conclusion-head">
        <div className="kpi-conclusion-title">
          <h1>KPI 巡检结果</h1>
          <span className={`kpi-status-pill ${status.className}`}>
            <i aria-hidden />
            {status.label}
          </span>
        </div>
        <Typography.Text type="secondary" className="kpi-conclusion-meta">
          网元类型 {summary.network_element_type || "—"}
          {unit ? ` · 测量单元 ${unit.name}` : ""}
          {unit ? ` · ${unit.period_minutes} 分钟周期` : ""}
          · {formatKpiTime(unit?.window_start ?? summary.window_start)} – {formatKpiTime(unit?.window_end ?? summary.window_end)}
        </Typography.Text>
        <div className="kpi-conclusion-rule">
          <code>rule: kpi.measurement_units</code>
          <span>由任务规则结果承载，不单独创建页签</span>
        </div>
      </div>
      <div className="kpi-status-cards" data-testid="kpi-status-cards">
        {statusCards.map((card) => (
          <div key={card.label} className={`kpi-status-card ${card.className}`}>
            <span className="kpi-status-label">{card.label}</span>
            <strong>{card.value}</strong>
            <span className="kpi-status-hint">{card.hint}</span>
          </div>
        ))}
      </div>
    </Card>
  );
}
