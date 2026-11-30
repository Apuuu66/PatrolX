import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import {
  makeMeasurementUnitV7,
  makeMetricDefinitionV7,
  makeTagV7,
  type KpiMetricDefinitionV7,
  type KpiTagV7,
} from "../test/kpiV7Fixtures";
import { MetricsLabelsPage } from "./MetricsLabelsPage";

// 全量并发运行时 antd 页面渲染较慢，默认 1s 的 findBy 超时会偶发误报。
configure({ asyncUtilTimeout: 5000 });

const authState = vi.hoisted(() => ({
  user: null as { username: string; role: string } | null,
  canWrite: false,
}));

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({
    user: authState.user,
    login: vi.fn(),
    logout: vi.fn(),
    canWrite: authState.canWrite,
  }),
}));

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

  return { ApiError, get: vi.fn(), patch: vi.fn() };
});

vi.mock("../api/http", () => ({
  ApiError: mocks.ApiError,
  v7Client: { GET: mocks.get, PATCH: mocks.patch },
}));

interface GetInit {
  params?: {
    path?: Record<string, unknown>;
    query?: Record<string, unknown>;
  };
}

const podUnit = makeMeasurementUnitV7({
  measurement_unit_id: "pod_metric_unit",
  measurement_unit_type: "pod_metric_unit",
  name_zh: "Pod 指标单元",
  name_en: "Pod Metric Unit",
});

const containerUnit = makeMeasurementUnitV7({
  measurement_unit_id: "container_metric_unit",
  measurement_unit_type: "container_metric_unit",
  name_zh: "Container 指标单元",
  name_en: "Container Metric Unit",
});

const teamTag = makeTagV7();
const mediaTag = makeTagV7({
  tag_id: "tag-media",
  code: "media",
  name: "媒体",
  description: "媒体业务重点关注",
  color: "#fa8c16",
  sort_order: 20,
  usage_count: 1,
});

const knownMetric = makeMetricDefinitionV7();

const unknownMetric = makeMetricDefinitionV7({
  metric_definition_id: "md-unknown",
  metric_id: "new_metric_x",
  name_zh: "新发现指标",
  name_en: "New Discovered Metric",
  primary_behavior: "display_only",
  primary_behavior_label: "仅展示",
  additional_tags: [],
  lifecycle_state: "pending",
  source: "discovered",
  binding_count: 1,
  measurement_units: [
    {
      measurement_unit_id: "pod_metric_unit",
      name_zh: "Pod 指标单元",
      name_en: "Pod Metric Unit",
      measurement_unit_type: "pod_metric_unit",
      binding_count: 1,
    },
  ],
  origin_task_id: "task-1",
  origin_file: "kpi/pod.csv",
});

function installHappyPath(options: {
  metrics?: KpiMetricDefinitionV7[];
  tags?: KpiTagV7[];
} = {}) {
  const metrics = options.metrics ?? [knownMetric, unknownMetric];
  const tags = options.tags ?? [teamTag, mediaTag];
  mocks.get.mockImplementation(async (path: string, _init?: GetInit) => {
    if (path === "/api/v7/kpi/metrics") {
      return { data: { items: metrics, page: 1, page_size: 20, total: metrics.length } };
    }
    if (path === "/api/v7/kpi/measurement-units") {
      return {
        data: {
          items: [podUnit, containerUnit],
          page: 1,
          page_size: 200,
          total: 2,
        },
      };
    }
    if (path === "/api/v7/kpi/tags") {
      return { data: { items: tags, page: 1, page_size: 200, total: tags.length } };
    }
    throw new Error(`unexpected GET ${path}`);
  });
}

function renderPage() {
  return render(
    <MemoryRouter>
      <App>
        <MetricsLabelsPage />
      </App>
    </MemoryRouter>,
  );
}

async function openSelect(label: string) {
  const user = userEvent.setup();
  const combobox = screen.getByRole("combobox", { name: label });
  const selector = combobox.closest(".ant-select")?.querySelector(".ant-select-selector");
  expect(selector).toBeTruthy();
  fireEvent.mouseDown(selector as Element);
  return user;
}

beforeEach(() => {
  authState.user = null;
  authState.canWrite = false;
  mocks.get.mockReset();
  mocks.patch.mockReset();
});

