import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { makeBehaviorMetric, makeToday, makeTrend } from "../../test/kpiV7Fixtures";
import { KpiMetricResultsTable } from "./KpiMetricResultsTable";

function statusOf(row: HTMLElement): string | null {
  return within(row).getByTestId("kpi-v7-result-status").textContent;
}

function trendOf(row: HTMLElement): string | null {
  return within(row).getByTestId("kpi-v7-result-trend").textContent;
}

function trendValuesOf(row: HTMLElement): string | null {
  return within(row).getByTestId("kpi-v7-result-trend-values").textContent;
}

function baselineOf(row: HTMLElement): string | null {
  return within(row).getByTestId("kpi-v7-result-baseline").textContent;
}

function reasonOf(row: HTMLElement): string | null {
  return within(row).getByTestId("kpi-v7-result-reason").textContent;
}

describe("KpiMetricResultsTable", () => {
  it("覆盖五类主行为，分别展示判定、趋势、基线和关注原因", () => {
    const cpu = makeBehaviorMetric("cpu_guard", {
      status: "attention",
      status_reason: "cpu_above_baseline",
      status_detail: "当天最大 CPU 78.200%，高于冻结基线 58.000%。",
      today: makeToday(78.2, "max", "percent"),
      trend: makeTrend([60.4, 75.8, 78.2], "max"),
      baseline: { status: "configured", value: 58, frozen_at: "2026-11-30T09:00:00.000Z" },
    });
    const successRate = makeBehaviorMetric("success_rate", {
      status: "attention",
      status_reason: "success_rate_below_100",
      status_detail: "当天最低成功率 99.000%，低于 100%。",
      today: makeToday(99, "min", "percent"),
      trend: makeTrend([100, 99.5, 99], "min"),
      baseline: { status: "not_applicable" },
    });
    const failureCount = makeBehaviorMetric("failure_count", {
      status: "attention",
      status_reason: "failure_count_positive",
      status_detail: "当天失败数合计 3，大于 0。",
      today: makeToday(3, "sum", "count"),
      trend: makeTrend([0, 1, 3], "sum"),
      baseline: { status: "not_applicable" },
    });
    const memory = makeBehaviorMetric("memory_guard", {
      status: "observe",
      status_reason: "memory_trend_display_only",
      status_detail: "内存仅展示最近 3 天趋势，不进入需处理。",
      today: makeToday(70, "latest", "percent"),
      trend: makeTrend([50, 60, 70], "latest"),
      baseline: { status: "not_applicable" },
    });
    const displayOnly = makeBehaviorMetric("display_only", {
      status: "normal",
      status_reason: "display_only",
      status_detail: "仅展示指标不参与需处理判定。",
      today: makeToday(999, "latest", "count"),
      trend: makeTrend([10, 20, 999], "latest"),
      baseline: { status: "not_applicable" },
    });

    render(<KpiMetricResultsTable items={[displayOnly, memory, failureCount, successRate, cpu]} />);

    expect(
      screen.getByRole("table", {
        name: "KPI 指标结果，按当前判定、昨日趋势、重要级别和稳定标识排序",
      }),
    ).toBeTruthy();

    const rows = screen.getAllByTestId("kpi-v7-result-row");
    expect(rows.map((row) => row.getAttribute("data-metric-result-id"))).toEqual([
      "result-cpu_guard",
      "result-success_rate",
      "result-failure_count",
      "result-memory_guard",
      "result-display_only",
    ]);
    const rowById = new Map(
      rows.map((row) => [row.getAttribute("data-metric-result-id"), row] as const),
    );

    const cpuRow = rowById.get("result-cpu_guard") as HTMLElement;
    expect(statusOf(cpuRow)).toBe("需处理");
    expect(trendOf(cpuRow)).toContain("恶化");
    expect(trendValuesOf(cpuRow)).toContain("60.4%");
    expect(trendValuesOf(cpuRow)).toContain("78.2%");
    expect(baselineOf(cpuRow)).toContain("高于基线");
    expect(baselineOf(cpuRow)).toContain("+20.2pp");
    expect(reasonOf(cpuRow)).toBe("当天最大 CPU 78.200%，高于冻结基线 58.000%。");

    const successRow = rowById.get("result-success_rate") as HTMLElement;
    expect(statusOf(successRow)).toBe("需处理");
    expect(trendOf(successRow)).toContain("恶化");
    expect(baselineOf(successRow)).toContain("不建基线");

    const failureRow = rowById.get("result-failure_count") as HTMLElement;
    expect(statusOf(failureRow)).toBe("需处理");
    expect(trendOf(failureRow)).toContain("恶化");
    expect(baselineOf(failureRow)).toContain("不建基线");

    const memoryRow = rowById.get("result-memory_guard") as HTMLElement;
    expect(statusOf(memoryRow)).toBe("观察");
    expect(trendOf(memoryRow)).toContain("恶化");
    expect(baselineOf(memoryRow)).toContain("不建基线");
    expect(reasonOf(memoryRow)).toBe("内存仅展示最近 3 天趋势，不进入需处理。");
    expect(within(memoryRow).queryByText("需处理")).toBeNull();
    expect(within(memoryRow).queryByText("失败")).toBeNull();

    const displayRow = rowById.get("result-display_only") as HTMLElement;
    expect(statusOf(displayRow)).toBe("正常");
    expect(trendOf(displayRow)).toContain("仅展示");
    expect(baselineOf(displayRow)).toContain("不建基线");
    expect(within(displayRow).queryByText("需处理")).toBeNull();
  });

  it("缺失基线时显示暂无基线，不误报为 0 基线、正常或需处理", () => {
    const missingBaseline = makeBehaviorMetric("cpu_guard", {
      status: "no_baseline",
      status_reason: "no_baseline",
      status_detail: "未配置冻结基线，无法判定 CPU 是否需处理。",
      today: makeToday(78.2, "max", "percent"),
      trend: makeTrend([60.4, 75.8, 78.2], "max"),
      baseline: { status: "missing" },
    });

    render(<KpiMetricResultsTable items={[missingBaseline]} />);

    const row = screen.getByTestId("kpi-v7-result-row");
    expect(statusOf(row)).toBe("暂无基线");
    expect(baselineOf(row)).toContain("暂无基线");
    expect(baselineOf(row)).not.toContain("高于基线");
    expect(baselineOf(row)).not.toContain("+78.2");
    expect(row.textContent).not.toContain("需处理");
  });
});
