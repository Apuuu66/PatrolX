import { Card, Collapse, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import type { KpiMetricResult } from "../../../api/kpi046";
import { formatKpiValue, kpiStatusMeta } from "./kpiDisplay";
import { KpiSamplingTimeline } from "./KpiSamplingTimeline";
import type { KpiTimelineResponse } from "../../../api/kpi046";

type Props = {
  ignoredCount: number;
  metrics: KpiMetricResult[];
  timeline: KpiTimelineResponse | null;
};

export function KpiCollapsedSections({ ignoredCount, metrics, timeline }: Props) {
  const displayMetrics = metrics.filter((metric) => !metric.threshold || metric.status === "pass");
  const columns: ColumnsType<KpiMetricResult> = [
    { title: "指标", dataIndex: "display_name", key: "display_name" },
    {
      title: "状态",
      dataIndex: "status",
      width: 100,
      render: (value: KpiMetricResult["status"]) => {
        const meta = kpiStatusMeta(value);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "最近值",
      dataIndex: "latest_value",
      width: 120,
      render: (value: number | null | undefined) => formatKpiValue(value),
    },
  ];

  return (
    <Card title="仅展示指标与采样概况" className="task-detail-panel" data-testid="kpi-collapsed-sections">
      <Collapse
        items={[
          {
            key: "display",
            label: `仅展示指标（${displayMetrics.length}）${ignoredCount > 0 ? ` · 已忽略 ${ignoredCount} 个` : ""}`,
            children: displayMetrics.length ? (
              <Table<KpiMetricResult>
                rowKey="metric_id"
                columns={columns}
                dataSource={displayMetrics}
                pagination={false}
                size="small"
              />
            ) : (
              <Typography.Text type="secondary">无仅展示指标</Typography.Text>
            ),
          },
          {
            key: "sampling",
            label: "采样概况",
            children: <KpiSamplingTimeline timeline={timeline} />,
          },
        ]}
      />
    </Card>
  );
}
