import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { loadKpiTrend, type KpiMetricResult, type KpiTrendResponse } from "../../../api/kpi046";
import { KpiKeyMetricCards } from "./KpiKeyMetricCards";

vi.mock("../../../api/kpi046", () => ({ loadKpiTrend: vi.fn() }));

function makeTrend(): KpiTrendResponse {
  return {
    unit_code: "call-session",
    metric_id: "m-fail",
    column_name: "Call Requests(times)",
    display_name: "Call Requests(times)",
    granularity: "hour",
    aggregation: "max",
    points: [
      { start_time: "2026-12-20T08:00:00Z", rows: 4, value: 100, fail_periods: 0, warn_periods: 0, pass_periods: 4 },
      { start_time: "2026-12-20T09:00:00Z", rows: 4, value: 1200, fail_periods: 1, warn_periods: 0, pass_periods: 3 },
    ],
    peak: null,
    lowest: null,
    mean: 650,
    fail_periods: 1,
    warn_periods: 0,
  };
}

function makeMetric(values: Partial<KpiMetricResult> = {}): KpiMetricResult {
  return {
    metric_id: "m-fail",
    column_name: "Call Requests(times)",
    display_name: "Call Requests(times)",
    status: "fail",
    key: true,
    latest_value: 900,
    latest_time: "2026-12-20T09:00:00Z",
    worst_value: 1200,
    worst_time: "2026-12-20T09:00:00Z",
    threshold: { comparison: "above", warn_value: 800, fail_value: 1000, revision: 1 },
    fail_periods: 1,
    warn_periods: 0,
    unreliable_rows: 0,
    missing_rows: 0,
    ...values,
  };
}

describe("KpiKeyMetricCards", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(loadKpiTrend).mockResolvedValue(makeTrend());
  });

  it("只渲染关键指标并按失败优先排序", async () => {
    render(
      <KpiKeyMetricCards
        taskId="task-001"
        unitCode="call-session"
        metrics={[
          makeMetric({ metric_id: "m-pass", display_name: "Call Success Rate(%)", status: "pass" }),
          makeMetric({ metric_id: "m-pending", display_name: "CPU Usage(%)", status: "pending_config" }),
          makeMetric({ metric_id: "m-ignored", key: false, display_name: "Unused Requests(times)" }),
        ]}
        onOpenTrend={vi.fn()}
        onShowEvidence={vi.fn()}
      />,
    );

    const cards = await screen.findByTestId("kpi-key-metric-cards");
    expect(cards.textContent).toContain("Call Success Rate(%)");
    expect(cards.textContent).toContain("CPU Usage(%)");
    expect(cards.textContent).not.toContain("Unused Requests(times)");
    expect(screen.getAllByTestId(/^kpi-key-/)[0].textContent).toContain("Call Success Rate(%)");
    expect(loadKpiTrend).toHaveBeenCalledTimes(2);
  });

  it("关键卡片提供证据和趋势入口", async () => {
    const onOpenTrend = vi.fn();
    const onShowEvidence = vi.fn();
    render(
      <KpiKeyMetricCards
        taskId="task-001"
        unitCode="call-session"
        metrics={[makeMetric()]}
        onOpenTrend={onOpenTrend}
        onShowEvidence={onShowEvidence}
      />,
    );

    const user = userEvent.setup();
    const card = await screen.findByTestId("kpi-key-m-fail");
    await user.click(within(card).getByRole("button", { name: /证\s*据/ }));
    await user.click(within(card).getByText("趋势"));
    expect(onShowEvidence).toHaveBeenCalledWith(expect.objectContaining({ metric_id: "m-fail" }));
    expect(onOpenTrend).toHaveBeenCalledWith("call-session", "m-fail");
  });
});
