import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import type { KpiCandidate, KpiMetric, KpiTag, KpiUnit } from "../api/kpi046";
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
  listCandidates: vi.fn(),
  listUnits: vi.fn(),
  suggestUnitCode: vi.fn(),
  confirmCandidate: vi.fn(),
  ignoreCandidate: vi.fn(),
  restoreCandidate: vi.fn(),
  patchUnit: vi.fn(),
  disableUnit: vi.fn(),
  listUnitMetrics: vi.fn(),
  putThreshold: vi.fn(),
  patchMetric: vi.fn(),
  listTagOptions: vi.fn(),
  setMetricTags: vi.fn(),
}));

vi.mock("../api/kpi046", () => ({
  listKpiCandidates: mocks.listCandidates,
  listKpiUnits: mocks.listUnits,
  suggestKpiCandidateUnitCode: mocks.suggestUnitCode,
  confirmKpiCandidate: mocks.confirmCandidate,
  ignoreKpiCandidate: mocks.ignoreCandidate,
  restoreKpiCandidate: mocks.restoreCandidate,
  patchKpiUnit: mocks.patchUnit,
  disableKpiUnit: mocks.disableUnit,
  listKpiUnitMetrics: mocks.listUnitMetrics,
  putKpiThreshold: mocks.putThreshold,
  patchKpiMetric: mocks.patchMetric,
  enableKpiUnit: mocks.enableUnit,
  listKpiTagOptions: mocks.listTagOptions,
  setKpiMetricTags: mocks.setMetricTags,
}));

function page<T>(items: T[], total = items.length) {
  return { items, total, page: 1, page_size: 10 };
}

function makeCandidate(values: Partial<KpiCandidate> = {}): KpiCandidate {
  return {
    name_norm: "container_metric_unit",
    display_name: "Container Metric Unit",
    status: "pending",
    unit_id: null,
    network_element_types: ["UMF"],
    first_seen_at: "2026-12-14T09:32:00Z",
    last_seen_at: "2026-12-14T10:20:00Z",
    occurrence_count: 2,
    example_path: "kpi/ne331_Container_Metric_Unit_5_0_20261214092800.csv",
    last_task_id: "task-1",
    ...values,
  } as unknown as KpiCandidate;
}

function makeUnit(values: Partial<KpiUnit> = {}): KpiUnit {
  return {
    unit_id: "pod_unit",
    unit_code: "pod_metric_unit",
    name_zh: "Pod 指标单元",
    name_en: "Pod Metric Unit",
    network_element_types: ["UMF"],
    enabled: true,
    source: "confirm",
    revision: 3,
    created_by: "admin",
    updated_by: "admin",
    created_at: "2026-12-14T10:00:00Z",
    updated_at: "2026-12-14T10:02:00Z",
    aliases: [
      {
        alias_id: "alias-1",
        unit_id: "pod_unit",
        name_raw: "Pod Unit",
        name_norm: "pod_unit",
        created_at: "2026-12-14T10:00:00Z",
      },
    ],
    metric_count: 2,
    judged_metric_count: 1,
    ...values,
  } as unknown as KpiUnit;
}

function makeTag(values: Partial<KpiTag> = {}): KpiTag {
  return {
    tag_id: "tag-1",
    preset_key: "core_metric",
    name: "核心指标",
    color: "#722ED1",
    sort_order: 30,
    enabled: true,
    created_at: "2026-12-14T10:00:00Z",
    updated_at: "2026-12-14T10:00:00Z",
    ...values,
  } as unknown as KpiTag;
}

function makeMetric(values: Partial<KpiMetric> = {}): KpiMetric {
  return {
    metric_id: "metric-cpu",
    unit_id: "pod_unit",
    column_name: "CPU Usage(%)",
    column_norm: "cpu_usage",
    display_name: "CPU Usage(%)",
    lookup_metric_id: null,
    name_zh: null,
    unit_text: "%",
    ignored: false,
    key: false,
    first_seen_at: "2026-12-14T10:00:00Z",
    last_seen_at: "2026-12-14T10:00:00Z",
    last_task_id: "task-1",
    threshold: { comparison: "above", warn_value: 90, fail_value: 95, revision: 2 },
    tags: [],
    ...values,
  } as unknown as KpiMetric;
}

const podUnit = makeUnit();
const containerUnit = makeUnit({
  unit_id: "container_unit",
  unit_code: "container_metric_unit",
  name_zh: "容器指标单元",
  name_en: "Container Metric Unit",
  revision: 1,
  metric_count: 3,
  judged_metric_count: 0,
});
const pendingCandidate = makeCandidate();

function installHappyPath() {
  mocks.listCandidates.mockResolvedValue(page([pendingCandidate]));
  mocks.listUnits.mockResolvedValue(page([podUnit, containerUnit]));
}

