import { Button, Card, Select, Space, Table, Tag } from "antd";
import type { ColumnsType } from "antd/es/table";
import { useMemo, useState } from "react";
import type { KpiMetricResult, MetricStatus } from "../../../api/kpi046";
import { formatKpiThreshold, formatKpiTime, formatKpiValue, KPI_STATUS_META, kpiStatusMeta, KPI_STATUS_ORDER } from "./kpiDisplay";
import { KpiMetricEvidenceDrawer } from "./KpiMetricEvidenceDrawer";

type Props = {
  ignoredCount: number;
  loading?: boolean;
  metrics: KpiMetricResult[];
  tags: string[];
  onOpenTrend: (metric: KpiMetricResult) => void;
};

export function KpiJudgedMetricsTable({ ignoredCount, loading, metrics, tags, onOpenTrend }: Props) {
  const [status, setStatus] = useState<MetricStatus | null>(null);
  const [tagId, setTagId] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<KpiMetricResult | null>(null);

  const visible = useMemo(() => {
    return [...metrics]
      .filter((metric) => !status || metric.status === status)
      .filter((metric) => !tagId || (metric.tags ?? []).some((tag) => tag.tag_id === tagId))
      .sort((left, right) => (KPI_STATUS_ORDER[left.status] ?? 9) - (KPI_STATUS_ORDER[right.status] ?? 9) || left.display_name.localeCompare(right.display_name));
  }, [metrics, status, tagId]);

  const columns: ColumnsType<KpiMetricResult> = [
    { title: "指标", dataIndex: "display_name", key: "display_name" },
    {
      title: "状态",
      dataIndex: "status",
      width: 96,
      filters: Array.from(new Set(metrics.map((metric) => metric.status))).map((value) => ({ text: KPI_STATUS_META[value]?.label ?? value, value })),
      onFilter: (value, metric) => metric.status === value,
      render: (value: MetricStatus) => {
        const meta = kpiStatusMeta(value);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "最差值",
      dataIndex: "worst_value",
      width: 105,
      render: (value: number | null | undefined) => formatKpiValue(value),
    },
    {
      title: "阈值",
      key: "threshold",
      width: 180,
      render: (_: unknown, metric: KpiMetricResult) => formatKpiThreshold(metric.threshold),
    },
    {
      title: "最差时间",
      dataIndex: "worst_time",
      width: 150,
      render: (value: string | null | undefined) => formatKpiTime(value),
    },
    {
      title: "不可靠/缺失",
      key: "counts",
      width: 130,
      render: (_: unknown, metric: KpiMetricResult) => `${metric.unreliable_rows} / ${metric.missing_rows}`,
    },
    {
      title: "标签",
      key: "tags",
      width: 150,
      render: (_: unknown, metric: KpiMetricResult) => (
        <Space size={4} wrap>
          {(metric.tags ?? []).map((tag) => <Tag key={tag.tag_id} color={tag.color ?? "blue"}>{tag.name}</Tag>)}
        </Space>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 125,
      render: (_: unknown, metric: KpiMetricResult) => (
        <Space size={4}>
          <Button size="small" onClick={() => setEvidence(metric)}>证据</Button>
          <Button size="small" type="link" onClick={() => onOpenTrend(metric)}>趋势</Button>
        </Space>
      ),
    },
  ];

  return (
    <Card
      title={(
        <span className="kpi-card-title">
          全部判定指标
          <span className="kpi-count-badge">{metrics.length} 项</span>
          {metrics.every((metric) => metric.status === "pass") && <span className="kpi-safe-pill">全部通过</span>}
        </span>
      )}
      className="task-detail-panel"
      data-testid="kpi-judged-metrics-table"
      extra={<span className="kpi-card-extra">{ignoredCount > 0 ? `已忽略 ${ignoredCount} 个 · ` : ""}状态优先 · 失败 → 告警 → 不可靠 → 通过</span>}
    >
      <Space className="kpi-table-filter" style={{ marginBottom: 12 }} wrap>
        <Select
          allowClear
          placeholder="状态筛选"
          style={{ minWidth: 130 }}
          value={status ?? undefined}
          onChange={(value) => setStatus(value ?? null)}
          options={Array.from(new Set(metrics.map((metric) => metric.status))).map((value) => ({ value, label: kpiStatusMeta(value).label }))}
        />
        <Select
          allowClear
          placeholder="标签筛选"
          style={{ minWidth: 150 }}
          value={tagId ?? undefined}
          onChange={(value) => setTagId(value ?? null)}
          options={tags.map((tag) => ({ value: tag, label: tag }))}
        />
      </Space>
      <Table<KpiMetricResult>
        rowKey="metric_id"
        columns={columns}
        dataSource={visible}
        loading={loading}
        pagination={{ pageSize: 10, showSizeChanger: false }}
        size="small"
      />
      <KpiMetricEvidenceDrawer metric={evidence} onClose={() => setEvidence(null)} />
    </Card>
  );
}
