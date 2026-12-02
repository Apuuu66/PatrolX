import { configure, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import type { KpiEvidenceV8, KpiMetricResultV8, KpiTaskResultV8, KpiTaskComparisonV8 } from "../api/kpiV8";
import { TaskKpiResultPage } from "./TaskKpiResultPage";

configure({ asyncUtilTimeout: 5000 });

const mocks = vi.hoisted(() => ({
  compareKpiTaskResultsV8: vi.fn(),
  getEvidence: vi.fn(),
  getResult: vi.fn(),
}));

vi.mock("../api/kpiV8", async () => {
  const actual = await vi.importActual<typeof import("../api/kpiV8")>("../api/kpiV8");
  return {
    ...actual,
    compareKpiTaskResultsV8: mocks.compareKpiTaskResultsV8,
    getKpiEvidenceV8: mocks.getEvidence,
    getKpiTaskResultV8: mocks.getResult,
  };
});

function makeMetric(values: Partial<KpiMetricResultV8> = {}): KpiMetricResultV8 {
  return {
    unit_id: "MU_POD_METRIC_UNIT",
    source_column_key: "SUCCESS_RATE",
    metric_resource_id: "ME_211",
    object_key: "prod-api-01",
    object_name: "prod-api-01",
    value: 99.42,
    unit: "%",
    evaluated_period: "15m",
    data_status: "with_data",
    judgment: {
      status: "fail",
      need_action: true,
      threshold_source: "managed",
      baseline_source: "managed",
      sustained_points: 3,
      sustained_required: 3,
    },
    quality: { total_rows: 96, reliable_rows: 96, invalid_rows: 0, missing_rows: 0 },
    ...values,
  };
}

function makeResult(values: Partial<KpiTaskResultV8> = {}): KpiTaskResultV8 {
  const metrics = values.units ?? [
    {
      unit_id: "MU_POD_METRIC_UNIT",
      code: "MU_POD_METRIC_UNIT",
      name_zh: "Pod 指标单元",
      object_count: 2,
      metrics: [
        makeMetric({ object_key: "prod-api-01", object_name: "prod-api-01", value: 99.42 }),
        makeMetric({
          source_column_key: "CPU_UTIL",
          metric_resource_id: "ME_212",
          object_key: "prod-api-02",
          object_name: "prod-api-02",
          value: 88.4,
          unit: "%",
          judgment: {
            status: "warn",
            need_action: true,
            threshold_source: "preset",
            baseline_source: "none",
            sustained_points: 1,
            sustained_required: 3,
          },
        }),
      ],
    },
    {
      unit_id: "MU_CONTAINER_METRIC_UNIT",
      code: "MU_CONTAINER_METRIC_UNIT",
      name_zh: "Container 指标单元",
      object_count: 1,
      metrics: [
        makeMetric({
          unit_id: "MU_CONTAINER_METRIC_UNIT",
          source_column_key: "MEM_UTIL",
          metric_resource_id: "ME_213",
          object_key: "cache-03",
          object_name: "cache-03",
          value: 61.2,
          unit: "%",
          judgment: {
            status: "pass",
            need_action: false,
            threshold_source: "none",
            baseline_source: "managed",
            sustained_points: 3,
            sustained_required: 3,
          },
        }),
        makeMetric({
          source_column_key: "NEW_COLUMN",
          metric_resource_id: null,
          object_key: "cache-04",
          object_name: "cache-04",
          value: null,
          unit: null,
          data_status: "no_data",
          judgment: {
            status: "not_evaluated",
            need_action: false,
            threshold_source: "none",
            baseline_source: "none",
            sustained_points: 0,
            sustained_required: 3,
          },
          quality: { total_rows: 0, reliable_rows: 0, invalid_rows: 0, missing_rows: 12 },
        }),
      ],
    },
  ];

  return {
    schema_version: "patrolx.kpi.task-result/8",
    task_id: "task-1",
    generated_at: "2026-12-03T00:00:00Z",
    config_version: "cfg-1",
    status: "ready",
    state_reason: null,
    units: metrics,
    counts: {
      units_total: metrics.length,
      metrics_total: 4,
      metric_results_total: 4,
      needs_attention_total: 2,
      no_data_total: 1,
      conflict_total: 1,
      ignored_columns_total: 1,
    },
    pending_total: 1,
    ...values,
  };
}

const evidence: KpiEvidenceV8 = {
  task_id: "task-1",
  unit_id: "MU_POD_METRIC_UNIT",
  source_column_key: "SUCCESS_RATE",
  object_key: "prod-api-01",
  file_path: "output/task-1/kpi_v8/evidence/pod_success_rate.json",
  evaluated_period: "15m",
  points: [
    { timestamp: "2026-12-03T07:10:00Z", value: 99.42, reliability: "Reliable", cause: null },
    { timestamp: "2026-12-03T07:20:00Z", value: 99.38, reliability: "Reliable", cause: null },
  ],
};

function installHappyPath(result: KpiTaskResultV8 = makeResult()) {
  mocks.getResult.mockResolvedValue(result);
  mocks.getEvidence.mockResolvedValue(evidence);
}

function renderPage(taskId = "task-1") {
  return render(
    <MemoryRouter initialEntries={[`/tasks/${taskId}/kpi`]}>
      <Routes>
        <Route path="/tasks/:taskId/kpi" element={<TaskKpiResultPage />} />
        <Route path="/tasks/:taskId" element={<div>任务详情占位</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mocks.getResult.mockReset();
  mocks.getEvidence.mockReset();
});

describe("TaskKpiResultPage v8", () => {
  it("使用 v8 任务快照展示聚合 TopN、质量与缺失信息", async () => {
    installHappyPath(makeResult({ status: "partial" }));
    renderPage();

    expect(await screen.findByRole("heading", { name: "任务 KPI 结果" })).toBeTruthy();
    expect(screen.getByTestId("kpi-v8-attention-total").textContent).toBe("2");
    expect(screen.getByTestId("kpi-v8-missing-total").textContent).toBe("1");
    expect(screen.getByTestId("kpi-v8-conflict-total").textContent).toBe("1");
    expect(screen.getByText("部分数据源解析失败，以下仅展示已发布结果。")).toBeTruthy();

    const rows = screen.getAllByTestId("kpi-v8-result-row");
    expect(rows).toHaveLength(4);
    expect((rows[0] as HTMLElement).textContent).toContain("prod-api-01 / SUCCESS_RATE");
    expect((rows[1] as HTMLElement).textContent).toContain("prod-api-02 / CPU_UTIL");
    expect(within(rows[3] as HTMLElement).getByText("缺失")).toBeTruthy();
    expect(within(rows[3] as HTMLElement).getByText("缺失 12 行")).toBeTruthy();
    expect(within(rows[0] as HTMLElement).getByText("96 / 96 有效行")).toBeTruthy();
    expect(mocks.getEvidence).not.toHaveBeenCalled();
  });

  it("点击 TopN 行后按需加载对应单元、指标列和对象证据", async () => {
    const result = makeResult({ task_id: "task-42" });
    installHappyPath(result);
    renderPage("task-42");

    const firstRow = (await screen.findAllByTestId("kpi-v8-result-row"))[0] as HTMLElement;
    await userEvent.click(within(firstRow).getByRole("button", { name: /查看证据/ }));

    const drawer = await screen.findByRole("dialog", { name: "指标证据" });
    expect(mocks.getEvidence).toHaveBeenCalledTimes(1);
    expect(mocks.getEvidence).toHaveBeenCalledWith(
      "task-42",
      "MU_POD_METRIC_UNIT",
      "SUCCESS_RATE",
      "prod-api-01",
    );
    expect(within(drawer).getAllByText("output/task-1/kpi_v8/evidence/pod_success_rate.json").length).toBeGreaterThan(0);
    expect(within(drawer).getByText("99.42")).toBeTruthy();

    await userEvent.click(within(drawer).getByRole("button", { name: "关闭证据" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(mocks.getEvidence).toHaveBeenCalledTimes(1);
  });

  it("按需读取同对象同指标的最近任务对比，并一致展示清理态", async () => {
    const comparison: KpiTaskComparisonV8 = {
      task_id: "task-42",
      unit_id: "MU_POD_METRIC_UNIT",
      source_column_key: "SUCCESS_RATE",
      object_key: "prod-api-01",
      items: [
        {
          task_id: "task-old",
          state: "available",
          generated_at: "2026-12-02T00:00:00Z",
          value: 99.1,
          evaluated_period: "15m",
          data_status: "with_data",
          judgment_status: "pass",
          need_action: false,
        },
        {
          task_id: "task-42",
          state: "available",
          generated_at: "2026-12-03T00:00:00Z",
          value: 99.42,
          evaluated_period: "15m",
          data_status: "with_data",
          judgment_status: "fail",
          need_action: true,
        },
        {
          task_id: "task-cleaned",
          state: "cleaned",
          generated_at: null,
          value: null,
          evaluated_period: null,
          data_status: null,
          judgment_status: null,
          need_action: null,
        },
      ],
    };
    const result = makeResult({ task_id: "task-42" });
    mocks.getResult.mockResolvedValue(result);
    mocks.compareKpiTaskResultsV8.mockResolvedValue(comparison);
    renderPage("task-42");

    const firstRow = (await screen.findAllByTestId("kpi-v8-result-row"))[0] as HTMLElement;
    await userEvent.click(within(firstRow).getByRole("button", { name: "跨任务对比" }));

    const dialog = await screen.findByRole("dialog", { name: "跨任务对比" });
    expect(mocks.compareKpiTaskResultsV8).toHaveBeenCalledTimes(1);
    expect(mocks.compareKpiTaskResultsV8).toHaveBeenCalledWith("task-42", {
      unit_id: "MU_POD_METRIC_UNIT",
      source_column_key: "SUCCESS_RATE",
      object_key: "prod-api-01",
      limit: 5,
    });
    expect(within(dialog).getByText("99.1")).toBeTruthy();
    expect(within(dialog).getByText("99.42")).toBeTruthy();
    expect(within(dialog).getByText("已清理")).toBeTruthy();
    expect(mocks.getEvidence).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole("button", { name: "关闭对比" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(mocks.compareKpiTaskResultsV8).toHaveBeenCalledTimes(1);
  });

  it("无结果时展示缺失与冲突治理提示，不请求证据", async () => {
    installHappyPath(
      makeResult({
        status: "failed",
        units: [],
        counts: {
          units_total: 0,
          metrics_total: 0,
          metric_results_total: 0,
          needs_attention_total: 0,
          no_data_total: 0,
          conflict_total: 1,
          ignored_columns_total: 0,
        },
        pending_total: 1,
      }),
    );
    renderPage("task-42");

    expect(await screen.findByRole("heading", { name: "当前任务没有 KPI 结果" })).toBeTruthy();
    expect(screen.getByText("冲突指标列 1 个，请在测量单元页完成治理。")).toBeTruthy();
    expect(screen.getByRole("link", { name: "返回任务详情" }).getAttribute("href")).toBe("/tasks/task-42");
    expect(mocks.getEvidence).not.toHaveBeenCalled();
  });

  it("结果加载失败时提供返回任务详情和重试", async () => {
    mocks.getResult.mockRejectedValue(new Error("任务数据已清理"));
    renderPage();

    expect(await screen.findByRole("heading", { name: "KPI 结果加载失败" })).toBeTruthy();
    expect(screen.getByText("任务数据已清理")).toBeTruthy();
    expect(screen.getByRole("link", { name: "返回任务详情" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
  });
});
