import { Card, Collapse, Flex, Tag, Typography } from "antd";
import type { KpiTaskSummary } from "../../../api/kpi046";
import { formatKpiTime } from "./kpiDisplay";

const TASK_STATUS_META: Record<string, { label: string; color: string }> = {
  pass: { label: "整体通过", color: "green" },
  warn: { label: "整体告警", color: "gold" },
  fail: { label: "整体失败", color: "red" },
  no_data: { label: "无 KPI 数据", color: "default" },
  skip: { label: "已跳过", color: "blue" },
};

export function KpiConclusionBar({ summary }: { summary: KpiTaskSummary }) {
  const status = TASK_STATUS_META[summary.rule_status] ?? TASK_STATUS_META.no_data;
  const conclusion =
    summary.rule_status === "pass"
      ? "本次判定范围内无失败、无告警"
      : `${summary.fail_metrics} 个指标失败、${summary.warn_metrics} 个指标告警`;
  const counts = [
    `失败 ${summary.fail_metrics} / 判定 ${summary.judged_metrics}`,
    `告警 ${summary.warn_metrics} / 判定 ${summary.judged_metrics}`,
    `判定 ${summary.judged_metrics} / ${summary.judged_metrics + summary.display_only_metrics}`,
    `不可靠 ${summary.unreliable_rows} / ${summary.sample_rows}`,
  ];

  return (
    <Card
      className="task-detail-panel"
      data-testid="kpi-conclusion-bar"
      styles={{ body: { paddingInline: 20 } }}
    >
      <Flex align="center" justify="space-between" gap={16} wrap>
        <Flex align="center" gap={12} wrap>
          <Tag color={status.color}>{status.label}</Tag>
          <Typography.Text strong>{conclusion}</Typography.Text>
          {counts.map((count) => (
            <Typography.Text key={count} type="secondary">
              {count}
            </Typography.Text>
          ))}
        </Flex>
        <Typography.Text type="secondary">
          {formatKpiTime(summary.window_start)} – {formatKpiTime(summary.window_end)}
        </Typography.Text>
      </Flex>
      <Collapse
        ghost
        className="kpi-file-collapse"
        items={[
          {
            key: "files",
            label: "文件识别摘要",
            children: (
              <Typography.Text data-testid="kpi-file-summary">
                匹配单元 {summary.counts?.matched_units ?? 0} · 匹配文件 {summary.counts?.files_matched ?? 0} · 待确认{" "}
                {summary.counts?.files_pending_candidate ?? 0} · 新识别测量单元 {summary.counts?.new_candidates ?? 0} · 新登记指标{" "}
                {summary.counts?.new_metrics ?? 0}
              </Typography.Text>
            ),
          },
        ]}
      />
    </Card>
  );
}
