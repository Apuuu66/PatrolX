import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { KpiMetricResult, KpiTag } from "../../../api/kpi046";
import { KpiJudgedMetricsTable } from "./KpiJudgedMetricsTable";

const tag: KpiTag = {
  tag_id: "tag-core",
  preset_key: "core_metric",
  name: "核心指标",
  color: "#722ED1",
  sort_order: 10,
  enabled: true,
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
};

function makeMetric(values: Partial<KpiMetricResult> = {}): KpiMetricResult {
  return {
    metric_id: "m-pass",
    column_name: "Call Success Rate(%)",
    display_name: "Call Success Rate(%)",
    status: "pass",
    key: false,
    latest_value: 100,
    latest_time: "2026-12-20T10:00:00Z",
    worst_value: 100,
    worst_time: "2026-12-20T10:00:00Z",
    threshold: { comparison: "below", warn_value: 99, fail_value: 98, revision: 1 },
    tags: [],
    fail_periods: 0,
    warn_periods: 0,
    unreliable_rows: 1,
    missing_rows: 2,
    ...values,
  };
}

describe("KpiJudgedMetricsTable", () => {
  it("按失败、告警、通过的顺序展示并提供证据", async () => {
    const onOpenTrend = vi.fn();
    render(
      <KpiJudgedMetricsTable
        ignoredCount={2}
        metrics={[
          makeMetric(),
          makeMetric({ metric_id: "m-warn", display_name: "CPU Usage(%)", status: "warn", tags: [tag] }),
          makeMetric({ metric_id: "m-fail", display_name: "Call Requests(times)", status: "fail" }),
        ]}
        tags={["核心指标"]}
        onOpenTrend={onOpenTrend}
      />,
    );

    expect(screen.getByTestId("kpi-judged-metrics-table").textContent).toContain("已忽略 2 个");
    const body = document.querySelector(".ant-table-tbody") as HTMLElement;
    expect(body.textContent).toMatch(/Call Requests.*CPU Usage.*Call Success Rate/);

    const user = userEvent.setup();
    const failRow = screen.getByText("Call Requests(times)").closest("tr") as HTMLElement;
    await user.click(within(failRow).getByRole("button", { name: /证\s*据/ }));
    expect(await screen.findByText("证据来源于本次判定窗口内选中文件的原始采样；指标不再按对象维度拆分。")).toBeDefined();
  });
});
