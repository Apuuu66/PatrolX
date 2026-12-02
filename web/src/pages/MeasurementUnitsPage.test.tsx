import { configure, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import type {
  KpiMeasurementUnitV8,
  KpiObservedColumnV8,
  KpiPendingItemV8,
} from "../api/kpiV8";
import { MeasurementUnitsPage } from "./MeasurementUnitsPage";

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

const mocks = vi.hoisted(() => ({
  create: vi.fn(),
  ignore: vi.fn(),
  listPending: vi.fn(),
  listUnits: vi.fn(),
  resolve: vi.fn(),
  restore: vi.fn(),
  update: vi.fn(),
}));

vi.mock("../api/kpiV8", async () => {
  const actual = await vi.importActual<typeof import("../api/kpiV8")>("../api/kpiV8");
  return {
    ...actual,
    createKpiMeasurementUnitV8: mocks.create,
    ignoreKpiUnitColumnV8: mocks.ignore,
    listKpiMeasurementUnitsV8: mocks.listUnits,
    listKpiPendingItemsV8: mocks.listPending,
    resolveKpiPendingItemV8: mocks.resolve,
    restoreKpiUnitColumnV8: mocks.restore,
    updateKpiMeasurementUnitV8: mocks.update,
  };
});

function makeColumn(values: Partial<KpiObservedColumnV8> = {}): KpiObservedColumnV8 {
  return {
    source_column_key: "cpu_util",
    raw_header: "CPU_UTIL",
    semantic_key: "cpu_util",
    display_unit: "%",
    matched_metric_resource_id: "ME_211",
    match_state: "matched",
    ignored: false,
    source_files: ["kpi/pod_metric_unit_15m_0.csv"],
    data_status: "with_data",
    ...values,
  };
}

function makeUnit(values: Partial<KpiMeasurementUnitV8> = {}): KpiMeasurementUnitV8 {
  return {
    unit_id: "MU_POD_METRIC_UNIT",
    code: "MU_POD_METRIC_UNIT",
    name_zh: "Pod 指标单元",
    name_en: "Pod Metric Unit",
    fragment: "pod_metric_unit",
    fragment_override: false,
    enabled: true,
    observed_columns: [makeColumn()],
    last_matched_file_count: 4,
    created_at: "2026-12-03T00:00:00Z",
    updated_at: "2026-12-03T00:00:00Z",
    ...values,
  };
}

function makePending(values: Partial<KpiPendingItemV8> = {}): KpiPendingItemV8 {
  return {
    item_id: "pending-1",
    kind: "metric_conflict",
    task_id: "task-1",
    title: "CPU_UTIL 存在多个资源命中",
    detail: "请确认资源后再参与后续判定",
    payload: { unit_id: "MU_POD_METRIC_UNIT" },
    status: "open",
    created_at: "2026-12-03T00:00:00Z",
    ...values,
  };
}

const podUnit = makeUnit({
  observed_columns: [
    makeColumn(),
    makeColumn({
      source_column_key: "NEW_COLUMN",
      raw_header: "NEW_COLUMN",
      semantic_key: "new_column",
      matched_metric_resource_id: null,
      match_state: "discovered",
      display_unit: null,
      ignored: false,
    }),
    makeColumn({
      source_column_key: "NOISY",
      raw_header: "NOISY",
      semantic_key: "noisy",
      matched_metric_resource_id: null,
      match_state: "conflict",
      display_unit: null,
      ignored: false,
    }),
    makeColumn({
      source_column_key: "DISABLED",
      raw_header: "DISABLED",
      semantic_key: "disabled",
      matched_metric_resource_id: "ME_212",
      match_state: "ignored",
      ignored: true,
    }),
  ],
});
const containerUnit = makeUnit({
  unit_id: "MU_CONTAINER_METRIC_UNIT",
  code: "MU_CONTAINER_METRIC_UNIT",
  name_zh: "Container 指标单元",
  name_en: "Container Metric Unit",
  fragment: "container_metric_unit",
  enabled: false,
  last_matched_file_count: 0,
  observed_columns: [makeColumn({ source_column_key: "MEM", raw_header: "MEM_UTIL" })],
});

const pendingItem = makePending();

function installHappyPath(options: {
  units?: KpiMeasurementUnitV8[];
  pending?: KpiPendingItemV8[];
} = {}) {
  const units = options.units ?? [podUnit, containerUnit];
  const pending = options.pending ?? [pendingItem];
  mocks.listUnits.mockResolvedValue({
    items: units,
    page: 1,
    page_size: 200,
    total: units.length,
  });
  mocks.listPending.mockResolvedValue({
    items: pending,
    page: 1,
    page_size: 200,
    total: pending.length,
  });
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/measurement-units"]}>
      <MeasurementUnitsPage />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset());
  authState.user = { username: "admin", role: "admin" };
  authState.canWrite = true;
});

