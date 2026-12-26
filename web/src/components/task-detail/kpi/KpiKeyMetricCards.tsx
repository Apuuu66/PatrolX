import { Button, Card, Tag } from "antd";
import { useEffect, useMemo, useState } from "react";
import { loadKpiTrend, type KpiMetricResult, type KpiTrendResponse } from "../../../api/kpi046";
import { formatKpiThreshold, formatKpiTime, formatKpiValue, kpiStatusMeta } from "./kpiDisplay";

type Props = {
  taskId: string;
  unitCode: string;
  metrics: KpiMetricResult[];
  onOpenTrend: (unitCode: string, metricId: string) => void;
  onShowEvidence: (metric: KpiMetricResult) => void;
};

export function KpiKeyMetricCards({ taskId, unitCode, metrics, onOpenTrend, onShowEvidence }: Props) {
  const keyMetrics = useMemo(() => metrics.filter((metric) => metric.key), [metrics]);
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
    <Card title="关键指标" className="task-detail-panel" data-testid="kpi-key-metric-cards">
      <div className="kpi-key-cards">
        {keyMetrics.map((metric) => {
          const meta = kpiStatusMeta(metric.status);
          const trend = trends[metric.metric_id];
          const values = (trend?.points ?? []).slice(-24).map((point) => point.value ?? 0);
          const max = Math.max(...values, 1);
          return (
            <div className="kpi-key-card" key={metric.metric_id} data-testid={`kpi-key-${metric.metric_id}`}>
              <div className="kpi-key-card-head">
                <span className="kpi-key-name">{metric.display_name}</span>
                <Tag color={meta.color}>{meta.label}</Tag>
              </div>
              <div className="kpi-key-latest">
                {formatKpiValue(metric.latest_value)}
                <span>{formatKpiTime(metric.latest_time)}</span>
              </div>
              <div className="kpi-key-spark" aria-label={`${metric.display_name} 迷你走势`}>
                {values.map((value, index) => (
                  <span
                    key={`${value}-${index}`}
                    style={{ height: `${Math.max(8, (value / max) * 36)}px` }}
                  />
                ))}
                {values.length === 0 ? <span className="kpi-key-spark-empty" /> : null}
              </div>
              <div className="kpi-key-meta">
                最差 {formatKpiValue(metric.worst_value)} · {formatKpiTime(metric.worst_time)}
              </div>
              <div className="kpi-key-meta">{formatKpiThreshold(metric.threshold)}</div>
              <div className="kpi-key-actions">
                <Button size="small" onClick={() => onShowEvidence(metric)}>证据</Button>
                <Button size="small" type="link" onClick={() => onOpenTrend(unitCode, metric.metric_id)}>趋势</Button>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
