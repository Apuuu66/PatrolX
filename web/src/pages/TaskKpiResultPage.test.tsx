import { configure, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import type { components } from "../api/client";
import { TaskKpiResultPage } from "./TaskKpiResultPage";

configure({ asyncUtilTimeout: 5000 });

type KpiTaskSummary = components["schemas"]["KpiTaskSummary"];
type KpiUnitResultPage = components["schemas"]["KpiUnitResultPage"];

const mocks = vi.hoisted(() => ({
  loadTask: vi.fn(),
  loadUnit: vi.fn(),
  loadFiles: vi.fn(),
  listTagOptions: vi.fn(),
}));

vi.mock("../api/kpi046", () => ({
  loadKpiTaskResult: mocks.loadTask,
  loadKpiUnitResult: mocks.loadUnit,
  loadKpiFileResults: mocks.loadFiles,
  listKpiTagOptions: mocks.listTagOptions,
}));

function makeSummary(): KpiTaskSummary {
  return {
    task_id: "task-kpi-046",
    rule_version: "9.0.0",
    network_element_type: "UMF",
    generated_at: "2026-12-14T00:00:00+00:00",
    rule_status: "fail",
    skip_reason: null,
    counts: {
      matched_units: 2,
      files_matched: 3,
      files_pending_candidate: 2,
      files_ignored_unit: 0,
      files_unit_out_of_scope: 1,
      files_unit_disabled: 0,
      files_ne_type_mismatch: 0,
      files_format_error: 0,
      files_unrecognized: 1,
      files_other_fragment: 0,
      files_other_period: 1,
      new_candidates: 4,
      new_metrics: 2,
    },
    units: [
      {
        unit_code: "pod_metric_unit",
        name: "Pod Metric Unit",
        status: "fail",
        period_minutes: 15,
        judged_metrics: 2,
        display_only_metrics: 1,
        fail_objects: 1,
        warn_objects: 1,
        new_metrics: 1,
      },
      {
        unit_code: "call_session_5_0",
        name: "Call Session",
        status: "warn",
        period_minutes: 15,
        judged_metrics: 1,
        display_only_metrics: 0,
        fail_objects: 0,
        warn_objects: 1,
        new_metrics: 1,
      },
    ],
  };
}

function makeUnitPage(): KpiUnitResultPage {
  return {
    unit_code: "pod_metric_unit",
    revision: 2,
    period_minutes: 15,
    status: "fail",
    page: 1,
    page_size: 10,
    total: 2,
    items: [
      {
        object_key: "pod-b|node-a",
        dimensions: ["pod-b", "node-a"],
        status: "warn",
        metrics: [
          {
            metric_id: "metric-cpu",
            column_name: "CPU Usage(%)",
            status: "warn",
            worst_value: 91.2,
            worst_sample: {
              path: "kpi/pod.csv",
              start_time: "2026-12-13 00:15:00",
              value: 91.2,
              threshold: { comparison: "above", warn_value: 90, fail_value: 95, revision: 1 },
            },
            unreliable_rows: 0,
            missing_rows: 1,
          },
        ],
      },
      {
        object_key: "pod-c|node-a",
        dimensions: ["pod-c", "node-a"],
        status: "fail",
        metrics: [
          {
            metric_id: "metric-memory",
            column_name: "Physical Memory Usage(%)",
            status: "not_judged",
            worst_value: null,
            worst_sample: null,
            unreliable_rows: 0,
            missing_rows: 0,
          },
        ],
      },
    ],
  };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/tasks/task-kpi-046/kpi"]}>
      <Routes>
        <Route path="/tasks/:taskId/kpi" element={<TaskKpiResultPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset());
  mocks.loadTask.mockResolvedValue(makeSummary());
  mocks.loadUnit.mockResolvedValue(makeUnitPage());
  mocks.loadFiles.mockResolvedValue({ items: [], page: 1, page_size: 10, total: 0 });
  mocks.listTagOptions.mockResolvedValue([
    { tag_id: "tag-core", preset_key: "core_metric", name: "核心指标", color: "#722ED1", sort_order: 30, enabled: true, created_at: "2026-12-14T00:00:00Z", updated_at: "2026-12-14T00:00:00Z" },
    { tag_id: "tag-oncall", preset_key: "on_call", name: "值班关注", color: "#FA8C16", sort_order: 40, enabled: true, created_at: "2026-12-14T00:00:00Z", updated_at: "2026-12-14T00:00:00Z" },
  ]);
});

