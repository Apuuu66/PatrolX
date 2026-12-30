import { Button, Card, Table, Tag, Typography } from "antd";
import { CheckCircleFilled } from "@ant-design/icons";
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
    { title: "单元", dataIndex: "unit_name", key: "unit_name", ellipsis: true },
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
    <Card
      title={(
        <span className="kpi-card-title">
          失败与告警
          {alerts.length === 0 && <span className="kpi-safe-pill">无风险</span>}
        </span>
      )}
      className="task-detail-panel"
      data-testid="kpi-alerts-section"
      extra={alerts.length === 0 ? undefined : <span className="kpi-card-extra">按严重程度优先展示</span>}
    >
      {alerts.length === 0 ? (
        <div className="kpi-empty-alert" data-testid="kpi-alerts-empty">
          <CheckCircleFilled />
          <div>
            <Typography.Text strong>最近两天未发现失败或告警</Typography.Text>
            <Typography.Text type="secondary">
              业务成功率保持在阈值内，失败响应为 0；不可靠周期已单独记录。
            </Typography.Text>
          </div>
        </div>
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
