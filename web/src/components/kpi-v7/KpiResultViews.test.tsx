import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  makeMeasurementUnit,
  makeMetricResult,
  makeToday,
  makeTrend,
  type KpiMetricResultV7,
} from "../../test/kpiV7Fixtures";
import {
  KpiResultViews,
  describeBaseline,
  groupMetricResults,
  sortMetricResults,
  summarizeTrend,
} from "./KpiResultViews";

function withTrend(
  metricResultId: string,
  values: readonly [number, number, number],
  overrides: Partial<KpiMetricResultV7> = {},
): KpiMetricResultV7 {
  const aggregation = overrides.today?.aggregation ?? "max";
  const unitCode = overrides.today?.daily_unit_code ?? "percent";
  return makeMetricResult({
    metric_result_id: metricResultId,
    today: makeToday(values[2], aggregation, unitCode),
    trend: makeTrend(values, aggregation),
    ...overrides,
  });
}

describe("KpiResultViews 固定排序", () => {
  it("当前判定优先于趋势、重要级别和稳定标识，不按数值大小或风险排序", () => {
    const attention = withTrend("result-attention", [1, 1, 1], { status: "attention" });
    const normalHuge = withTrend("result-normal-huge", [900, 950, 999], {
      status: "normal",
      primary_behavior: "display_only",
      primary_behavior_label: "仅展示",
      status_reason: "display_only",
      status_detail: "仅展示指标不参与需处理判定。",
      baseline: { status: "not_applicable" },
    });

    expect(
      sortMetricResults([normalHuge, attention]).map((item) => item.metric_result_id),
    ).toEqual(["result-attention", "result-normal-huge"]);
  });

  it("同判定时按恶化、稳定、改善、无对比排序", () => {
    const base = {
      status: "normal" as const,
      status_reason: null,
      status_detail: null,
      baseline: { status: "not_applicable" as const },
    };
    const worsened = withTrend("result-worsened", [10, 10, 20], base);
    const stable = withTrend("result-stable", [20, 20, 20], base);
    const improved = withTrend("result-improved", [20, 20, 10], base);
    const noCompare = makeMetricResult({
      ...base,
      metric_result_id: "result-no-compare",
      today: makeToday(10, "max", "percent"),
      trend: makeTrend([null, null, 10], "max"),
    });

    expect(
      sortMetricResults([noCompare, improved, stable, worsened]).map(
        (item) => item.metric_result_id,
      ),
    ).toEqual(["result-worsened", "result-stable", "result-improved", "result-no-compare"]);
  });

  it("同判定同趋势时按 CPU、成功率、失败数、内存、仅展示排序", () => {
    const behaviors = [
      ["display_only", "仅展示"],
      ["memory_guard", "内存看护"],
      ["failure_count", "失败数关注"],
      ["success_rate", "成功率关注"],
      ["cpu_guard", "CPU 看护"],
    ] as const;
    const items = behaviors.map(([behavior, label], index) =>
      withTrend(`result-${index}`, [10, 10, 10], {
        status: "normal",
        status_reason: behavior === "display_only" ? "display_only" : null,
        status_detail: behavior === "display_only" ? "仅展示指标不参与需处理判定。" : null,
        primary_behavior: behavior,
        primary_behavior_label: label,
        baseline: { status: "not_applicable" },
      }),
    );

    expect(sortMetricResults(items).map((item) => item.primary_behavior)).toEqual([
      "cpu_guard",
      "success_rate",
      "failure_count",
      "memory_guard",
      "display_only",
    ]);
  });

  it("前三项都相同时按稳定标识 metric_result_id 升序", () => {
    const first = withTrend("result-b", [10, 10, 10], {
      status: "normal",
      baseline: { status: "not_applicable" },
    });
    const second = withTrend("result-a", [10, 10, 10], {
      status: "normal",
      baseline: { status: "not_applicable" },
    });

    expect(sortMetricResults([first, second]).map((item) => item.metric_result_id)).toEqual([
      "result-a",
      "result-b",
    ]);
  });
});