describe("MeasurementUnitsPage v8", () => {
  it("展示动态测量单元、观测指标列和待处理总览", async () => {
    installHappyPath();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Pod 指标单元" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Container 指标单元" })).toBeTruthy();
    expect(screen.getByTestId("kpi-v8-unit-total").textContent).toBe("2");
    expect(screen.getByTestId("kpi-v8-unit-enabled").textContent).toBe("1");
    expect(screen.getByTestId("kpi-v8-pending-total").textContent).toBe("1");
    expect(screen.getByText("CPU_UTIL")).toBeTruthy();
    expect(screen.getByText("NEW_COLUMN")).toBeTruthy();
    expect(screen.getByText("4 个最近匹配文件")).toBeTruthy();
    expect(screen.getAllByText(/资源目录只描述资源本身，不建立单元与指标关系/).length).toBeGreaterThan(0);
    expect(mocks.listUnits).toHaveBeenCalledWith({ page: 1, page_size: 200 });
    expect(mocks.listPending).toHaveBeenCalledWith({ page: 1, page_size: 200, status: "open" });
  });

  it("管理员可修改文件识别片段并提示影响范围", async () => {
    installHappyPath();
    const updated = { ...podUnit, fragment: "pod_prod", fragment_override: true };
    mocks.update.mockResolvedValue(updated);
    renderPage();

    const card = (await screen.findByRole("region", { name: /Pod 指标单元/ })).closest(
      "[data-testid='kpi-v8-unit-card']",
    ) as HTMLElement;
    await userEvent.click(within(card).getByRole("button", { name: "编辑片段" }));
    const input = within(card).getByLabelText("文件识别片段");
    await userEvent.clear(input);
    await userEvent.type(input, "pod_prod");
    await userEvent.click(within(card).getByRole("button", { name: "保存片段" }));

    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith("MU_POD_METRIC_UNIT", {
        fragment: "pod_prod",
        fragment_override: true,
      }),
    );
    expect(await within(card).findByText("pod_prod")).toBeTruthy();
    expect(within(card).getByText(/影响后续任务文件匹配/)).toBeTruthy();
  });

  it("管理员可忽略冲突列并恢复已忽略列", async () => {
    installHappyPath();
    const updated = {
      ...podUnit,
      observed_columns: podUnit.observed_columns.map((column) =>
        column.source_column_key === "NOISY" ? { ...column, ignored: true } : column,
      ),
    };
    mocks.ignore.mockResolvedValue(updated);
    mocks.restore.mockResolvedValue(podUnit);
    renderPage();

    const card = (await screen.findByRole("region", { name: /Pod 指标单元/ })).closest(
      "[data-testid='kpi-v8-unit-card']",
    ) as HTMLElement;
    await userEvent.click(within(card).getByRole("button", { name: "忽略 NOISY" }));
    await waitFor(() => expect(mocks.ignore).toHaveBeenCalledWith("MU_POD_METRIC_UNIT", "NOISY"));
    expect(await within(card).findByText("已忽略")).toBeTruthy();

    await userEvent.click(within(card).getByRole("button", { name: "恢复 NOISY" }));
    await waitFor(() => expect(mocks.restore).toHaveBeenCalledWith("MU_POD_METRIC_UNIT", "NOISY"));
    expect(await within(card).findByText("冲突")).toBeTruthy();
  });

  it("可忽略待处理项并刷新总览", async () => {
    installHappyPath();
    mocks.resolve.mockResolvedValue({ ...pendingItem, status: "ignored" });
    renderPage();

    await screen.findByTestId("kpi-v8-pending-list");
    await userEvent.click(screen.getByRole("button", { name: "忽略 CPU_UTIL 存在多个资源命中" }));

    await waitFor(() =>
      expect(mocks.resolve).toHaveBeenCalledWith("pending-1", {
        action: "ignore",
        note: "由测量单元页标记忽略",
      }),
    );
    await waitFor(() => expect(mocks.listUnits).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(mocks.listPending).toHaveBeenCalledTimes(2));
  });

  it("viewer 只读，不展示治理操作", async () => {
    authState.user = { username: "viewer", role: "viewer" };
    authState.canWrite = false;
    installHappyPath();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Pod 指标单元" })).toBeTruthy();
    expect(screen.queryAllByRole("switch")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "编辑片段" })).toBeNull();
    expect(screen.queryByRole("button", { name: /忽略 NOISY/ })).toBeNull();
    expect(screen.getAllByText("只读").length).toBeGreaterThan(0);
  });
});
