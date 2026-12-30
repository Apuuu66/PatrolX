import { render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  loadKpiTaskResult,
  loadKpiTimeline,
  loadKpiTrend,
  loadKpiUnitMetrics,
  type KpiMetricResult,
  type KpiTaskSummary,
  type KpiTimelineResponse,
  type KpiTrendResponse,
  type KpiUnitMetricPage,
} from "../../../api/kpi046";
import { AuthProvider } from "../../../auth/AuthContext";
import { apiMe, setSession } from "../../../api/auth";
import { TaskKpiPanel } from "./TaskKpiPanel";

vi.mock("../../../api/kpi046", () => ({
  loadKpiTaskResult: vi.fn(),
  loadKpiUnitMetrics: vi.fn(),
  loadKpiTimeline: vi.fn(),
  loadKpiTrend: vi.fn(),
}));

vi.mock("echarts", () => ({
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() })),
}));

vi.mock("../../../api/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../api/auth")>();
  return { ...actual, apiMe: vi.fn() };
});

const emptyFilters = {
  tab: "kpi" as const,
  status: null,
  category: null,
  search: "",
  sort: "default" as const,
  kpiView: "overview" as const,
  kpiUnit: null,
  kpiMetric: null,
};

const updateFilters = vi.fn();

function makeSummary(overrides: Partial<KpiTaskSummary> = {}): KpiTaskSummary {
  return {
    task_id: "task-001",
    rule_version: "10.0.0",
    network_element_type: "UMF",
    generated_at: "2026-12-26T00:00:00Z",
    rule_status: "fail",
    skip_reason: null,
    counts: {
      matched_units: 1,
      files_matched: 2,
      files_pending_candidate: 0,
      files_ignored_unit: 0,
      files_unit_out_of_scope: 0,
      files_unit_disabled: 0,
      files_ne_type_mismatch: 0,
      files_format_error: 0,
      files_unrecognized: 0,
      files_other_fragment: 0,
      files_other_period: 0,
      new_candidates: 0,
      new_metrics: 0,
    },
    window_start: "2026-12-19T00:00:00Z",
    window_end: "2026-12-20T23:45:00Z",
    sample_rows: 192,
    period_count: 192,
    unreliable_rows: 2,
    unreliable_periods: 2,
    judged_metrics: 4,
    display_only_metrics: 2,
    ignored_metrics: 1,
    fail_metrics: 2,
    warn_metrics: 1,
    alerts: [],
    units: [
      {
        unit_code: "call-session",
        name: "Call Session",
        status: "fail",
        period_minutes: 15,
        window_start: "2026-12-19T00:00:00Z",
        window_end: "2026-12-20T23:45:00Z",
        sample_rows: 192,
        period_count: 192,
        unreliable_rows: 2,
        unreliable_periods: 2,
        judged_metrics: 4,
        display_only_metrics: 2,
        ignored_metrics: 1,
        fail_metrics: 1,
        warn_metrics: 1,
        key_metrics: 0,
        new_metrics: 0,
      },
    ],
    ...overrides,
  } as KpiTaskSummary;
}

function makeMetric(overrides: Partial<KpiMetricResult> = {}): KpiMetricResult {
  return {
    metric_id: "m-call",
    column_name: "Call Requests(times)",
    display_name: "Call Requests(times)",
    status: "fail",
    key: true,
    latest_value: 900,
    latest_time: "2026-12-20T09:00:00Z",
    worst_value: 1200,
    worst_time: "2026-12-20T09:00:00Z",
    threshold: { comparison: "above", warn_value: 800, fail_value: 1000, revision: 1 },
    tags: [],
    fail_periods: 1,
    warn_periods: 0,
    unreliable_rows: 0,
    missing_rows: 0,
    ...overrides,
  };
}

function makePage(items: KpiMetricResult[] = [makeMetric()]): KpiUnitMetricPage {
  return {
    unit_code: "call-session",
    revision: 1,
    period_minutes: 15,
    status: "fail",
    window_start: "2026-12-19T00:00:00Z",
    window_end: "2026-12-20T23:45:00Z",
    ignored_metrics: 1,
    items,
    page: 1,
    page_size: 200,
    total: items.length,
  };
}

function makeTimeline(): KpiTimelineResponse {
  return {
    unit_code: "call-session",
    period_minutes: 15,
    window_start: "2026-12-19T00:00:00Z",
    window_end: "2026-12-20T23:45:00Z",
    sample_rows: 2,
    period_count: 2,
    unreliable_rows: 1,
    unreliable_periods: 1,
    unreliable_causes: [{ cause: "missing", rows: 1 }],
    unreliable_metrics: [],
    hourly: false,
    buckets: [
      { start_time: "2026-12-19T00:00:00Z", end_time: "2026-12-19T00:15:00Z", rows: 1, periods: 1, unreliable_rows: 0, status: "pass" },
      { start_time: "2026-12-19T00:15:00Z", end_time: "2026-12-19T00:30:00Z", rows: 1, periods: 1, unreliable_rows: 1, status: "unreliable" },
    ],
  };
}

