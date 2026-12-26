import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { KpiAlertItem } from "../../../api/kpi046";
import { KpiAlertsSection } from "./KpiAlertsSection";

const alert: KpiAlertItem = {
  unit_code: "call-session",
  unit_name: "Call Session 5_0",
  metric_id: "m-fail",
  column_name: "Call Requests(times)",
  display_name: "Call Requests(times)",
  status: "fail",
  worst_value: 1200,
  worst_time: "2026-12-20T09:00:00Z",
  threshold: { comparison: "above", warn_value: 800, fail_value: 1000, revision: 1 },
  key: true,
};

describe("KpiAlertsSection", () => {
  it("展示失败与告警摘要并支持进入趋势", async () => {
    const onOpenTrend = vi.fn();
    render(<KpiAlertsSection alerts={[alert]} onOpenTrend={onOpenTrend} />);

    expect(screen.getByText("Call Session 5_0")).toBeDefined();
    expect(screen.getByText("1200")).toBeDefined();
    const user = userEvent.setup();
    await user.click(screen.getByTestId("kpi-alert-trend-m-fail"));
    expect(onOpenTrend).toHaveBeenCalledWith("call-session", "m-fail");
  });

  it("无失败告警时展示明确文案", () => {
    render(<KpiAlertsSection alerts={[]} onOpenTrend={vi.fn()} />);
    expect(screen.getByText("本次判定范围内无失败、无告警")).toBeDefined();
  });
});
