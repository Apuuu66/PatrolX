import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "../api/client";
import {
  makeKpiEvidenceV7,
  type KpiMetricEvidenceV7,
} from "../test/kpiV7Fixtures";
import { TaskKpiResultPage } from "./TaskKpiResultPage";

type KpiTaskSummaryV7 = components["schemas"]["KpiTaskSummaryV7"];
type KpiMetricResultPageV7 = components["schemas"]["KpiMetricResultPageV7"];
type KpiMetricResultV7 = components["schemas"]["KpiMetricResultV7"];
type KpiResultViewV7 = components["schemas"]["KpiResultViewV7Enum"];

const mocks = vi.hoisted(() => {
  class ApiError extends Error {
    code: string;
    status: number;
    detail?: unknown;

    constructor(code: string, message: string, status = 400, detail?: unknown) {
      super(message);
      this.name = "ApiError";
      this.code = code;
      this.status = status;
      this.detail = detail;
    }
  }

  const setOption = vi.fn();
  const resize = vi.fn();
  const dispose = vi.fn();
  const init = vi.fn(() => ({ setOption, resize, dispose }));

  return {
    ApiError,
    get: vi.fn(),
    chart: { init, setOption, resize, dispose },
  };
});

vi.mock("../api/http", () => ({
  ApiError: mocks.ApiError,
  v7Client: { GET: mocks.get },
}));
vi.mock("../lib/echarts", () => ({ default: { init: mocks.chart.init } }));

import { ApiError } from "../api/http";

const SUMMARY_COUNTS = {
  measurement_units_total: 2,
  measurement_units_ready: 2,
  measurement_units_empty: 0,
  measurement_units_skipped: 0,
  measurement_units_unjudgeable: 0,
  measurement_units_configuration_conflict: 0,
  measurement_units_data_error: 0,
  metric_results_total: 3,
  needs_attention_total: 2,
  team_focus_total: 1,
  all_metrics_total: 3,
  data_error_total: 1,
  unjudgeable_total: 0,
  no_baseline_total: 0,
  evidence_available_total: 3,
};

const PRIMARY_BEHAVIOR_COUNTS = {
  display_only: 1,
  success_rate: 0,
  failure_count: 0,
  cpu_guard: 2,
  memory_guard: 0,
};

function makeSummary(overrides: Partial<KpiTaskSummaryV7> = {}): KpiTaskSummaryV7 {
  return {
    task_id: "task-1",
    result_contract_version: "v7",
    rule_version: "7.0.0",
    generation_id: "g-1",
    published_at: "2026-11-30T10:00:00.000Z",
    result_state: "ready",
    state_reason: null,
    task_context: {
      province: "江苏",
      operator: "中国移动",
      product: "路由器",
      version: "V1",
    },
    counts: SUMMARY_COUNTS,
    primary_behavior_counts: PRIMARY_BEHAVIOR_COUNTS,
    units: [
      {
        measurement_unit_id: "pod_metric_unit",
        measurement_unit_name: "Pod Metric Unit",
        measurement_unit_name_en: "Pod Metric Unit",
        measurement_unit_type: "pod_metric_unit",
        status: "ready",
        status_reason: null,
        window: {
          anchor_date: "2026-11-30",
          start_at: "2026-11-28T00:00:00.000Z",
          end_at: "2026-11-30T23:59:59.000Z",
          timezone: "Asia/Shanghai",
        },
        selection: { volume: 0, period_minutes: 15, source_files: [] },
        metric_results_total: 3,
        needs_attention_total: 2,
      },
    ],
    ...overrides,
  };
}