function makeTrend(): KpiTrendResponse {
  return {
    unit_code: "call-session",
    metric_id: "m-call",
    column_name: "Call Requests(times)",
    display_name: "Call Requests(times)",
    granularity: "hour",
    aggregation: "max",
    threshold: { comparison: "above", warn_value: 800, fail_value: 1000, revision: 1 },
    window_start: "2026-12-19T00:00:00Z",
    window_end: "2026-12-20T23:45:00Z",
    points: [{ start_time: "2026-12-20T09:00:00Z", rows: 4, value: 1200, fail_periods: 1, warn_periods: 0, pass_periods: 3 }],
    peak: { start_time: "2026-12-20T09:00:00Z", rows: 4, value: 1200, fail_periods: 1, warn_periods: 0, pass_periods: 3 },
    lowest: { start_time: "2026-12-20T00:00:00Z", rows: 4, value: 100, fail_periods: 0, warn_periods: 0, pass_periods: 4 },
    mean: 650,
    fail_periods: 1,
    warn_periods: 0,
    hourly: [{ start_time: "2026-12-20T09:00:00Z", status: "fail", fail_periods: 1, warn_periods: 0, pass_periods: 3, unreliable_periods: 0 }],
    daily: [{ date: "2026-12-20", sample_rows: 96, period_count: 96, judged_metrics: 4, fail_periods: 1 }],
  };
}

function renderPanel(props: Partial<React.ComponentProps<typeof TaskKpiPanel>> = {}) {
  return render(
    <App>
      <AuthProvider>
        <TaskKpiPanel
          taskId="task-001"
          taskStatus="completed"
          filters={emptyFilters}
          updateFilters={updateFilters}
          {...props}
        />
      </AuthProvider>
    </App>,
  );
}

describe("TaskKpiPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setSession("kpi-panel-test-token", { username: "admin", role: "admin" });
    vi.mocked(apiMe).mockResolvedValue({ username: "admin", role: "admin" });
    vi.mocked(loadKpiTaskResult).mockResolvedValue(makeSummary());
    vi.mocked(loadKpiUnitMetrics).mockResolvedValue(makePage());
    vi.mocked(loadKpiTimeline).mockResolvedValue(makeTimeline());
    vi.mocked(loadKpiTrend).mockResolvedValue(makeTrend());
  });

  it("任务执行中不请求结果", async () => {
    renderPanel({ taskStatus: "running" });
    expect(await screen.findByText("任务执行中，KPI 结果将在完成后自动刷新")).toBeDefined();
    expect(loadKpiTaskResult).not.toHaveBeenCalled();
  });

  it("加载失败展示重试", async () => {
    vi.mocked(loadKpiTaskResult).mockRejectedValue(new Error("结果过期"));
    renderPanel();
    const error = await screen.findByTestId("kpi-load-error");
    expect(error.textContent).toContain("结果过期");
  });

  it("跳过态保留结论条与文件概况", async () => {
    vi.mocked(loadKpiTaskResult).mockResolvedValue(makeSummary({ rule_status: "skip", skip_reason: "未匹配 KPI 文件", units: [] }));
    renderPanel();
    expect(await screen.findByTestId("kpi-skip-state")).toBeDefined();
    expect(screen.getByText("未匹配 KPI 文件")).toBeDefined();
    expect(screen.getByTestId("kpi-conclusion-bar")).toBeDefined();
    expect(loadKpiUnitMetrics).not.toHaveBeenCalled();
  });

  it("无单元态保留结论条与无数据原因", async () => {
    vi.mocked(loadKpiTaskResult).mockResolvedValue(makeSummary({ rule_status: "no_data", units: [] }));
    renderPanel();
    expect(await screen.findByTestId("kpi-no-data-state")).toBeDefined();
    expect(screen.getByText("当前任务没有可判定的 KPI 测量单元")).toBeDefined();
    expect(screen.getByTestId("kpi-conclusion-bar")).toBeDefined();
  });

  it("正常态渲染结论、告警、判定表与采样概况", async () => {
    const summary = makeSummary({
      alerts: [{
        unit_code: "call-session",
        unit_name: "Call Session",
        metric_id: "m-call",
        column_name: "Call Requests(times)",
        display_name: "Call Requests(times)",
        status: "fail",
        worst_value: 1200,
        worst_time: "2026-12-20T09:00:00Z",
        threshold: { comparison: "above", warn_value: 800, fail_value: 1000, revision: 1 },
        key: true,
      }],
    });
    vi.mocked(loadKpiTaskResult).mockResolvedValue(summary);
    renderPanel();
    const panel = await screen.findByTestId("task-kpi-panel");
    expect(await screen.findByTestId("kpi-conclusion-bar")).toBeDefined();
    expect(screen.getByTestId("kpi-alerts-section")).toBeDefined();
    expect(screen.getByTestId("kpi-judged-metrics-table")).toBeDefined();
    expect(screen.getByTestId("kpi-collapsed-sections")).toBeDefined();
    expect(loadKpiUnitMetrics).toHaveBeenCalledWith("task-001", "call-session", { page: 1, page_size: 200 });
    expect(loadKpiTimeline).toHaveBeenCalledWith("task-001", "call-session");
    expect(panel.textContent).toContain("失败指标");
    expect(panel.textContent).toContain("告警指标");
    expect(screen.getByTestId("kpi-summary-sidebar")).toBeDefined();
    expect(screen.getByTestId("kpi-current-unit-card").textContent).toContain("Call Session");
  });

  it("趋势态加载选中的单元与指标", async () => {
    renderPanel({ filters: { ...emptyFilters, kpiView: "trend", kpiMetric: "m-call" } });
    await waitFor(() => expect(loadKpiUnitMetrics).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByTestId("kpi-trend-view")).toBeDefined());
    expect(screen.getByTestId("kpi-daily-summary")).toBeDefined();
  });
});
