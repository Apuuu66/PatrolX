import { Button, Card, Tag } from "antd";
import { useEffect, useMemo, useState } from "react";
import { loadKpiTrend, type KpiMetricResult, type KpiTrendResponse } from "../../../api/kpi046";
import { formatKpiValue, kpiStatusMeta } from "./kpiDisplay";

type Props = {
  taskId: string;
  unitCode: string;
  metrics: KpiMetricResult[];
  onOpenTrend: (unitCode: string, metricId: string) => void;
  onShowEvidence: (metric: KpiMetricResult) => void;
};

function metricPriority(metric: KpiMetricResult): number {
  const name = metric.display_name.toLowerCase();
  if (metric.status === "fail") return 0;
  if (metric.status === "warn") return 1;
  if (name.includes("success rate")) return 2;
  if (name.includes("failure")) return 3;
  if (metric.key) return 4;
  if (metric.status === "pass") return 5;
  return 6;
}

export function selectKeyMetrics(metrics: KpiMetricResult[]): KpiMetricResult[] {
  return [...metrics]
    .filter((metric) => metric.status !== "unreliable" && metric.status !== "not_judged")
    .sort((left, right) => metricPriority(left) - metricPriority(right)
      || left.display_name.localeCompare(right.display_name))
    .slice(0, 4);
}

function thresholdDescription(metric: KpiMetricResult): string {
  if (!metric.threshold) return "未配置阈值";
  const direction = metric.threshold.comparison === "below" ? "低于" : "高于";
  const value = metric.threshold.comparison === "below" ? metric.threshold.fail_value : metric.threshold.fail_value;
  return `${direction} ${value ?? "—"} 失败`;
}

function valueUnit(metric: KpiMetricResult): string {
  const name = metric.display_name.toLowerCase();
  if (name.includes("(%)")) return "%";
  if (name.includes("(times)")) return "次";
  return "";
}

function metricKind(metric: KpiMetricResult): string {
  const name = metric.display_name.toLowerCase();
  if (name.includes("success rate")) return "成功率";
  if (name.includes("failure response")) return "失败响应";
  if (name.includes("failure")) return "失败数";
  return "指标";
}

function Sparkline({ trend }: { trend?: KpiTrendResponse | null }) {
  const values = (trend?.points ?? []).slice(-24).map((point) => point.value ?? 0);
  if (values.length === 0) {
    return (
      <svg className="kpi-spark" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden>
        <line x1="2" y1="16" x2="98" y2="16" />
      </svg>
    );
  }
  const max = Math.max(...values);
  const min = Math.min(...values);
  const range = max - min || 1;
  const coordinates = values.map((value, index) => {
    const x = values.length === 1 ? 98 : 2 + (index / (values.length - 1)) * 96;
    const y = 27 - ((value - min) / range) * 22;
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  });
  return (
    <svg className="kpi-spark" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden>
      <polyline points={coordinates.join(" ")} />
    </svg>
  );
}

export function KpiKeyMetricCards({ taskId, unitCode, metrics, onOpenTrend, onShowEvidence }: Props) {
  const keyMetrics = useMemo(() => selectKeyMetrics(metrics), [metrics]);
  const [trends, setTrends] = useState<Record<string, KpiTrendResponse | null>>({});

  useEffect(() => {
    let cancelled = false;
    setTrends({});
    void Promise.all(
      keyMetrics.map(async (metric) => {
        try {
          return [metric.metric_id, await loadKpiTrend(taskId, unitCode, metric.metric_id, { granularity: "hour" })] as const;
        } catch {
          return [metric.metric_id, null] as const;
        }
      }),
    ).then((entries) => {
      if (!cancelled) setTrends(Object.fromEntries(entries));
    });
    return () => {
      cancelled = true;
    };
  }, [keyMetrics, taskId, unitCode]);

  if (keyMetrics.length === 0) return null;

  return (
    <Card
      title={(
        <span className="kpi-card-title">
          业务关键指标
          <span className="kpi-count-badge">{keyMetrics.length} 项</span>
        </span>
      )}
      className="task-detail-panel"
      data-testid="kpi-key-metric-cards"
      extra={<span className="kpi-card-extra">成功率与失败响应优先，请求数仅作参考</span>}
    >
      <div className="kpi-key-cards">
        {keyMetrics.map((metric) => {
          const meta = kpiStatusMeta(metric.status);
          return (
            <div
              role="button"
              tabIndex={0}
              className={`kpi-key-card ${metric.status}`}
              key={metric.metric_id}
              data-testid={`kpi-key-${metric.metric_id}`}
              onClick={() => onOpenTrend(unitCode, metric.metric_id)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") onOpenTrend(unitCode, metric.metric_id);
              }}
            >
              <span className="kpi-key-name">{metric.display_name}</span>
              <span className="kpi-key-kind">{metricKind(metric)}</span>
              <div className="kpi-key-latest">
                <span className="kpi-key-value">
                  {formatKpiValue(metric.latest_value)}
                  <em>{valueUnit(metric)}</em>
                </span>
                <Tag color={meta.color}>{meta.label}</Tag>
              </div>
              <Sparkline trend={trends[metric.metric_id]} />
              <div className="kpi-key-meta">
                最差 {formatKpiValue(metric.worst_value)} · {thresholdDescription(metric)}
              </div>
              <div className="kpi-key-actions">
                <Button size="small" onClick={(event) => { event.stopPropagation(); onShowEvidence(metric); }}>证据</Button>
                <Button size="small" type="link" onClick={(event) => { event.stopPropagation(); onOpenTrend(unitCode, metric.metric_id); }}>趋势</Button>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
