import { Card, Flex, Select, Spin, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import * as echarts from "echarts";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  loadKpiTrend,
  type KpiMetricResult,
  type KpiTaskSummaryUnit,
  type KpiTrendResponse,
  type TrendAggregation,
  type TrendGranularity,
} from "../../../api/kpi046";
import { formatKpiThreshold, formatKpiTime, formatKpiValue, kpiStatusMeta, selectPreferredKpiMetric } from "./kpiDisplay";

type Props = {
  taskId: string;
  unit: KpiTaskSummaryUnit;
  metrics: KpiMetricResult[];
  metricId: string | null;
  periodMinutes: number;
  onMetricChange: (metricId: string) => void;
};

const AGGREGATION_LABELS: Record<TrendAggregation, string> = {
  sum: "求和",
  avg: "平均",
  max: "最大值",
  min: "最小值",
};

export function KpiTrendView({ taskId, unit, metrics, metricId, periodMinutes, onMetricChange }: Props) {
  const [trend, setTrend] = useState<KpiTrendResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [granularity, setGranularity] = useState<TrendGranularity>("hour");
  const [aggregation, setAggregation] = useState<TrendAggregation>("sum");
  const chartRef = useRef<HTMLDivElement | null>(null);

  const selectedMetric = metrics.find((metric) => metric.metric_id === metricId)
    ?? selectPreferredKpiMetric(metrics);
  const selectedMetricId = selectedMetric?.metric_id ?? null;

  useEffect(() => {
    if (metrics.length > 0 && selectedMetricId && metricId !== selectedMetricId) {
      onMetricChange(selectedMetricId);
    }
  }, [metricId, metrics.length, onMetricChange, selectedMetricId]);

  useEffect(() => {
    if (selectedMetric) {
      setAggregation((selectedMetric.threshold?.comparison === "below" ? "min" : selectedMetric.threshold?.comparison === "above" ? "max" : selectedMetric.column_name.includes("(%)") ? "min" : "sum") as TrendAggregation);
    }
  }, [selectedMetric?.metric_id, selectedMetric?.threshold?.comparison, selectedMetric?.column_name]);

  useEffect(() => {
    if (!selectedMetric) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    loadKpiTrend(taskId, unit.unit_code, selectedMetric.metric_id, {
      granularity: periodMinutes >= 60 ? "period" : granularity,
      aggregation,
    })
      .then((data) => {
        if (!cancelled) setTrend(data);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setTrend(null);
          setError(cause instanceof Error ? cause.message : "KPI 指标趋势加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [aggregation, granularity, selectedMetric?.metric_id, taskId, unit.unit_code, periodMinutes]);

  const option = useMemo(() => {
    const points = trend?.points ?? [];
    return {
      grid: { left: 42, right: 18, top: 28, bottom: 34 },
      tooltip: { trigger: "axis" },
      xAxis: {
        type: "category",
        data: points.map((point) => point.start_time.slice(5, 16).replace("T", " ")),
        boundaryGap: false,
      },
      yAxis: { type: "value", scale: true },
      series: [
        {
          name: trend?.display_name ?? selectedMetric?.display_name,
          type: "line",
          showSymbol: false,
          connectNulls: false,
          data: points.map((point) => point.value ?? null),
          markLine: trend?.threshold?.fail_value === null || trend?.threshold?.fail_value === undefined ? undefined : {
            symbol: "none",
            data: [{ yAxis: trend.threshold.fail_value, name: "失败阈值" }],
            lineStyle: { color: "#ff4d4f" },
          },
        },
      ],
    };
  }, [trend, selectedMetric?.display_name]);

  const dailyColumns: ColumnsType<NonNullable<KpiTrendResponse["daily"]>[number]> = [
    { title: "日期", dataIndex: "date", key: "date" },
    { title: "采样", dataIndex: "sample_rows", key: "sample_rows", width: 100 },
    { title: "周期", dataIndex: "period_count", key: "period_count", width: 100 },
    { title: "判定指标", dataIndex: "judged_metrics", key: "judged_metrics", width: 110 },
    { title: "失败周期", dataIndex: "fail_periods", key: "fail_periods", width: 110 },
  ];

  const meta = selectedMetric ? kpiStatusMeta(selectedMetric.status) : null;

  useEffect(() => {
    const node = chartRef.current;
    if (!node || !trend) return;
    const chart = echarts.init(node);
    chart.setOption(option);
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [option, trend]);

  return (
    <Card
      title="趋势分析"
      className="task-detail-panel"
      data-testid="kpi-trend-view"
      extra={(
        <Flex gap={8} wrap>
          <Select
            style={{ minWidth: 200 }}
            value={selectedMetric?.metric_id}
            onChange={onMetricChange}
            options={metrics.map((metric) => ({ value: metric.metric_id, label: metric.display_name }))}
          />
          {periodMinutes < 60 && (
            <Select
              style={{ width: 112 }}
              value={granularity}
              onChange={(value: TrendGranularity) => setGranularity(value)}
              options={[{ value: "hour", label: "小时" }, { value: "period", label: "原始周期" }]}
            />
          )}
          <Select
            style={{ width: 118 }}
            value={aggregation}
            onChange={(value: TrendAggregation) => setAggregation(value)}
            options={Object.entries(AGGREGATION_LABELS).map(([value, label]) => ({ value, label }))}
          />
        </Flex>
      )}
    >
      <div className="kpi-trend-meta">
        <Typography.Text type="secondary">
          {formatKpiTime(unit.window_start)} – {formatKpiTime(unit.window_end)} · 周期 {unit.period_minutes} 分钟
        </Typography.Text>
        {selectedMetric && meta ? (
          <Flex gap={8}>
            <Tag color={meta.color}>{meta.label}</Tag>
            <Typography.Text type="secondary">{formatKpiThreshold(selectedMetric.threshold)}</Typography.Text>
          </Flex>
        ) : null}
      </div>
      {error ? (
        <Typography.Paragraph type="danger" data-testid="kpi-trend-error">{error}</Typography.Paragraph>
      ) : loading ? (
        <div className="kpi-chart-loading"><Spin /></div>
      ) : trend ? (
        <div ref={chartRef} className="kpi-trend-chart" data-testid="kpi-trend-chart" />
      ) : (
        <Typography.Text type="secondary">无可绘制数据</Typography.Text>
      )}
      <div className="kpi-trend-stats">
        <div><span>峰值</span><strong>{formatKpiValue(trend?.peak?.value)}</strong></div>
        <div><span>均值</span><strong>{formatKpiValue(trend?.mean)}</strong></div>
        <div><span>最低值</span><strong>{formatKpiValue(trend?.lowest?.value)}</strong></div>
        <div><span>超出阈值</span><strong>{(trend?.fail_periods ?? 0) + (trend?.warn_periods ?? 0)} 个周期</strong></div>
      </div>
      <div className="kpi-daily-health" data-testid="kpi-daily-health">
        <Typography.Text strong>日健康度</Typography.Text>
        <div className="kpi-hour-grid">
          {(trend?.hourly ?? []).map((hour) => (
            <span key={hour.start_time} className={`kpi-hour-cell ${hour.status}`} title={`${hour.start_time} · 失败 ${hour.fail_periods}`} />
          ))}
        </div>
      </div>
      <Table
        rowKey="date"
        columns={dailyColumns}
        dataSource={trend?.daily ?? []}
        pagination={false}
        size="small"
        style={{ marginTop: 16 }}
        data-testid="kpi-daily-summary"
      />
      <Typography.Text type="secondary" className="kpi-trend-note">
        趋势只覆盖本单元本次判定范围；无数据的小时不绘制，采样在图下日健康度和原始周期里可见。
      </Typography.Text>
    </Card>
  );
}
