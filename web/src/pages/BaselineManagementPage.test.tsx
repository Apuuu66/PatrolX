import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import {
  makeBaselineV7,
  makeBaselineVersionV7,
  makeMeasurementUnitV7,
  type KpiBaselineV7,
} from "../test/kpiV7Fixtures";
import { BaselineManagementPage } from "./BaselineManagementPage";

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

const cpuBaseline = makeBaselineV7();

const noBaseline = makeBaselineV7({
  baseline_id: "baseline-2",
  version: "v2026.10",
  object_key: "gateway-pod-cspmshu",
  metric_definition_id: "md-cpu-2",
  metric_id: "cpu_avg_usage",
  metric_name_zh: "CPU Avg Usage(%)",
  baseline_value: null,
  state: "no_baseline",
  last_edited_by: null,
  last_edited_at: null,
  revision: 1,
});

function installHappyPath(options: { baselines?: KpiBaselineV7[] } = {}) {
  const baselines = options.baselines ?? [cpuBaseline, noBaseline];
  mocks.get.mockImplementation(async (path: string, _init?: GetInit) => {
    if (path === "/api/v7/kpi/baselines") {
      return { data: { items: baselines, page: 1, page_size: 20, total: baselines.length } };
    }
    if (path === "/api/v7/kpi/baselines/versions") {
      return {
        data: {
          items: [
            makeBaselineVersionV7(),
            makeBaselineVersionV7({
              version: "v2026.10",
              baseline_count: 0,
              no_baseline_count: 1,
              latest_updated_at: "2026-10-28T10:00:00.000Z",
            }),
          ],
          page: 1,
          page_size: 200,
          total: 2,
        },
      };
    }
    if (path === "/api/v7/kpi/measurement-units") {
      return { data: { items: [podUnit, containerUnit], page: 1, page_size: 200, total: 2 } };
    }
    throw new Error(`unexpected GET ${path}`);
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

describe("BaselineManagementPage v7 基线管理", () => {
  it("按版本、测量单元、对象和指标展示基线，不提供新增身份入口", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
    expect(screen.getByText("cacheservice-pod-cspmshu")).toBeTruthy();
    expect(screen.getAllByText("Pod 指标单元").length).toBeGreaterThan(0);
    expect(screen.getByText("v2026.11")).toBeTruthy();
    expect(screen.getByText("80%")).toBeTruthy();
    expect(screen.getAllByText("无基线").length).toBeGreaterThan(0);
    expect(
      screen.queryByRole("button", { name: /新增基线|创建基线|添加基线|删除基线/ }),
    ).toBeNull();
  });

  it("筛选条件按版本、测量单元和状态传递", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();

    let user = await openSelect("按版本筛选");
    const versionOption = (await screen.findByTitle("v2026.11")).closest(".ant-select-item-option");
    await user.click(versionOption as Element);

    await waitFor(() => {
      const call = [...mocks.get.mock.calls]
        .reverse()
        .find(([path]) => path === "/api/v7/kpi/baselines");
      expect(call?.[1]).toMatchObject({ params: { query: { version: "v2026.11" } } });
    });

    user = await openSelect("按测量单元筛选");
    const unitOption = (await screen.findByTitle("Container 指标单元")).closest(
      ".ant-select-item-option",
    );
    await user.click(unitOption as Element);

    await waitFor(() => {
      const call = [...mocks.get.mock.calls]
        .reverse()
        .find(([path]) => path === "/api/v7/kpi/baselines");
      expect(call?.[1]).toMatchObject({
        params: { query: { version: "v2026.11", measurement_unit_id: "container_metric_unit" } },
      });
    });
  });

  it("编辑基线值时身份字段只读，提交 revision 和变更原因", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.patch.mockResolvedValue({
      data: makeBaselineV7({ baseline_value: 85, revision: 3 }),
    });
    renderPage();

    const row = (await screen.findByText("CPU Max Usage(%)")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "编辑基线值" }));

    const title = await screen.findByText("编辑基线：CPU Max Usage(%)");
    const dialog = title.closest('[role="dialog"]') as HTMLElement;
    expect(dialog).toBeTruthy();

    expect(within(dialog).queryByRole("textbox", { name: "版本" })).toBeNull();
    expect(within(dialog).queryByRole("textbox", { name: "测量单元" })).toBeNull();
    expect(within(dialog).queryByRole("textbox", { name: "对象" })).toBeNull();
    expect(within(dialog).queryByRole("textbox", { name: "指标" })).toBeNull();
    expect(within(dialog).getByText("基线身份（只读）")).toBeTruthy();

    const valueInput = within(dialog).getByRole("spinbutton", { name: "基线值" });
    await userEvent.clear(valueInput);
    await userEvent.type(valueInput, "85");
    await userEvent.type(
      within(dialog).getByRole("textbox", { name: "变更原因" }),
      "调整 CPU 告警基线",
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "保存基线值" }));

    await waitFor(() => expect(mocks.patch).toHaveBeenCalledTimes(1));
    const [path, init] = mocks.patch.mock.calls[0] as [string, GetInit & { body?: unknown }];
    expect(path).toBe("/api/v7/kpi/baselines/{baseline_id}");
    expect(init.params?.path).toEqual({ baseline_id: "baseline-1" });
    expect(init.body).toEqual({
      expected_revision: 2,
      baseline_value: 85,
      change_reason: "调整 CPU 告警基线",
    });
  });

  it("清空基线值时提交 null 并原子进入 no_baseline", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.patch.mockResolvedValue({
      data: makeBaselineV7({ baseline_value: null, state: "no_baseline", revision: 3 }),
    });
    renderPage();

    const row = (await screen.findByText("CPU Max Usage(%)")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "编辑基线值" }));

    const title = await screen.findByText("编辑基线：CPU Max Usage(%)");
    const dialog = title.closest('[role="dialog"]') as HTMLElement;
    await userEvent.click(
      within(dialog).getByRole("checkbox", { name: /清空基线值/ }),
    );
    await userEvent.type(
      within(dialog).getByRole("textbox", { name: "变更原因" }),
      "暂不设置基线",
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "保存基线值" }));

    await waitFor(() => expect(mocks.patch).toHaveBeenCalledTimes(1));
    const [, init] = mocks.patch.mock.calls[0] as [string, GetInit & { body?: unknown }];
    expect(init.body).toEqual({
      expected_revision: 2,
      baseline_value: null,
      change_reason: "暂不设置基线",
    });
  });

  it("未填写变更原因时不允许保存", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    const row = (await screen.findByText("CPU Max Usage(%)")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "编辑基线值" }));

    const title = await screen.findByText("编辑基线：CPU Max Usage(%)");
    const dialog = title.closest('[role="dialog"]') as HTMLElement;
    await userEvent.click(within(dialog).getByRole("button", { name: "保存基线值" }));

    expect(await within(dialog).findByText("请填写变更原因")).toBeTruthy();
    expect(mocks.patch).not.toHaveBeenCalled();
  });

  it("内存看护指标不提供基线编辑入口", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath({
      baselines: [
        makeBaselineV7({
          baseline_id: "baseline-memory",
          metric_id: "memory_max_usage",
          metric_name_zh: "Memory Max Usage(%)",
          primary_behavior: "memory_guard" as never,
        }),
      ],
    });
    renderPage();

    const row = (await screen.findByText("Memory Max Usage(%)")).closest("tr") as HTMLElement;
    expect(within(row).getByText("内存看护不设基线")).toBeTruthy();
    expect(within(row).queryByRole("button", { name: "编辑基线值" })).toBeNull();
    expect(screen.queryByRole("button", { name: /新增基线|创建基线/ })).toBeNull();
  });

  it("viewer 只读，不展示编辑入口", async () => {
    authState.user = { username: "viewer", role: "viewer" };
    authState.canWrite = false;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "编辑基线值" })).toBeNull();
    expect(screen.getAllByText("只读").length).toBeGreaterThan(0);
  });

  it("加载失败时展示错误并可重试", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    mocks.get.mockRejectedValueOnce(new Error("network down"));
    installHappyPath();
    renderPage();

    expect(await screen.findByText("基线加载失败")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByText("CPU Max Usage(%)")).toBeTruthy();
  });
});