describe("MetricsLabelsPage v7 指标标签", () => {
  it("展示指标、固定主行为与带颜色的附加标签，不提供主行为定义编辑入口", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
    expect(screen.getByText("团队关注")).toBeTruthy();
    expect(screen.getByText(/主行为标签固定为/)).toBeTruthy();
    expect(
      screen.queryByRole("button", {
        name: /新增主行为|创建主行为|编辑主行为定义|删除主行为/,
      }),
    ).toBeNull();

    const dots = document.querySelectorAll(".kpi-v7-color-dot");
    expect(dots.length).toBeGreaterThan(0);
    expect(
      Array.from(dots).some(
        (dot) => (dot as HTMLElement).style.background === "rgb(22, 119, 255)",
      ),
    ).toBe(true);
  });

  it("未识别指标保持仅展示且无附加标签，不按名称相似度猜测", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    const row = (await screen.findByText("新发现指标")).closest("tr") as HTMLElement;
    expect(row).toBeTruthy();
    expect(within(row).getByText("仅展示")).toBeTruthy();
    expect(within(row).getByText("未添加 · 待人工确认")).toBeTruthy();
    expect(within(row).queryByText("团队关注")).toBeNull();
    expect(within(row).queryByText("媒体")).toBeNull();
    expect(within(row).getByText("待确认")).toBeTruthy();
  });

  it("管理员编辑主行为单选、附加标签多选并保存，只调用指标定义接口", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.patch.mockResolvedValue({
      data: makeMetricDefinitionV7({
        primary_behavior: "memory_guard",
        primary_behavior_label: "内存看护",
        additional_tags: [
          { tag_id: "tag-team", code: "team_focus", name: "团队关注", color: "#1677ff" },
          { tag_id: "tag-media", code: "media", name: "媒体", color: "#fa8c16" },
        ],
        revision: 2,
      }),
    });
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
    await userEvent.click(screen.getAllByRole("button", { name: "编辑标签" })[0] as HTMLElement);

    expect(await screen.findByText("编辑指标标签：CPU Max Usage(%)")).toBeTruthy();
    await userEvent.click(screen.getByRole("radio", { name: "内存看护" }));

    const user = await openSelect("附加标签");
    const mediaOption = (await screen.findByTitle("媒体")).closest(".ant-select-item-option");
    expect(mediaOption).toBeTruthy();
    await user.click(mediaOption as Element);

    await user.click(screen.getByRole("button", { name: "保存标签配置" }));

    await waitFor(() => expect(mocks.patch).toHaveBeenCalledTimes(1));
    const [path, init] = mocks.patch.mock.calls[0] as [string, GetInit & { body?: unknown }];
    expect(path).toBe("/api/v7/kpi/metrics/{metric_definition_id}");
    expect(init.params?.path).toEqual({ metric_definition_id: "md-cpu" });
    expect(init.body).toMatchObject({
      expected_revision: 1,
      primary_behavior: "memory_guard",
      tag_ids: ["tag-team", "tag-media"],
      lifecycle_state: "confirmed",
    });
    expect(
      mocks.patch.mock.calls.every(([callPath]) => callPath === "/api/v7/kpi/metrics/{metric_definition_id}"),
    ).toBe(true);
  });

  it("待确认指标可在抽屉中确认绑定，且只影响后续巡检", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.patch.mockResolvedValue({
      data: makeMetricDefinitionV7({
        metric_definition_id: "md-unknown",
        primary_behavior: "display_only",
        primary_behavior_label: "仅展示",
        additional_tags: [],
        lifecycle_state: "confirmed",
        revision: 2,
      }),
    });
    renderPage();

    const row = (await screen.findByText("新发现指标")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "编辑标签" }));

    await screen.findByText("编辑指标标签：新发现指标");
    expect(screen.getByText(/保存只影响后续巡检/)).toBeTruthy();
    await userEvent.click(screen.getByRole("radio", { name: "确认绑定，进入后续巡检配置" }));
    await userEvent.click(screen.getByRole("button", { name: "保存标签配置" }));

    await waitFor(() => expect(mocks.patch).toHaveBeenCalledTimes(1));
    const [, init] = mocks.patch.mock.calls[0] as [string, GetInit & { body?: unknown }];
    expect(init.params?.path).toEqual({ metric_definition_id: "md-unknown" });
    expect(init.body).toMatchObject({
      expected_revision: 1,
      primary_behavior: "display_only",
      tag_ids: [],
      lifecycle_state: "confirmed",
    });
  });

  it("viewer 只读，不展示编辑入口", async () => {
    authState.user = { username: "viewer", role: "viewer" };
    authState.canWrite = false;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "编辑标签" })).toBeNull();
    expect(screen.getAllByText("只读").length).toBeGreaterThan(0);
  });

  it("筛选条件按测量单元、主行为、附加标签和确认状态传递", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();

    let user = await openSelect("按主行为筛选");
    const cpuOption = (await screen.findByTitle("CPU 看护")).closest(".ant-select-item-option");
    await user.click(cpuOption as Element);

    await waitFor(() => {
      const call = [...mocks.get.mock.calls]
        .reverse()
        .find(([path]) => path === "/api/v7/kpi/metrics");
      expect(call?.[1]).toMatchObject({
        params: { query: { primary_behavior: "cpu_guard" } },
      });
    });

    user = await openSelect("按附加标签筛选");
    const mediaOption = (await screen.findByTitle("媒体")).closest(".ant-select-item-option");
    await user.click(mediaOption as Element);

    await waitFor(() => {
      const call = [...mocks.get.mock.calls]
        .reverse()
        .find(([path]) => path === "/api/v7/kpi/metrics");
      expect(call?.[1]).toMatchObject({
        params: { query: { primary_behavior: "cpu_guard", tag_ids: ["tag-media"] } },
      });
    });
  });

  it("加载失败时展示错误并可重试", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    mocks.get.mockRejectedValueOnce(new Error("network down"));
    installHappyPath();
    renderPage();

    expect(await screen.findByText("指标标签加载失败")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
  });
});
