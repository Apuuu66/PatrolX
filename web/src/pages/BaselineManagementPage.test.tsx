import { configure, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { BaselineManagementPage } from "./BaselineManagementPage";
import type {
  KpiBaselineSuggestionV8,
  KpiBaselineV8,
  KpiThresholdV8,
  KpiThresholdsV8,
} from "../api/kpiV8";

// 并发运行时 antd 渲染较慢，避免 findBy 偶发超时。
configure({ asyncUtilTimeout: 5000 });

const authState = vi.hoisted(() => ({
  canWrite: false,
}));

const mocks = vi.hoisted(() => ({
  createKpiBaselineV8: vi.fn(),
  getKpiThresholdsV8: vi.fn(),
  listKpiBaselineSuggestionsV8: vi.fn(),
  listKpiBaselinesV8: vi.fn(),
  putKpiThresholdsV8: vi.fn(),
}));

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ canWrite: authState.canWrite }),
}));

vi.mock("../api/kpiV8", () => mocks);

const threshold: KpiThresholdV8 = {
  unit_id: "MU_POD_METRIC_UNIT",
  column_key: "call_success_rate",
  success_rate_warn_below: 99.9,
  success_rate_fail_below: 99,
  failure_count_warn_above: 5,
  failure_count_fail_above: 20,
  sustained_points: 3,
  severity: "warn",
  enabled: true,
};

const thresholds: KpiThresholdsV8 = {
  config_version: "cfg-2026.12",
  updated_at: "2026-12-03T00:00:00Z",
  items: [threshold],
};

const baseline: KpiBaselineV8 = {
  baseline_id: "baseline-1",
  version: "cfg-2026.12",
  unit_id: "MU_POD_METRIC_UNIT",
  column_key: "memory_usage",
  object_selector: { namespace: "default", pod_name: "pod-a" },
  value: 42.5,
  source_task_id: "task-old",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-02T00:00:00Z",
};

const suggestion: KpiBaselineSuggestionV8 = {
  version: "cfg-2026.12",
  unit_id: "MU_POD_METRIC_UNIT",
  column_key: "memory_usage",
  p95: 43.2,
  p99: 47.8,
  source_task_id: "task-new",
};

function installHappyPath() {
  mocks.getKpiThresholdsV8.mockResolvedValue(thresholds);
  mocks.listKpiBaselinesV8.mockResolvedValue({
    items: [baseline],
    page: 1,
    page_size: 50,
    total: 1,
  });
  mocks.listKpiBaselineSuggestionsV8.mockResolvedValue({
    items: [suggestion],
    page: 1,
    page_size: 50,
    total: 1,
  });
}

function renderPage() {
  return render(
    <MemoryRouter>
      <App>
        <BaselineManagementPage />
      </App>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  authState.canWrite = false;
  Object.values(mocks).forEach((mock) => mock.mockReset());
});

describe("BaselineManagementPage v8 阈值基线配置", () => {
  it("加载 v8 阈值、基线和最近任务建议，并说明对象选择器最具体匹配", async () => {
    installHappyPath();
    renderPage();

    expect(await screen.findByTestId("threshold-row")).toBeTruthy();
    expect(screen.getByText("MU_POD_METRIC_UNIT / call_success_rate")).toBeTruthy();
    expect(screen.getByText("成功率 ≥ 99.9%")).toBeTruthy();
    expect(screen.getByText("失败数 ≤ 5 · 持续 3 点")).toBeTruthy();

    const row = screen.getByTestId("baseline-row");
    expect(within(row).getByText("namespace=default, pod_name=pod-a")).toBeTruthy();
    expect(within(row).getByText("2 个字段 · 字段越多匹配越具体")).toBeTruthy();

    const suggestionCard = screen.getByTestId("baseline-suggestion");
    expect(within(suggestionCard).getByText("P95 43.2 · P99 47.8")).toBeTruthy();
    expect(within(suggestionCard).getByText("来源任务 task-new")).toBeTruthy();
    expect(within(suggestionCard).getByRole("button", { name: "采纳 P95" })).toHaveProperty("disabled", true);
  });

  it("管理员编辑阈值后以整体配置保存", async () => {
    const user = userEvent.setup();
    authState.canWrite = true;
    installHappyPath();
    mocks.putKpiThresholdsV8.mockResolvedValue({
      ...thresholds,
      config_version: "cfg-2026.12.1",
    });
    renderPage();

    await user.click(await screen.findByRole("button", { name: "编辑阈值" }));
    const dialog = await screen.findByRole("dialog", { name: "编辑阈值" });
    const warnInput = within(dialog).getByLabelText("成功率告警下界") as HTMLInputElement;
    await user.clear(warnInput);
    await user.type(warnInput, "99.95");
    await user.click(within(dialog).getByRole("button", { name: /^保\s*存$/ }));

    await waitFor(() => expect(mocks.putKpiThresholdsV8).toHaveBeenCalledTimes(1));
    expect(mocks.putKpiThresholdsV8).toHaveBeenCalledWith({
      config_version: "cfg-2026.12",
      items: [{ ...threshold, success_rate_warn_below: 99.95 }],
    });
    expect(await screen.findByText("阈值配置已保存。")).toBeTruthy();
  });

  it("管理员采纳建议时创建带来源任务的长期基线", async () => {
    const user = userEvent.setup();
    authState.canWrite = true;
    installHappyPath();
    mocks.createKpiBaselineV8.mockResolvedValue({
      ...baseline,
      baseline_id: "baseline-new",
      value: suggestion.p95,
      source_task_id: suggestion.source_task_id,
    });
    renderPage();

    const card = await screen.findByTestId("baseline-suggestion");
    await user.click(within(card).getByRole("button", { name: "采纳 P95" }));

    await waitFor(() => expect(mocks.createKpiBaselineV8).toHaveBeenCalledTimes(1));
    expect(mocks.createKpiBaselineV8).toHaveBeenCalledWith({
      version: suggestion.version,
      unit_id: suggestion.unit_id,
      column_key: suggestion.column_key,
      object_selector: null,
      value: suggestion.p95,
      source_task_id: suggestion.source_task_id,
    });
    expect(await screen.findByText("基线已采纳。")).toBeTruthy();
  });

  it("加载失败时展示可重试错误", async () => {
    mocks.getKpiThresholdsV8.mockRejectedValue(new Error("阈值加载失败"));
    renderPage();

    expect(await screen.findByText("配置加载失败")).toBeTruthy();
    expect(screen.getByText("阈值加载失败")).toBeTruthy();
    expect(screen.getByRole("button", { name: /重试/ })).toBeTruthy();
  });
});