function makeMetric(
  metricResultId: string,
  overrides: Partial<KpiMetricResultV7> = {},
): KpiMetricResultV7 {
  return {
    metric_result_id: metricResultId,
    measurement_unit_id: "pod_metric_unit",
    object: { object_key: "pod-a", display_name: "pod-a" },
    metric: {
      metric_definition_id: "md-cpu",
      metric_id: "cpu_max_usage",
      name_zh: "CPU Max Usage(%)",
      name_en: "CPU Max Usage",
      unit_code: "percent",
      display_unit: "%",
      source_column: "CPU Max Usage(%)",
    },
    primary_behavior: "cpu_guard",
    primary_behavior_label: "CPU 看护",
    additional_tags: [
      { tag_id: "tag-team", code: "team_focus", name: "团队关注", color: null },
    ],
    is_team_focus: true,
    status: "attention",
    status_reason: "当天最大值高于基线",
    status_detail: "当天最大值 78.2% 高于基线 58.0%",
    today: {
      date: "2026-11-30",
      value: 78.2,
      aggregation: "max",
      daily_unit_code: "percent",
      point_count: 96,
    },
    trend: [
      { date: "2026-11-28", value: 60.4, aggregation: "max", point_count: 96 },
      { date: "2026-11-29", value: 75.8, aggregation: "max", point_count: 96 },
      { date: "2026-11-30", value: 78.2, aggregation: "max", point_count: 96 },
    ],
    baseline: { status: "configured", value: 58, frozen_at: "2026-11-30T09:00:00.000Z" },
    data_quality: {
      input_point_count: 96,
      effective_point_count: 96,
      invalid_time_count: 0,
      not_reliable_count: 0,
      nonempty_cause_count: 0,
      invalid_value_count: 0,
    },
    evidence: { available: true, evidence_id: "ev-1", unavailable_reason: null },
    ...overrides,
  };
}

const INDEX_SHARD = {
  path: "result-index/shard-0000.json",
  shard_kind: "view" as const,
  size_bytes: 512,
  sha256: "0".repeat(64),
  entry_count: 3,
  ordinal_start: 0,
  ordinal_end: 2,
};

const LOOKUP_SHARD = {
  path: "result-index/lookup-0000.json",
  shard_kind: "lookup" as const,
  size_bytes: 512,
  sha256: "1".repeat(64),
  entry_count: 3,
};

