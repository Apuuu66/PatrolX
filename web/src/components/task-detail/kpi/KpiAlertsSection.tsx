import { Button, Card, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import type { KpiAlertItem } from "../../../api/kpi046";
import { formatKpiThreshold, formatKpiTime, formatKpiValue, kpiStatusMeta } from "./kpiDisplay";

type Props = {
  alerts: KpiAlertItem[];
  onOpenTrend: (unitCode: string, metricId: string) => void;
};

export function KpiAlertsSection({ alerts, onOpenTrend }: Props) {
  const columns: ColumnsType<KpiAlertItem> = [
    {
      title: "状态",
      dataIndex: "status",
      width: 88,
      render: (value: KpiAlertItem["status"]) => {
        const meta = kpiStatusMeta(value);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    { title: "指标", dataIndex: "display_name", key: "display_name" },
    {
      title: "单元",
      dataIndex: "unit_name",
      key: "unit_name",
      ellipsis: true,
    },
    {
      title: "最差值",
      dataIndex: "worst_value",
      width: 110,
      render: (value: number | null | undefined) => formatKpiValue(value),
    },
    {
      title: "阈值",
      key: "threshold",
      width: 180,
      render: (_: unknown, item: KpiAlertItem) => formatKpiThreshold(item.threshold),
    },
    {
      title: "发生时间",
      dataIndex: "worst_time",
      width: 150,
      render: (value: string | null | undefined) => formatKpiTime(value),
    },
    {
      title: "操作",
      key: "trend",
      width: 82,
      render: (_: unknown, item: KpiAlertItem) => (
        <Button
          size="small"
          data-testid={`kpi-alert-trend-${item.metric_id}`}
          onClick={() => onOpenTrend(item.unit_code, item.metric_id)}
        >
          趋势
        </Button>
      ),
    },
  ];

  return (
    <Card title="失败与告警" className="task-detail-panel" data-testid="kpi-alerts-section">
      {alerts.length === 0 ? (
        <Typography.Text type="secondary">本次判定范围内无失败、无告警</Typography.Text>
      ) : (
        <Table<KpiAlertItem>
          rowKey={(item) => `${item.unit_code}-${item.metric_id}`}
          columns={columns}
          dataSource={alerts}
          pagination={false}
          size="small"
        />
      )}
    </Card>
  );
}
