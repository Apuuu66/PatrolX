import { configure, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import {
  makeMeasurementBindingV7,
  makeMeasurementObjectV7,
  makeMeasurementUnitV7,
  type KpiMeasurementBindingV7,
  type KpiMeasurementObjectV7,
  type KpiMeasurementUnitV7,
} from "../test/kpiV7Fixtures";
import { MeasurementUnitsPage } from "./MeasurementUnitsPage";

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
  metric_binding_count: 4,
  pending_binding_count: 1,
  conflict_binding_count: 0,
  revision: 3,
});

const containerUnit = makeMeasurementUnitV7({
  measurement_unit_id: "container_metric_unit",
  measurement_unit_type: "container_metric_unit",
  name_zh: "Container 指标单元",
  name_en: "Container Metric Unit",
  metric_binding_count: 20,
  pending_binding_count: 0,
  conflict_binding_count: 1,
  revision: 5,
});

const outOfScopeUnit = makeMeasurementUnitV7({
  measurement_unit_id: "node_metric_unit",
  measurement_unit_type: "node_metric_unit" as never,
  name_zh: "Node 指标单元",
  name_en: "Node Metric Unit",
  metric_binding_count: 9,
  pending_binding_count: 0,
  conflict_binding_count: 0,
});

const conflictObject = makeMeasurementObjectV7({
  object_key: "lbc-pod-cspmshu",
  display_name: "负载均衡 Pod",
  binding_count: 3,
  metric_count: 3,
  lifecycle_state: "conflict",
  origin_task_id: "task-1",
  origin_file: "kpi/pod.csv",
});

const confirmedObject = makeMeasurementObjectV7({
  object_key: "cache-pod-cspmshu",
  display_name: "缓存服务 Pod",
  binding_count: 0,
  metric_count: 0,
  lifecycle_state: "confirmed",
  origin_task_id: "task-1",
  origin_file: "kpi/pod.csv",
});

const pendingObject = makeMeasurementObjectV7({
  object_key: "meshu-pod-cspmshu",
  display_name: "网格 Pod",
  binding_count: 2,
  metric_count: 2,
  lifecycle_state: "pending",
});

const containerObject = makeMeasurementObjectV7({
  measurement_unit_id: "container_metric_unit",
  object_key: "umf-container-cspmshu",
  display_name: "缓存服务 Container",
  lifecycle_state: "confirmed",
  origin_file: "kpi/container.csv",
});

const candidateBinding = makeMeasurementBindingV7({
  binding_id: "binding-candidate",
  object_key: "lbc-pod-cspmshu",
  metric_name_zh: "CPU Max Usage(%)",
  source_column: "CPU Max Usage(%)",
  state: "candidate",
  origin_task_id: "task-1",
  origin_file: "kpi/pod.csv",
  diagnostic: "首次发现，待确认",
});

const conflictBinding = makeMeasurementBindingV7({
  binding_id: "binding-conflict",
  object_key: "cache-pod-cspmshu",
  metric_name_zh: "内存使用率(%)",
  source_column: "Memory Usage(%)",
  state: "conflict",
  origin_task_id: "task-1",
  origin_file: "kpi/pod.csv",
  diagnostic: "来源列与已确认绑定冲突",
});

function installHappyPath(options: {
  units?: KpiMeasurementUnitV7[];
  objects?: KpiMeasurementObjectV7[];
  bindings?: KpiMeasurementBindingV7[];
} = {}): void {
  const units = options.units ?? [podUnit, containerUnit];
  mocks.get.mockImplementation(async (path: string, init?: GetInit) => {
    if (path === "/api/v7/kpi/measurement-units") {
      return { data: { items: units, page: 1, page_size: 200, total: units.length }, error: undefined };
    }
    if (path === "/api/v7/kpi/measurement-units/{measurement_unit_id}/objects") {
      const unitId = String(init?.params?.path?.measurement_unit_id);
      const items =
        options.objects ??
        (unitId === "container_metric_unit"
          ? [containerObject]
          : [conflictObject, confirmedObject, pendingObject]);
      return { data: { items, page: 1, page_size: 20, total: items.length }, error: undefined };
    }
    if (path === "/api/v7/kpi/measurement-bindings") {
      const state = init?.params?.query?.state;
      const items = options.bindings ?? (state === "conflict" ? [conflictBinding] : [candidateBinding]);
      return { data: { items, page: 1, page_size: 100, total: items.length }, error: undefined };
    }
    throw new Error(`unexpected request: ${path}`);
  });
}

function renderPage() {
  return render(
    <MemoryRouter>
      <App>
        <MeasurementUnitsPage />
      </App>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  authState.user = null;
  authState.canWrite = false;
  mocks.get.mockReset();
  mocks.patch.mockReset();
});

