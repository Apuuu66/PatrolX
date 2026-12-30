import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { loadKpiTrend, type KpiMetricResult, type KpiTrendResponse } from "../../../api/kpi046";
import { KpiTrendView } from "./KpiTrendView";

vi.mock("../../../api/kpi046", () => ({ loadKpiTrend: vi.fn() }));
vi.mock("echarts", () => ({
  init: vi.fn(() => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() })),
}));

function makeTrend(overrides: Partial<KpiTrendResponse> = {}): KpiTrendResponse {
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
    warn_periods: 1,
    hourly: [{ start_time: "2026-12-20T09:00:00Z", status: "fail", fail_periods: 1, warn_periods: 0, pass_periods: 3, unreliable_periods: 0 }],
    daily: [{ date: "2026-12-20", sample_rows: 96, period_count: 96, judged_metrics: 4, fail_periods: 1 }],
    ...overrides,
  };
}

function makeMetric(values: Partial<KpiMetricResult> = {}): KpiMetricResult {
  return {
    metric_id: "m-call",
    column_name: "Call Requests(times)",
    display_name: "Call Requests(times)",
    status: "fail",
    key: true,
    threshold: { comparison: "above", warn_value: 800, fail_value: 1000, revision: 1 },
    fail_periods: 1,
    warn_periods: 0,
    unreliable_rows: 0,
    missing_rows: 0,
    ...values,
  };
}

const unit = {
  unit_code: "call-session",
  name: "Call Session",
  status: "fail",
  period_minutes: 15,
  window_start: "2026-12-19T00:00:00Z",
  window_end: "2026-12-20T23:45:00Z",
  sample_rows: 192,
  period_count: 192,
  unreliable_rows: 0,
  unreliable_periods: 0,
  judged_metrics: 2,
  display_only_metrics: 0,
  ignored_metrics: 0,
  fail_metrics: 1,
  warn_metrics: 0,
  key_metrics: 1,
  new_metrics: 0,
};

describe("KpiTrendView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(loadKpiTrend).mockResolvedValue(makeTrend());
  });

  it("默认使用小时与阈值方向聚合并展示统计", async () => {
    render(
      <KpiTrendView
        taskId="task-001"
        unit={unit}
        metrics={[makeMetric()]}
        metricId={null}
        periodMinutes={15}
        onMetricChange={vi.fn()}
      />,
    );

    await waitFor(() => expect(loadKpiTrend).toHaveBeenCalledWith("task-001", "call-session", "m-call", { granularity: "hour", aggregation: "max" }));
    expect(await screen.findByTestId("kpi-trend-chart")).toBeDefined();
    expect(screen.getByText("1200")).toBeDefined();
    expect(screen.getByText("650")).toBeDefined();
    expect(screen.getByText("100")).toBeDefined();
    expect(screen.getByText("2 个周期")).toBeDefined();
    expect(screen.getByTestId("kpi-daily-summary").textContent).toContain("2026-12-20");
  });

  it("默认选择成功率而非不可靠或请求数指标", async () => {
    const onMetricChange = vi.fn();
    render(
      <KpiTrendView
        taskId="task-001"
        unit={unit}
        metrics={[
          makeMetric({
            metric_id: "m-unreliable-rate",
            display_name: "DC Resource Update Success Rate(%)",
            column_name: "DC Resource Update Success Rate(%)",
            status: "unreliable",
            threshold: { comparison: "below", warn_value: 99, fail_value: 98, revision: 1 },
          }),
          makeMetric({
            metric_id: "m-request",
            display_name: "Number of Requests(times)",
            column_name: "Number of Requests(times)",
            status: "pass",
            key: true,
          }),
          makeMetric({
            metric_id: "m-rate",
            display_name: "Media Resource Creation Success Rate(%)",
            column_name: "Media Resource Creation Success Rate(%)",
            status: "pass",
            threshold: { comparison: "below", warn_value: 99, fail_value: 98, revision: 1 },
          }),
        ]}
        metricId={null}
        periodMinutes={15}
        onMetricChange={onMetricChange}
      />,
    );

    await waitFor(() => expect(onMetricChange).toHaveBeenCalledWith("m-rate"));
    await waitFor(() => expect(loadKpiTrend).toHaveBeenCalledWith(
      "task-001",
      "call-session",
      "m-rate",
      { granularity: "hour", aggregation: "min" },
    ));
  });

  it("周期不少于 60 分钟时强制原始周期", async () => {
    render(
      <KpiTrendView
        taskId="task-001"
        unit={{ ...unit, period_minutes: 1440 }}
        metrics={[makeMetric()]}
        metricId="m-call"
        periodMinutes={1440}
        onMetricChange={vi.fn()}
      />,
    );

    await waitFor(() => expect(loadKpiTrend).toHaveBeenCalledWith("task-001", "call-session", "m-call", { granularity: "period", aggregation: "max" }));
    expect(screen.getByText("趋势只覆盖本单元本次判定范围；无数据的小时不绘制，采样在图下日健康度和原始周期里可见。")).toBeDefined();
  });
});