describe("KpiResultViews 趋势与基线", () => {
  it("成功率以下降为恶化，其余主行为以上升为恶化", () => {
    const successWorsened = withTrend("result-success-worsened", [100, 99.5, 99], {
      primary_behavior: "success_rate",
      primary_behavior_label: "成功率关注",
      today: makeToday(99, "min", "percent"),
      trend: makeTrend([100, 99.5, 99], "min"),
      baseline: { status: "not_applicable" },
    });
    const successImproved = withTrend("result-success-improved", [99, 99.5, 100], {
      primary_behavior: "success_rate",
      primary_behavior_label: "成功率关注",
      today: makeToday(100, "min", "percent"),
      trend: makeTrend([99, 99.5, 100], "min"),
      baseline: { status: "not_applicable" },
    });

    expect(summarizeTrend(successWorsened).kind).toBe("worsened");
    expect(summarizeTrend(successImproved).kind).toBe("improved");
    expect(summarizeTrend(withTrend("result-cpu-worsened", [10, 20, 30])).kind).toBe("worsened");
    expect(summarizeTrend(withTrend("result-cpu-improved", [30, 20, 10])).kind).toBe("improved");
    expect(summarizeTrend(withTrend("result-cpu-stable", [10, 10, 10])).kind).toBe("stable");
  });

  it("内存可以展示恶化趋势，但不会因此生成失败结论", () => {
    const memory = withTrend("result-memory", [50, 60, 70], {
      primary_behavior: "memory_guard",
      primary_behavior_label: "内存看护",
      status: "observe",
      status_reason: "memory_trend_display_only",
      status_detail: "内存仅展示最近 3 天趋势，不进入需处理。",
      today: makeToday(70, "latest", "percent"),
      trend: makeTrend([50, 60, 70], "latest"),
      baseline: { status: "not_applicable" },
    });

    expect(summarizeTrend(memory).kind).toBe("worsened");
    expect(memory.status).toBe("observe");
  });

  it("仅展示指标不判定趋势，缺少昨日值时标记无对比", () => {
    const displayOnly = withTrend("result-display-only", [10, 20, 30], {
      primary_behavior: "display_only",
      primary_behavior_label: "仅展示",
      today: makeToday(30, "latest", "count"),
      trend: makeTrend([10, 20, 30], "latest"),
      baseline: { status: "not_applicable" },
    });
    const noYesterday = makeMetricResult({
      metric_result_id: "result-no-yesterday",
      today: makeToday(10, "max", "percent"),
      trend: makeTrend([null, null, 10], "max"),
    });

    expect(summarizeTrend(displayOnly).kind).toBe("stable");
    expect(summarizeTrend(displayOnly).label).toBe("仅展示");
    expect(summarizeTrend(noYesterday).kind).toBe("no_baseline");
  });

  it("基线差异展示当天值、基线值和差值，缺失基线不误报", () => {
    const above = withTrend("result-above", [50, 60, 78.2], {
      baseline: { status: "configured", value: 58, frozen_at: "2026-11-30T09:00:00.000Z" },
    });
    expect(describeBaseline(above).label).toBe("高于基线");
    expect(describeBaseline(above).difference).toBeCloseTo(20.2, 6);
    expect(describeBaseline(above).detail).toContain("78.2%");
    expect(describeBaseline(above).detail).toContain("58%");
    expect(describeBaseline(above).detail).toContain("+20.2pp");

    const missing = withTrend("result-missing", [50, 60, 78.2], {
      status: "no_baseline",
      status_reason: "no_baseline",
      status_detail: "未配置冻结基线，无法判定 CPU 是否需处理。",
      baseline: { status: "missing" },
    });
    expect(describeBaseline(missing).label).toBe("暂无基线");
    expect(describeBaseline(missing).difference).toBeNull();
    expect(describeBaseline(missing).detail).not.toContain("0");

    const notApplicable = withTrend("result-not-applicable", [10, 10, 10], {
      baseline: { status: "not_applicable" },
    });
    expect(describeBaseline(notApplicable).label).toBe("不建基线");
  });
});

describe("KpiResultViews 分组渲染", () => {
  it("按测量单元顺序分组，组内保持固定排序", () => {
    const podUnit = makeMeasurementUnit();
    const containerUnit = makeMeasurementUnit({
      measurement_unit_id: "container_metric_unit",
      measurement_unit_name: "Container Metric Unit",
      measurement_unit_name_en: "Container Metric Unit",
      measurement_unit_type: "container_metric_unit",
    });
    const podNormal = withTrend("result-pod-normal", [10, 10, 10], {
      status: "normal",
      status_reason: null,
      status_detail: null,
      baseline: { status: "not_applicable" },
      measurement_unit_id: "pod_metric_unit",
    });
    const podAttention = withTrend("result-pod-attention", [10, 10, 20], {
      status: "attention",
      measurement_unit_id: "pod_metric_unit",
    });
    const containerAttention = withTrend("result-container-attention", [10, 10, 30], {
      status: "attention",
      measurement_unit_id: "container_metric_unit",
    });

    const groups = groupMetricResults(
      [podNormal, containerAttention, podAttention],
      [podUnit, containerUnit],
    );

    expect(groups.map((group) => group.measurementUnitId)).toEqual([
      "pod_metric_unit",
      "container_metric_unit",
    ]);
    expect(groups[0]?.items.map((item) => item.metric_result_id)).toEqual([
      "result-pod-attention",
      "result-pod-normal",
    ]);
    expect(groups[1]?.items.map((item) => item.metric_result_id)).toEqual([
      "result-container-attention",
    ]);
  });

  it("渲染测量单元组头、状态、窗口和结果表", () => {
    const podUnit = makeMeasurementUnit();
    const containerUnit = makeMeasurementUnit({
      measurement_unit_id: "container_metric_unit",
      measurement_unit_name: "Container Metric Unit",
      measurement_unit_name_en: "Container Metric Unit",
      measurement_unit_type: "container_metric_unit",
    });
    const pod = withTrend("result-pod", [10, 10, 20], { status: "attention" });
    const container = withTrend("result-container", [10, 10, 10], {
      status: "normal",
      status_reason: null,
      status_detail: null,
      baseline: { status: "not_applicable" },
      measurement_unit_id: "container_metric_unit",
    });

    render(
      <KpiResultViews
        items={[container, pod]}
        measurementUnits={[podUnit, containerUnit]}
      />,
    );

    const podRegion = screen.getByRole("region", { name: "Pod Metric Unit KPI 结果" });
    const containerRegion = screen.getByRole("region", { name: "Container Metric Unit KPI 结果" });
    expect(within(podRegion).getByText("Pod Metric Unit")).toBeTruthy();
    expect(within(podRegion).getByText("Pod · 就绪")).toBeTruthy();
    expect(within(podRegion).getByText("1 项")).toBeTruthy();
    expect(within(podRegion).getByText("2026-11-28 至 2026-11-30")).toBeTruthy();
    expect(within(podRegion).getByText("CPU Max Usage(%)")).toBeTruthy();
    expect(within(containerRegion).getByText("Container Metric Unit")).toBeTruthy();
    expect(within(containerRegion).getByText("Container · 就绪")).toBeTruthy();
  });
});
