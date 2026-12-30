import { Alert, Button, Card, Segmented, Spin, Typography } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  loadKpiTaskResult,
  loadKpiTimeline,
  loadKpiUnitMetrics,
  type KpiMetricResult,
  type KpiTaskSummary,
  type KpiTimelineResponse,
  type KpiUnitMetricPage,
} from "../../../api/kpi046";
import type { TaskDetailFilterChanges, TaskDetailFilterState } from "../../../utils/taskDetailFilters";
import { sortUnitsByWorst } from "./kpiDisplay";
import { KpiAlertsSection } from "./KpiAlertsSection";
import { KpiCollapsedSections } from "./KpiCollapsedSections";
import { KpiConclusionBar } from "./KpiConclusionBar";
import { KpiJudgedMetricsTable } from "./KpiJudgedMetricsTable";
import { KpiKeyMetricCards } from "./KpiKeyMetricCards";
import { KpiSummarySidebar } from "./KpiSummarySidebar";
import { KpiTrendView } from "./KpiTrendView";

type Props = {
  taskId: string;
  taskStatus?: string | null;
  filters: TaskDetailFilterState;
  updateFilters: (changes: TaskDetailFilterChanges) => void;
};

function mapError(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

export function TaskKpiPanel({ taskId, taskStatus, filters, updateFilters }: Props) {
  const [summary, setSummary] = useState<KpiTaskSummary | null>(null);
  const [metricPage, setMetricPage] = useState<KpiUnitMetricPage | null>(null);
  const [timeline, setTimeline] = useState<KpiTimelineResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSummary(await loadKpiTaskResult(taskId));
    } catch (cause: unknown) {
      setSummary(null);
      setError(mapError(cause, "KPI 巡检结果加载失败"));
    } finally {
      setLoading(false);
    }
  }, [taskId]);

  useEffect(() => {
    if (taskStatus === "pending" || taskStatus === "running") {
      setSummary(null);
      setError(null);
      setLoading(false);
      return;
    }
    void loadSummary();
  }, [loadSummary, taskStatus]);

  const units = useMemo(() => sortUnitsByWorst(summary?.units ?? []), [summary]);
  const selectedUnit = useMemo(
    () => units.find((unit) => unit.unit_code === filters.kpiUnit) ?? units[0] ?? null,
    [filters.kpiUnit, units],
  );

  useEffect(() => {
    if (selectedUnit && selectedUnit.unit_code !== filters.kpiUnit) {
      updateFilters({ kpiUnit: selectedUnit.unit_code, kpiMetric: null });
    }
  }, [filters.kpiUnit, selectedUnit, updateFilters]);

  const loadDetails = useCallback(async (unitCode: string) => {
    setDetailLoading(true);
    setDetailError(null);
    try {
      const [page, timelineData] = await Promise.all([
        loadKpiUnitMetrics(taskId, unitCode, { page: 1, page_size: 200 }),
        loadKpiTimeline(taskId, unitCode),
      ]);
      setMetricPage(page);
      setTimeline(timelineData);
    } catch (cause: unknown) {
      setMetricPage(null);
      setTimeline(null);
      setDetailError(mapError(cause, "KPI 单元详情加载失败"));
    } finally {
      setDetailLoading(false);
    }
  }, [taskId]);

  useEffect(() => {
    if (summary && selectedUnit) void loadDetails(selectedUnit.unit_code);
  }, [loadDetails, selectedUnit?.unit_code, summary]);

  if (taskStatus === "pending" || taskStatus === "running") {
    return <Alert showIcon type="info" message="任务执行中，KPI 结果将在完成后自动刷新" />;
  }

  if (loading && !summary) return <Card data-testid="kpi-loading"><Spin /> 正在读取 KPI 巡检结果</Card>;

  if (error || !summary) {
    return (
      <Alert
        showIcon
        type="error"
        data-testid="kpi-load-error"
        message="KPI 巡检结果加载失败"
        description={error}
        action={<Button size="small" onClick={() => void loadSummary()}>重试</Button>}
      />
    );
  }

  const emptyPanel = (testId: string, title: string, reason: string, detail: string) => (
    <div className="task-kpi-panel" data-testid="task-kpi-panel">
      <KpiConclusionBar summary={summary} />
      <Card title={title} data-testid={testId} className="task-detail-panel">
        <Typography.Paragraph>{reason}</Typography.Paragraph>
        <Typography.Text type="secondary">{detail}</Typography.Text>
      </Card>
    </div>
  );

  if (summary.rule_status === "skip") {
    return emptyPanel(
      "kpi-skip-state",
      "KPI 巡检已跳过",
      summary.skip_reason ?? "巡检器返回跳过",
      `匹配文件 ${summary.counts?.files_matched ?? 0} · 待确认 ${summary.counts?.files_pending_candidate ?? 0} · 格式错误 ${summary.counts?.files_format_error ?? 0}`,
    );
  }

  if ((summary.units ?? []).length === 0) {
    return emptyPanel(
      "kpi-no-data-state",
      "KPI 巡检",
      summary.skip_reason ?? "当前任务没有可判定的 KPI 测量单元",
      `文件识别：匹配文件 ${summary.counts?.files_matched ?? 0} · 待确认 ${summary.counts?.files_pending_candidate ?? 0}`,
    );
  }

  if (!selectedUnit) {
    return <Alert showIcon type="warning" message="未读取到 KPI 测量单元" />;
  }

  const metrics = metricPage?.items ?? [];
  const judgedMetrics = metrics.filter((metric) => metric.threshold && metric.status !== "not_judged");
  const displayOnlyMetrics = metrics.filter((metric) => metric.status === "not_judged");
  const selectedAlerts = (summary.alerts ?? []).filter((alert) => alert.unit_code === selectedUnit.unit_code);
  const openTrend = (unitCode: string, metricId: string) => {
    updateFilters({ kpiView: "trend", kpiUnit: unitCode, kpiMetric: metricId });
  };

  return (
    <div className="task-kpi-panel" data-testid="task-kpi-panel">
      <KpiConclusionBar summary={summary} unit={selectedUnit} />
      <div className="kpi-view-switch">
        <Segmented
          value={filters.kpiView}
          onChange={(value) => updateFilters({ kpiView: value as "overview" | "trend" })}
          options={[{ value: "overview", label: "概览" }, { value: "trend", label: "趋势" }]}
        />
      </div>
      <div className="kpi-workspace">
        <div className="kpi-main">
          {detailError && <Alert showIcon type="warning" message={detailError} />}
          {filters.kpiView === "overview" ? (
            <>
              <KpiAlertsSection alerts={selectedAlerts} onOpenTrend={openTrend} />
              <KpiKeyMetricCards
                taskId={taskId}
                unitCode={selectedUnit.unit_code}
                metrics={judgedMetrics}
                onOpenTrend={openTrend}
                onShowEvidence={() => undefined}
              />
              <KpiJudgedMetricsTable
                ignoredCount={metricPage?.ignored_metrics ?? summary.ignored_metrics}
                loading={detailLoading}
                metrics={judgedMetrics}
                tags={Array.from(new Set(judgedMetrics.flatMap((metric: KpiMetricResult) => (metric.tags ?? []).map((tag) => tag.name))))}
                onOpenTrend={(metric) => openTrend(selectedUnit.unit_code, metric.metric_id)}
              />
              <KpiCollapsedSections
                ignoredCount={metricPage?.ignored_metrics ?? summary.ignored_metrics}
                metrics={displayOnlyMetrics}
                timeline={timeline}
              />
            </>
          ) : (
            <KpiTrendView
              taskId={taskId}
              unit={selectedUnit}
              metrics={judgedMetrics}
              metricId={filters.kpiMetric}
              periodMinutes={selectedUnit.period_minutes}
              onMetricChange={(metricId) => updateFilters({ kpiMetric: metricId })}
            />
          )}
        </div>
        <KpiSummarySidebar
          summary={summary}
          units={units}
          selectedUnit={selectedUnit}
          onSelectUnit={(unitCode) => updateFilters({ kpiUnit: unitCode, kpiMetric: null })}
        />
      </div>
    </div>
  );
}