async function chooseSelectOption(label: string, option: string) {
  const user = userEvent.setup();
  const combobox = screen.getByRole("combobox", { name: label });
  const selector = combobox.closest(".ant-select")?.querySelector(".ant-select-selector");
  expect(selector).not.toBeNull();
  fireEvent.mouseDown(selector as Element);
  const optionLabel = await screen.findByTitle(option);
  const optionItem = optionLabel.closest(".ant-select-item-option");
  expect(optionItem).not.toBeNull();
  await user.click(optionItem as Element);
  await waitFor(() => {
    expect(combobox.closest(".ant-select")?.textContent).toContain(option);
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
  installHappyPath();
  mocks.suggestUnitCode.mockResolvedValue("container_metric_unit");
  mocks.confirmCandidate.mockResolvedValue({
    unit: containerUnit,
    candidate: { ...pendingCandidate, status: "confirmed", unit_id: containerUnit.unit_id },
  });
  mocks.listUnitMetrics.mockResolvedValue(
    page([makeMetric(), makeMetric({ metric_id: "metric-mem", column_name: "Memory Usage(%)", threshold: null })]),
  );
  mocks.putThreshold.mockResolvedValue(makeMetric());
  mocks.patchMetric.mockResolvedValue(makeMetric({ key: true }));
  const coreTag: KpiTag = {
    tag_id: "tag-core",
    preset_key: "core_metric",
    name: "核心指标",
    color: "#722ED1",
    sort_order: 30,
    enabled: true,
    created_at: "2026-12-14T00:00:00Z",
    updated_at: "2026-12-14T00:00:00Z",
  };
  mocks.listTagOptions.mockResolvedValue([coreTag]);
  mocks.setMetricTags.mockResolvedValue(makeMetric());
});

describe("MeasurementUnitsPage 046", () => {
  it("展示候选去重结果、全局单元统计与基础信息", async () => {
    renderPage();

    expect(await screen.findByTestId("kpi046-unit-total").then((node) => node.textContent)).toBe("2");
    expect(screen.getByTestId("kpi046-pending-total").textContent).toBe("1");
    expect(screen.getByTestId("kpi046-candidate-row").textContent).toContain("Container Metric Unit");
    expect(screen.getByTestId("kpi046-candidate-row").textContent).toContain("2 次");
    expect(screen.getByTestId("kpi046-unit-row-pod_unit").textContent).toContain("pod_metric_unit");
    expect(screen.getByTestId("kpi046-unit-row-pod_unit").textContent).toContain("UMF");
    expect(screen.getByTestId("kpi046-unit-row-pod_unit").textContent).toContain("判定 1");
  });

  it("确认候选为新建测量单元时使用建议编码并选择归属网元类型", { timeout: 30000 }, async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("kpi046-candidate-row");
    await user.click(within(screen.getByTestId("kpi046-candidate-row")).getByRole("button", { name: "确认为新单元" }));
    expect(await screen.findByText("确认测量单元")).toBeTruthy();
    expect((await screen.findByTestId("kpi046-suggested-code")).textContent).toContain("container_metric_unit");
    await chooseSelectOption("归属网元类型", "UMF");
    await user.click(screen.getByRole("button", { name: "确认并启用" }));

    await waitFor(() =>
      expect(mocks.confirmCandidate).toHaveBeenCalledWith("container_metric_unit", {
        mode: "create",
        unit_code: "container_metric_unit",
        name_zh: null,
        name_en: "Container Metric Unit",
        network_element_types: ["UMF"],
        actor: "admin",
      }),
    );
    await waitFor(() => expect(mocks.listCandidates).toHaveBeenCalledTimes(2));
  });

  it("在单元详情中查看指标并设置直接阈值", { timeout: 30000 }, async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("kpi046-unit-row-pod_unit");
    fireEvent.click(within(screen.getByTestId("kpi046-unit-row-pod_unit")).getByRole("button", { name: /^指\s*标$/ }));

    expect((await screen.findByTestId("kpi046-metric-row-metric-cpu")).textContent).toContain("CPU Usage(%)");
    expect(screen.getByTestId("kpi046-metric-row-metric-cpu").textContent).toContain("warn>=90 fail>=95");
    expect(screen.getByTestId("kpi046-metric-row-metric-mem").textContent).toContain("未判定");

    fireEvent.click(within(screen.getByTestId("kpi046-metric-row-metric-cpu")).getByRole("button", { name: /^阈\s*值$/ }));
    fireEvent.change(screen.getByLabelText("告警值"), { target: { value: "88" } });
    fireEvent.click(screen.getByRole("button", { name: /^保\s*存\s*阈\s*值$/ }));

    await waitFor(() =>
      expect(mocks.putThreshold).toHaveBeenCalledWith("metric-cpu", {
        comparison: "above",
        warn_value: 88,
        fail_value: 95,
        actor: "admin",
      }),
    );
  });

  it("维护指标的标签字典", { timeout: 30000 }, async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("kpi046-unit-row-pod_unit");
    fireEvent.click(within(screen.getByTestId("kpi046-unit-row-pod_unit")).getByRole("button", { name: /^指\s*标$/ }));
    await screen.findByTestId("kpi046-metric-row-metric-cpu");

    fireEvent.click(within(screen.getByTestId("kpi046-metric-row-metric-cpu")).getByRole("button", { name: /^标\s*签$/ }));
    const combobox = await screen.findByRole("combobox", { name: "指标标签" });
    const selector = combobox.closest(".ant-select")?.querySelector(".ant-select-selector");
    expect(selector).not.toBeNull();
    fireEvent.mouseDown(selector as Element);
    const optionLabels = await screen.findAllByTitle("核心指标");
    const optionItem = optionLabels
      .map((label) => label.closest(".ant-select-item-option"))
      .find(Boolean);
    expect(optionItem).not.toBeNull();
    fireEvent.click(optionItem as Element);
    fireEvent.click(screen.getByRole("button", { name: /^保\s*存\s*标\s*签$/ }));

    await expect(mocks.setMetricTags).toHaveBeenCalledWith("metric-cpu", { tag_ids: ["tag-core"], actor: "admin" });
    await waitFor(() => expect(mocks.listUnitMetrics).toHaveBeenCalledTimes(2));
  });

  it("标记和取消业务关键指标", { timeout: 30000 }, async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("kpi046-unit-row-pod_unit");
    fireEvent.click(within(screen.getByTestId("kpi046-unit-row-pod_unit")).getByRole("button", { name: /^指\s*标$/ }));
    const metricRow = await screen.findByTestId("kpi046-metric-row-metric-cpu");
    expect(metricRow.textContent).toContain("普通");

    mocks.listUnitMetrics.mockResolvedValueOnce(
      page([makeMetric({ key: true }), makeMetric({ metric_id: "metric-mem", column_name: "Memory Usage(%)", threshold: null })]),
    );
    await user.click(within(metricRow).getByRole("button", { name: "标记关键" }));
    await waitFor(() =>
      expect(mocks.patchMetric).toHaveBeenCalledWith("metric-cpu", {
        key: true,
        display_name: "CPU Usage(%)",
        actor: "admin",
      }),
    );
    await waitFor(() => expect(screen.getByTestId("kpi046-metric-row-metric-cpu").textContent).toContain("关键"));

    mocks.patchMetric.mockResolvedValue(makeMetric({ key: false }));
    mocks.listUnitMetrics.mockResolvedValueOnce(
      page([makeMetric({ key: false }), makeMetric({ metric_id: "metric-mem", column_name: "Memory Usage(%)", threshold: null })]),
    );
    await user.click(within(screen.getByTestId("kpi046-metric-row-metric-cpu")).getByRole("button", { name: "取消关键" }));
    await waitFor(() => expect(screen.getByTestId("kpi046-metric-row-metric-cpu").textContent).toContain("标记关键"));
    await waitFor(() =>
      expect(mocks.patchMetric).toHaveBeenCalledWith("metric-cpu", {
        key: false,
        display_name: "CPU Usage(%)",
        actor: "admin",
      }),
    );
  });

  it("维护单元归属网元类型、别名并停用单元", { timeout: 30000 }, async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("kpi046-unit-row-pod_unit");
    await user.click(within(screen.getByTestId("kpi046-unit-row-pod_unit")).getByRole("button", { name: /^编\s*辑$/ }));
    await user.clear(screen.getByLabelText("别名"));
    await user.type(screen.getByLabelText("别名"), "Pod Unit, POD");
    await user.click(screen.getByRole("button", { name: "保存单元" }));

    await waitFor(() =>
      expect(mocks.patchUnit).toHaveBeenCalledWith("pod_unit", {
        name_zh: "Pod 指标单元",
        name_en: "Pod Metric Unit",
        aliases: ["Pod Unit", "POD"],
        network_element_types: ["UMF"],
        actor: "admin",
      }),
    );

    const containerRow = screen.getByTestId("kpi046-unit-row-container_unit");
    await waitFor(() => {
      const button = within(containerRow).getByRole("button", { name: /^停\s*用$/ });
      expect(button.hasAttribute("disabled")).toBe(false);
    });
    await user.click(within(containerRow).getByRole("button", { name: /^停\s*用$/ }));
    await waitFor(() => expect(mocks.disableUnit).toHaveBeenCalledWith("container_unit", "admin"));
  });

  it("只读用户不显示候选确认、单元维护和阈值操作", { timeout: 30000 }, async () => {
    authState.canWrite = false;
    renderPage();

    await screen.findByTestId("kpi046-candidate-row");
    expect(screen.queryByRole("button", { name: "确认为新单元" })).toBeNull();
    expect(within(screen.getByTestId("kpi046-unit-row-pod_unit")).queryByRole("button", { name: /^编\s*辑$/ })).toBeNull();
    expect(within(screen.getByTestId("kpi046-unit-row-pod_unit")).queryByRole("button", { name: /^阈\s*值$/ })).toBeNull();
  });
});
