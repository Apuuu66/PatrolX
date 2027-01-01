import { lazy, Suspense } from "react";
import { Card, Col, Row, Typography } from "antd";
import { Table } from "./ResizableTable";
import type { components } from "../api/client";

type Metric = components["schemas"]["Metric"];

const MetricTrendChart = lazy(() => import("./MetricTrendChart"));

function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

const COUNT_FORMAT = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

/** 指标值展示：数值加千分位，其余按字符串。 */
function formatMetricValue(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) ? COUNT_FORMAT.format(value) : String(value);
}

export function MetricPanel({
  metrics,
  showAllColumns = false,
  compact = false,
}: {
  metrics: Metric[];
  /** 证据面板的"显示全部列"开关；默认精简列（FR-022）。 */
  showAllColumns?: boolean;
  /**
   * 紧凑表格模式：规则已有结构化证据面板时使用，避免大数字卡片与面板重复、同一页出现两组等权数字。
   * 指标表默认精简列（指标 / 值 / 单位），"显示全部列"时追加阈值列。
   */
  compact?: boolean;
}) {
  if (!metrics?.length) {
    return <Typography.Text type="secondary">无指标数据</Typography.Text>;
  }

  const scalar = metrics.filter((m) => !m.series || m.series.length === 0);
  const trend = metrics.filter((m) => m.series && m.series.length > 0);

  if (compact) {
    return (
      <div>
        <MetricTable metrics={scalar} showAllColumns={showAllColumns} />
        {trend.map((m) => (
          <Suspense key={m.key} fallback={<Card size="small" loading style={{ marginTop: 12 }} />}>
            <MetricTrendChart metric={m} />
          </Suspense>
        ))}
      </div>
    );
  }

  return (
    <div>
      {scalar.length > 0 && (
        <Row gutter={[12, 12]}>
          {scalar.map((m) => (
            <Col key={m.key} xs={12} sm={8} md={6}>
              <Card size="small">
                <Typography.Text type="secondary">{m.label}</Typography.Text>
                <div style={{ fontSize: 24, fontWeight: 600, marginTop: 4 }}>
                  {String(m.value)}
                  {m.unit && <span style={{ fontSize: 13, color: "#8c8c8c", marginLeft: 4 }}>{m.unit}</span>}
                </div>
                {m.threshold && Object.keys(m.threshold).length > 0 && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    阈值 {JSON.stringify(m.threshold)}
                  </Typography.Text>
                )}
              </Card>
            </Col>
          ))}
        </Row>
      )}
      {trend.map((m) => (
        <Suspense key={m.key} fallback={<Card size="small" loading style={{ marginTop: 12 }} />}>
          <MetricTrendChart metric={m} />
        </Suspense>
      ))}
      {metrics.every((m) => !isNumber(m.value)) && (
        <MetricTable metrics={metrics} showAllColumns={showAllColumns} />
      )}
    </div>
  );
}

function MetricTable({ metrics, showAllColumns }: { metrics: Metric[]; showAllColumns: boolean }) {
  const rows = metrics.map((m) => ({
    key: m.key,
    label: m.label,
    value: formatMetricValue(m.value),
    unit: m.unit ?? "-",
    threshold: m.threshold ? JSON.stringify(m.threshold) : "-",
  }));
  if (!rows.length) return null;
  const columns = [
    { title: "指标", key: "label", dataIndex: "label" },
    { title: "值", key: "value", dataIndex: "value" },
    { title: "单位", key: "unit", dataIndex: "unit" },
    ...(showAllColumns ? [{ title: "阈值", key: "threshold", dataIndex: "threshold" }] : []),
  ];
  return (
    <Table
      size="small"
      style={{ marginTop: 12 }}
      dataSource={rows}
      pagination={false}
      columns={columns}
    />
  );
}