describe("MeasurementUnitsPage v7 测量单元配置", () => {
  it("只展示固定 Pod/Container 两类测量单元，不提供创建第三类入口", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath({ units: [podUnit, containerUnit, outOfScopeUnit] });
    renderPage();

    expect(await screen.findByRole("heading", { name: "Pod Metric Unit" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Container Metric Unit" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Node Metric Unit" })).toBeNull();
    expect(
      screen.getByText(/范围固定：只启用 Pod Metric Unit 和 Container Metric Unit/),
    ).toBeTruthy();
    expect(screen.getByText(/已排除范围外测量单元/)).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /新增测量单元|创建测量单元|添加测量单元/ }),
    ).toBeNull();
  });

  it("按选中测量单元读取对象列表，并展示来源任务与文件", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("缓存服务 Pod")).toBeTruthy();
    const objectCall = mocks.get.mock.calls.find(
      ([path]) => path === "/api/v7/kpi/measurement-units/{measurement_unit_id}/objects",
    );
    expect(objectCall?.[1]).toMatchObject({
      params: {
        path: { measurement_unit_id: "pod_metric_unit" },
        query: { page: 1, page_size: 20 },
      },
    });
    expect(screen.getAllByText("task-1").length).toBeGreaterThan(0);
    expect(screen.getAllByText("kpi/pod.csv").length).toBeGreaterThan(0);
  });

  it("对象状态直接使用 lifecycle_state，不从绑定数量派生", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    const objectPanel = await screen.findByRole("region", { name: "对象范围" });
    const conflictRow = (await within(objectPanel).findByText("负载均衡 Pod")).closest("tr");
    expect(within(conflictRow as HTMLElement).getByText("冲突")).toBeTruthy();
    expect(within(conflictRow as HTMLElement).queryByText("正常")).toBeNull();

    const confirmedRow = within(objectPanel).getByText("缓存服务 Pod").closest("tr");
    expect(within(confirmedRow as HTMLElement).getByText("正常")).toBeTruthy();

    const pendingRow = within(objectPanel).getByText("网格 Pod").closest("tr");
    expect(within(pendingRow as HTMLElement).getByText("待补充")).toBeTruthy();
  });

  it("切换测量单元后清空旧对象，并按新单元重新读取", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("缓存服务 Pod")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "选择 Container Metric Unit" }));

    await waitFor(() => expect(screen.queryByText("缓存服务 Pod")).toBeNull());
    expect(await screen.findByText("缓存服务 Container")).toBeTruthy();
    const objectCalls = mocks.get.mock.calls.filter(
      ([path]) => path === "/api/v7/kpi/measurement-units/{measurement_unit_id}/objects",
    );
    expect(
      objectCalls.some(
        ([, init]) =>
          (init as GetInit | undefined)?.params?.path?.measurement_unit_id === "container_metric_unit",
      ),
    ).toBe(true);
  });

  it("管理员停用测量单元时携带当前 revision，且保留配置", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.patch.mockResolvedValue({
      data: { ...podUnit, inspection_enabled: false, revision: 4 },
      error: undefined,
    });
    renderPage();

    await screen.findByRole("heading", { name: "Pod Metric Unit" });
    await userEvent.click(screen.getByRole("switch", { name: "停用 Pod Metric Unit" }));

    await waitFor(() => expect(mocks.patch).toHaveBeenCalledTimes(1));
    expect(mocks.patch).toHaveBeenCalledWith(
      "/api/v7/kpi/measurement-units/{measurement_unit_id}",
      expect.objectContaining({
        params: { path: { measurement_unit_id: "pod_metric_unit" } },
        body: {
          expected_revision: 3,
          name_zh: null,
          name_en: null,
          inspection_enabled: false,
          change_reason: null,
        },
      }),
    );
    expect(await screen.findByText("已停用 · 配置保留")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Pod Metric Unit" })).toBeTruthy();
    expect(screen.getByText(/只影响后续巡检/)).toBeTruthy();
  });

  it("viewer 只读，不展示测量单元启停开关", async () => {
    authState.user = { username: "viewer", role: "viewer" };
    authState.canWrite = false;
    installHappyPath();
    renderPage();

    await screen.findByRole("heading", { name: "Pod Metric Unit" });
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.getAllByText("只读").length).toBeGreaterThan(0);
  });

  it("discovery 视图按候选/冲突状态读取绑定，并保留来源证据", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    await screen.findByText("缓存服务 Pod");
    expect((await screen.findAllByText("CPU Max Usage(%)")).length).toBeGreaterThan(0);
    expect(screen.getByText("首次发现，待确认")).toBeTruthy();
    const candidateCall = mocks.get.mock.calls.find(
      ([path, init]) =>
        path === "/api/v7/kpi/measurement-bindings" &&
        (init as GetInit | undefined)?.params?.query?.state === "candidate",
    );
    expect(candidateCall).toBeDefined();

    const discovery = screen.getByRole("region", { name: "识别候选与冲突" });
    await userEvent.click(within(discovery).getByRole("radio", { name: /冲突/ }), { pointerEventsCheck: 0 });

    await waitFor(() => {
      expect(
        mocks.get.mock.calls.some(
          ([path, init]) =>
            path === "/api/v7/kpi/measurement-bindings" &&
            (init as GetInit | undefined)?.params?.query?.state === "conflict",
        ),
      ).toBe(true);
    });
    expect(await within(discovery).findByText("内存使用率(%)")).toBeTruthy();
    expect(within(discovery).getByText("来源列与已确认绑定冲突")).toBeTruthy();
  });

  it("对象加载失败时展示错误并可重试", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    let objectAttempts = 0;
    mocks.get.mockImplementation(async (path: string, init?: GetInit) => {
      if (path === "/api/v7/kpi/measurement-units") {
        return { data: { items: [podUnit, containerUnit], page: 1, page_size: 200, total: 2 }, error: undefined };
      }
      if (path === "/api/v7/kpi/measurement-units/{measurement_unit_id}/objects") {
        objectAttempts += 1;
        if (objectAttempts === 1) {
          return { data: undefined, error: { code: "object_load_failed", message: "对象读取失败" } };
        }
        return { data: { items: [confirmedObject], page: 1, page_size: 20, total: 1 }, error: undefined };
      }
      if (path === "/api/v7/kpi/measurement-bindings") {
        return { data: { items: [], page: 1, page_size: 100, total: 0 }, error: undefined };
      }
      throw new Error(`unexpected request: ${path}`);
    });
    renderPage();

    expect(await screen.findByText("对象加载失败")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByText("缓存服务 Pod")).toBeTruthy();
  });
});