function makePage(
  items: KpiMetricResultV7[],
  overrides: Partial<KpiMetricResultPageV7> = {},
): KpiMetricResultPageV7 {
  return {
    schema_version: "patrolx.kpi.result/1",
    task_id: "task-1",
    generation_id: "g-1",
    generated_at: "2026-11-30T10:00:00.000Z",
    result_state: "ready",
    state_reason: null,
    config_snapshot: {
      path: "config-snapshot.json",
      size_bytes: 1024,
      sha256: "2".repeat(64),
    },
    measurement_units: [
      {
        measurement_unit_id: "pod_metric_unit",
        measurement_unit_name: "Pod Metric Unit",
        measurement_unit_name_en: "Pod Metric Unit",
        measurement_unit_type: "pod_metric_unit",
        status: "ready",
        status_reason: null,
        window: {
          anchor_date: "2026-11-30",
          start_at: "2026-11-28T00:00:00.000Z",
          end_at: "2026-11-30T23:59:59.000Z",
          timezone: "Asia/Shanghai",
        },
        selection: { volume: 0, period_minutes: 15, source_files: [] },
      },
    ],
    counts: {
      metric_results_total: items.length,
      needs_attention_total: items.length,
      team_focus_total: items.length,
      all_metrics_total: items.length,
      evidence_files_total: items.length,
    },
    primary_behavior_counts: PRIMARY_BEHAVIOR_COUNTS,
    views: {
      needs_attention: { total: items.length, index_shards: [INDEX_SHARD] },
      team_focus: { total: items.length, index_shards: [INDEX_SHARD] },
      all: { total: items.length, index_shards: [INDEX_SHARD] },
    },
    lookup: {
      algorithm: "fnv1a32",
      partition_count: 8,
      partitions: Array.from({ length: 8 }, (_, partition) => ({
        partition,
        index_shard: LOOKUP_SHARD,
      })),
    },
    result_shards: [],
    shard_totals: {
      row_count: items.length,
      row_shard_count: 1,
      index_shard_count: 1,
      shard_file_count: 2,
      shard_size_bytes: 1024,
      max_shard_size_bytes: 512,
      max_row_shard_rows: items.length,
    },
    items,
    page: 1,
    page_size: 50,
    total: items.length,
    view: "all",
    view_total: items.length,
    ...overrides,
  };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/tasks/task-1/kpi"]}>
      <Routes>
        <Route path="/tasks/:taskId/kpi" element={<TaskKpiResultPage />} />
        <Route path="/tasks/:taskId" element={<div>任务详情占位</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

function installHappyPath(
  options: {
    page?: KpiMetricResultPageV7;
    summary?: KpiTaskSummaryV7;
    evidence?: KpiMetricEvidenceV7;
  } = {},
) {
  const summary = options.summary ?? makeSummary();
  mocks.get.mockImplementation(
    async (path: string, init?: { params?: { query?: Record<string, unknown> } }) => {
      if (path.endsWith("/summary")) return { data: summary, error: undefined };
      if (path.endsWith("/metrics")) {
        const requestedView = (init?.params?.query?.view as KpiResultViewV7 | undefined) ?? "needs_attention";
        const page = options.page
          ? { ...options.page, view: requestedView }
          : makePage([makeMetric("result-1")], { view: requestedView });
        return { data: page, error: undefined };
      }
      if (path.endsWith("/evidence")) {
        return { data: options.evidence ?? makeKpiEvidenceV7(), error: undefined };
      }
      throw new Error(`unexpected request: ${path}`);
    },
  );
  return summary;
}

function evidenceCalls(): Array<{
  path: string;
  params: { path?: Record<string, unknown>; query?: Record<string, unknown> } | undefined;
}> {
  return mocks.get.mock.calls
    .filter((call) => String(call[0]).endsWith("/evidence"))
    .map((call) => ({
      path: String(call[0]),
      params: (call[1] as { params?: { path?: Record<string, unknown>; query?: Record<string, unknown> } } | undefined)
        ?.params,
    }));
}

function metricCalls(): Array<{ path: string; query: Record<string, unknown> | undefined }> {
  return mocks.get.mock.calls
    .filter((call) => String(call[0]).endsWith("/metrics"))
    .map((call) => ({
      path: String(call[0]),
      query: (call[1] as { params?: { query?: Record<string, unknown> } } | undefined)?.params?.query,
    }));
}

beforeEach(() => {
  mocks.get.mockReset();
});

describe("TaskKpiResultPage", () => {
  it("默认进入需处理视图，视图计数来自 summary.counts，且首屏不请求证据", async () => {
    installHappyPath();

    renderPage();

    expect(await screen.findByRole("heading", { name: "KPI 巡检结果" })).toBeTruthy();
    await waitFor(() => expect(metricCalls()).toHaveLength(1));
    expect(metricCalls()[0]?.query).toMatchObject({ view: "needs_attention", page: 1 });

    const tablist = screen.getByRole("tablist", { name: "KPI 结果视图" });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent?.replace(/\s+/g, " "))).toEqual([
      "需处理 2",
      "团队关注 1",
      "全部指标 3",
    ]);
    expect(within(tablist).getByRole("tab", { name: /需处理/ }).getAttribute("aria-selected")).toBe("true");

    expect(mocks.get.mock.calls.some((call) => String(call[0]).includes("evidence"))).toBe(false);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("CPU Max Usage(%)")).toBeTruthy();
    const row = screen.getByTestId("kpi-v7-result-row");
    expect(within(row).getByText("需处理")).toBeTruthy();
  });

  it("切换团队关注和全部指标时只重新请求 metrics，不改变全局计数也不请求证据", async () => {
    installHappyPath();

    renderPage();

    await screen.findByRole("heading", { name: "KPI 巡检结果" });
    await waitFor(() => expect(metricCalls()).toHaveLength(1));
    const summaryCallsBefore = mocks.get.mock.calls.filter((call) =>
      String(call[0]).endsWith("/summary"),
    ).length;

    await userEvent.click(screen.getByRole("tab", { name: /团队关注/ }));
    await waitFor(() => expect(metricCalls()).toHaveLength(2));
    expect(metricCalls()[1]?.query).toMatchObject({ view: "team_focus" });

    await userEvent.click(screen.getByRole("tab", { name: /全部指标/ }));
    await waitFor(() => expect(metricCalls()).toHaveLength(3));
    expect(metricCalls()[2]?.query).toMatchObject({ view: "all" });

    const summaryCallsAfter = mocks.get.mock.calls.filter((call) =>
      String(call[0]).endsWith("/summary"),
    ).length;
    expect(summaryCallsAfter).toBe(summaryCallsBefore);
    expect(mocks.get.mock.calls.some((call) => String(call[0]).includes("evidence"))).toBe(false);

    const tabsAfterSwitch = screen.getAllByRole("tab");
    expect(tabsAfterSwitch.map((tab) => tab.textContent?.replace(/\s+/g, " ").trim())).toEqual([
      "需处理 2",
      "团队关注 1",
      "全部指标 3",
    ]);
  });

  it("result_state=empty 时显式展示无结果状态，不请求 metrics 也不显示成功", async () => {
    installHappyPath({
      summary: makeSummary({
        result_state: "empty",
        state_reason: "no_matching_files",
        counts: {
          ...SUMMARY_COUNTS,
          metric_results_total: 0,
          needs_attention_total: 0,
          team_focus_total: 0,
          all_metrics_total: 0,
          data_error_total: 0,
          evidence_available_total: 0,
        },
      }),
    });

    renderPage();

    const empty = await screen.findByRole("status", { name: "KPI 结果为空" });
    expect(within(empty).getByText("当前任务没有 KPI 结果")).toBeTruthy();
    expect(within(empty).getByText("任务范围内没有匹配的 KPI 文件")).toBeTruthy();
    expect(screen.queryByText("结果完整")).toBeNull();
    expect(screen.queryByText("正常")).toBeNull();
    expect(metricCalls()).toHaveLength(0);
  });

  it("当前视图没有结果时展示视图空状态，而不是成功或空白", async () => {
    installHappyPath({ page: makePage([], { view: "needs_attention", view_total: 0 }) });

    renderPage();

    const empty = await screen.findByRole("status", { name: "需处理为空" });
    expect(within(empty).getByText("当前没有需要处理的指标")).toBeTruthy();
    expect(screen.queryByTestId("kpi-v7-result-row")).toBeNull();
  });

  it("任务数据已清理时展示一致状态并返回任务详情", async () => {
    mocks.get.mockImplementation(async (path: string) => {
      if (path.endsWith("/summary")) {
        throw new ApiError("scene_cleaned", "任务数据已清理", 410);
      }
      throw new Error(`unexpected request: ${path}`);
    });

    renderPage();

    const state = await screen.findByRole("alert");
    expect(within(state).getByText("任务数据已清理")).toBeTruthy();
    expect(
      within(state).getByText("该任务的 KPI 结果文件已按保留策略清理，历史快照不可再查看。"),
    ).toBeTruthy();
    expect(screen.queryByRole("tablist")).toBeNull();

    await userEvent.click(within(state).getByRole("button", { name: "返回任务详情" }));
    expect(await screen.findByText("任务详情占位")).toBeTruthy();
  });

  it("无 v7 snapshot 时展示重建提示并返回任务详情", async () => {
    mocks.get.mockImplementation(async (path: string) => {
      if (path.endsWith("/summary")) {
        throw new ApiError("kpi_result_not_ready", "结果尚未发布", 409, {
          reason: "publish_failed",
        });
      }
      throw new Error(`unexpected request: ${path}`);
    });

    renderPage();

    const state = await screen.findByRole("alert");
    expect(within(state).getByText("当前任务需要重建")).toBeTruthy();
    expect(
      within(state).getByText("该任务没有 v7 KPI 结果快照。旧结果不迁移，也不参与本次判读。"),
    ).toBeTruthy();
    expect(screen.queryByRole("tablist")).toBeNull();

    await userEvent.click(within(state).getByRole("button", { name: "返回任务详情并重建" }));
    expect(await screen.findByText("任务详情占位")).toBeTruthy();
  });

  it("结果发布忙碌时展示可重试状态，重试成功后进入结果页", async () => {
    let attempts = 0;
    mocks.get.mockImplementation(async (path: string) => {
      if (path.endsWith("/summary")) {
        attempts += 1;
        if (attempts === 1) {
          throw new ApiError("kpi_result_busy", "结果正在发布", 409);
        }
        return { data: makeSummary(), error: undefined };
      }
      if (path.endsWith("/metrics")) {
        return { data: makePage([makeMetric("result-1")]), error: undefined };
      }
      throw new Error(`unexpected request: ${path}`);
    });

    renderPage();

    const busy = await screen.findByRole("status", { name: "KPI 结果忙碌" });
    expect(within(busy).getByText("KPI 结果正在发布")).toBeTruthy();

    await userEvent.click(within(busy).getByRole("button", { name: "重试" }));

    expect(await screen.findByRole("heading", { name: "KPI 巡检结果" })).toBeTruthy();
    await waitFor(() => expect(metricCalls()).toHaveLength(1));
    expect(screen.queryByRole("status", { name: "KPI 结果忙碌" })).toBeNull();
  });

  it("结果状态为 partial 时展示部分可用提示，但不隐藏已发布结果", async () => {
    installHappyPath({
      summary: makeSummary({ result_state: "partial", state_reason: "partial_source_errors" }),
    });

    renderPage();

    expect(await screen.findByRole("heading", { name: "KPI 巡检结果" })).toBeTruthy();
    const notice = await screen.findByRole("note");
    expect(within(notice).getByText(/部分数据源解析失败/)).toBeTruthy();
    expect(screen.getByText("CPU Max Usage(%)")).toBeTruthy();
  });
  it("组合筛选只影响当前页结果，不改变全局计数或触发额外请求", async () => {
    const user = userEvent.setup();
    const podUnit = {
      measurement_unit_id: "pod_metric_unit",
      measurement_unit_name: "Pod Metric Unit",
      measurement_unit_name_en: "Pod Metric Unit",
      measurement_unit_type: "pod_metric_unit" as const,
      status: "ready" as const,
      status_reason: null,
      window: {
        anchor_date: "2026-11-30",
        start_at: "2026-11-28T00:00:00.000Z",
        end_at: "2026-11-30T23:59:59.000Z",
        timezone: "Asia/Shanghai",
      },
      selection: { volume: 0, period_minutes: 15, source_files: [] },
    };
    const containerUnit = {
      ...podUnit,
      measurement_unit_id: "container_metric_unit",
      measurement_unit_name: "Container Metric Unit",
      measurement_unit_name_en: "Container Metric Unit",
      measurement_unit_type: "container_metric_unit" as const,
    };
    const cpu = makeMetric("result-cpu", {
      additional_tags: [
        { tag_id: "tag-team", code: "team_focus", name: "团队关注", color: null },
        { tag_id: "tag-media", code: "media", name: "媒体", color: null },
      ],
    });
    const memory = makeMetric("result-memory", {
      measurement_unit_id: "container_metric_unit",
      primary_behavior: "memory_guard",
      primary_behavior_label: "内存看护",
      additional_tags: [{ tag_id: "tag-media", code: "media", name: "媒体", color: null }],
    });
    const success = makeMetric("result-success", {
      measurement_unit_id: "container_metric_unit",
      primary_behavior: "success_rate",
      primary_behavior_label: "成功率关注",
      additional_tags: [],
    });

    installHappyPath({
      page: makePage([cpu, memory, success], {
        measurement_units: [podUnit, containerUnit],
      }),
    });

    renderPage();

    expect(await screen.findByRole("heading", { name: "KPI 巡检结果" })).toBeTruthy();
    await waitFor(() => expect(screen.getAllByTestId("kpi-v7-result-row")).toHaveLength(3));
    expect(metricCalls()).toHaveLength(1);

    const filterBar = () => screen.getByRole("search", { name: "KPI 结果筛选" });
    await user.selectOptions(within(filterBar()).getByLabelText("主行为"), "cpu_guard");
    expect(screen.getAllByTestId("kpi-v7-result-row")).toHaveLength(1);
    expect(screen.getByText("CPU Max Usage(%)")).toBeTruthy();

    const tablist = screen.getByRole("tablist", { name: "KPI 结果视图" });
    expect(
      within(tablist)
        .getAllByRole("tab")
        .map((tab) => tab.textContent?.replace(/\s+/g, " ")),
    ).toEqual(["需处理 2", "团队关注 1", "全部指标 3"]);

    await user.click(
      within(filterBar().querySelector("fieldset") as HTMLElement).getByRole("checkbox", {
        name: "媒体",
      }),
    );
    expect(screen.getAllByTestId("kpi-v7-result-row")).toHaveLength(1);

    await user.type(within(filterBar()).getByLabelText("关键字"), "success");
    expect(await screen.findByRole("status", { name: "筛选结果为空" })).toBeTruthy();
    expect(screen.queryByTestId("kpi-v7-result-row")).toBeNull();
    expect(metricCalls()).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "清除筛选" }));
    expect(screen.getAllByTestId("kpi-v7-result-row")).toHaveLength(3);
    expect(screen.getByTestId("kpi-v7-filter-count").textContent).toContain("3 项");
  });

  it("点击查看才按需打开目标证据，且不改变结果排序", async () => {
    const user = userEvent.setup();
    const cpu = makeMetric("result-cpu", {
      status: "attention",
      object: { object_key: "pod-a", display_name: "pod-a" },
    });
    const memory = makeMetric("result-memory", {
      status: "normal",
      status_reason: null,
      status_detail: null,
      object: { object_key: "pod-b", display_name: "pod-b" },
      metric: {
        metric_definition_id: "md-memory",
        metric_id: "physical_memory_usage",
        name_zh: "Memory Usage(%)",
        name_en: "Memory Usage",
        unit_code: "percent",
        display_unit: "%",
        source_column: "Memory Usage(%)",
      },
    });

    installHappyPath({
      page: makePage([memory, cpu]),
      evidence: makeKpiEvidenceV7({
        result_id: "result-memory",
        object: { object_key: "pod-b", display_name: "pod-b" },
        metric: {
          metric_definition_id: "md-memory",
          metric_id: "physical_memory_usage",
          name_zh: "Memory Usage(%)",
          name_en: "Memory Usage",
          unit_code: "percent",
          display_unit: "%",
          primary_behavior: "memory_guard",
          source_column: "Memory Usage(%)",
          additional_tags: [],
        },
      }),
    });

    renderPage();

    await waitFor(() => expect(screen.getAllByTestId("kpi-v7-result-row")).toHaveLength(2));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(evidenceCalls()).toHaveLength(0);

    const rows = screen.getAllByTestId("kpi-v7-result-row");
    expect(rows.map((row) => row.getAttribute("data-metric-result-id"))).toEqual([
      "result-cpu",
      "result-memory",
    ]);

    await user.click(within(rows[1]!).getByRole("button", { name: "查看" }));

    const dialog = await screen.findByRole("dialog", { name: "Memory Usage(%)证据" });
    expect(within(dialog).getByTestId("kpi-v7-evidence-object").textContent).toBe("pod-b");
    expect(evidenceCalls()).toHaveLength(1);
    expect(evidenceCalls()[0]?.path).toBe(
      "/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence",
    );
    expect(evidenceCalls()[0]?.params).toMatchObject({
      path: { task_id: "task-1", metric_result_id: "result-memory" },
      query: { generation_id: "g-1" },
    });

    expect(
      screen.getAllByTestId("kpi-v7-result-row").map((row) => row.getAttribute("data-metric-result-id")),
    ).toEqual(["result-cpu", "result-memory"]);

    await user.click(within(dialog).getByRole("button", { name: "关闭" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(evidenceCalls()).toHaveLength(1);
  });
});