describe("TaskKpiResultPage 046", () => {
  it("读取任务首屏并展示测量单元与对象结果", async () => {
    renderPage();

    expect(await screen.findByRole("heading", { name: "Pod Metric Unit" })).toBeTruthy();
    expect(await screen.findByText("pod-b|node-a")).toBeTruthy();
    expect(screen.getByTestId("kpi046-unit-count").textContent).toBe("2");
    expect(screen.getByTestId("kpi046-new-candidates").textContent).toBe("4");
    expect(screen.getByTestId("kpi046-new-metrics").textContent).toBe("2");
    expect(screen.getByText("pod-b|node-a")).toBeTruthy();
    expect(screen.getByText("pod-c|node-a")).toBeTruthy();
    expect(screen.getAllByText("CPU Usage(%)").length).toBeGreaterThan(0).toBeTruthy();
    expect(screen.getByText("91.2")).toBeTruthy();
    expect(screen.getAllByText("fail").length).toBeGreaterThan(0);
    expect(screen.getAllByText("warn").length).toBeGreaterThan(0);
    expect(screen.getAllByText("not_judged").length).toBeGreaterThan(0);
    expect(mocks.loadTask).toHaveBeenCalledWith("task-kpi-046");
    expect(mocks.loadUnit).toHaveBeenCalledWith("task-kpi-046", "pod_metric_unit", {
      page: 1,
      page_size: 10,
    });
  });

  it("按标签筛选单元结果并回到第一页", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole("heading", { name: "Pod Metric Unit" });
    const filter = screen.getByRole("combobox", { name: "按标签筛选" });
    const selector = filter.closest(".ant-select")?.querySelector(".ant-select-selector");
    expect(selector).not.toBeNull();
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.mouseDown(selector as Element);
    await user.click(await screen.findByTitle("核心指标"));

    await expect(mocks.loadUnit).toHaveBeenLastCalledWith("task-kpi-046", "pod_metric_unit", {
      page: 1,
      page_size: 10,
      tag_id: "tag-core",
    });
  });

  it("打开内嵌证据抽屉展示最差采样和阈值", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole("heading", { name: "Pod Metric Unit" });
    const row = screen.getByText("pod-b|node-a").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "查看证据" }));

    expect(await screen.findByRole("dialog", { name: "KPI 指标证据" })).toBeTruthy();
    expect(screen.getByTestId("kpi046-evidence-path").textContent).toBe("kpi/pod.csv");
    expect(screen.getByTestId("kpi046-evidence-value").textContent).toBe("91.2");
    expect(screen.getByText("warn >= 90 / fail >= 95")).toBeTruthy();
  });

  it("不提供重跑或修改归属入口", async () => {
    renderPage();

    await screen.findByRole("heading", { name: "Pod Metric Unit" });
    expect(screen.queryByRole("button", { name: /重跑/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /归属/ })).toBeNull();
    expect(screen.queryByText(/修改归属/)).toBeNull();
  });

  it("任务派生数据清理后展示恢复动作但不重跑", async () => {
    mocks.loadTask.mockRejectedValue(new Error("任务数据已清理"));
    renderPage();

    expect(await screen.findByTestId("kpi046-load-error")).toBeTruthy();
    expect(screen.getByText("任务数据已清理")).toBeTruthy();
    expect(screen.getByRole("button", { name: "返回任务详情" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /重跑/ })).toBeNull();
  });
});
