import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { KpiMetricResult, KpiTimelineResponse } from "../../../api/kpi046";
import { KpiCollapsedSections } from "./KpiCollapsedSections";

const timeline: KpiTimelineResponse = {
  unit_code: "call-session",
  period_minutes: 15,
  window_start: "2026-12-20T00:00:00Z",
  window_end: "2026-12-20T01:00:00Z",
  sample_rows: 4,
  period_count: 4,
  unreliable_rows: 0,
  unreliable_periods: 0,
  hourly: false,
  buckets: [],
};

function metric(values: Partial<KpiMetricResult>): KpiMetricResult {
  return {
    metric_id: "m-pass",
    column_name: "Call Success Rate(%)",
    display_name: "Call Success Rate(%)",
    status: "pass",
    key: false,
    latest_value: 100,
    latest_time: null,
    worst_value: 100,
    worst_time: null,
    threshold: null,
    fail_periods: 0,
    warn_periods: 0,
    unreliable_rows: 0,
    missing_rows: 0,
    ...values,
  };
}

describe("KpiCollapsedSections", () => {
  it("折叠展示仅展示指标、忽略数量和采样概况", async () => {
    render(
      <KpiCollapsedSections
        ignoredCount={3}
        metrics={[metric({ status: "pass" }), metric({ metric_id: "m-no-threshold", display_name: "Total Requests(times)", status: "fail" })]}
        timeline={timeline}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByText("仅展示指标（2） · 已忽略 3 个"));
    expect(screen.getByText("Total Requests(times)")).toBeDefined();
    await user.click(screen.getByText("采样概况"));
    expect(await screen.findByTestId("kpi-sampling-timeline")).toBeDefined();
  });
});
