import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { KpiTimelineResponse } from "../../../api/kpi046";
import { KpiSamplingTimeline } from "./KpiSamplingTimeline";

describe("KpiSamplingTimeline", () => {
  it("展示采样概况、不可靠指标和时间线格子", () => {
    const timeline: KpiTimelineResponse = {
      unit_code: "call-session",
      period_minutes: 15,
      window_start: "2026-12-20T00:00:00Z",
      window_end: "2026-12-20T01:00:00Z",
      sample_rows: 10,
      period_count: 5,
      unreliable_rows: 3,
      unreliable_periods: 2,
      unreliable_metrics: [
        {
          metric_id: "m-fail",
          column_name: "Call Requests(times)",
          display_name: "Call Requests(times)",
          unreliable_rows: 3,
          status: "unreliable",
          causes: [{ cause: "missing", rows: 3 }],
        },
      ],
      hourly: false,
      buckets: [
        { start_time: "2026-12-20T00:00:00Z", end_time: "2026-12-20T00:15:00Z", rows: 2, periods: 1, unreliable_rows: 0, status: "pass" },
        { start_time: "2026-12-20T00:15:00Z", end_time: "2026-12-20T00:30:00Z", rows: 2, periods: 1, unreliable_rows: 2, status: "unreliable" },
      ],
    };
    render(<KpiSamplingTimeline timeline={timeline} />);

    expect(screen.getByText(/数据时间 2026-12-20 08:00/)).toBeDefined();
    expect(screen.getByText(/采样 10 · 不可靠 3/)).toBeDefined();
    expect(screen.getByText(/missing 3/)).toBeDefined();
    expect(screen.getByRole("list").children).toHaveLength(2);
  });

  it("无时间线时展示不可用", () => {
    render(<KpiSamplingTimeline timeline={null} />);
    expect(screen.getByText("采样时间线不可用")).toBeDefined();
  });
});
