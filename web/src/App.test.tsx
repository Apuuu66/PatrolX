import { configure, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiMe, setSession } from "./api/auth";
import App from "./App";

// 全量套件下 worker 争用 CPU，lazy 路由首屏解析可能超过 RTL 默认 1 秒。
configure({ asyncUtilTimeout: 5000 });

vi.mock("./api/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/auth")>();
  return { ...actual, apiMe: vi.fn() };
});

vi.mock("./pages/TaskListPage", () => ({ TaskListPage: () => "任务列表页" }));
vi.mock("./pages/TaskDetailPage", () => ({ TaskDetailPage: () => "任务详情页" }));
vi.mock("./pages/TaskKpiResultPage", () => ({ TaskKpiResultPage: () => "KPI 结果工作台页" }));
vi.mock("./pages/RuleDetailPage", () => ({ RuleDetailPage: () => "规则详情页" }));
vi.mock("./pages/ReportPage", () => ({ ReportPage: () => "巡检报告页" }));
vi.mock("./pages/LogsPage", () => ({ LogsPage: () => "执行日志页" }));
vi.mock("./pages/InspectorsPage", () => ({ InspectorsPage: () => "规则管理页" }));
vi.mock("./pages/DictsPage", () => ({ DictsPage: () => "数据字典页" }));
vi.mock("./pages/MeasurementUnitsPage", () => ({ MeasurementUnitsPage: () => "测量单元页" }));
vi.mock("./pages/MetricsLabelsPage", () => ({ MetricsLabelsPage: () => "指标与标签页" }));
vi.mock("./pages/BaselineManagementPage", () => ({ BaselineManagementPage: () => "基线管理页" }));
vi.mock("./pages/TagDictionaryPage", () => ({ TagDictionaryPage: () => "标签字典页" }));
vi.mock("./pages/UsersPage", () => ({ UsersPage: () => "用户管理页" }));
vi.mock("./pages/InventoryPage", () => ({ InventoryPage: () => "设备台账页" }));
vi.mock("./pages/InventoryDevicePage", () => ({ InventoryDevicePage: () => "设备详情页" }));

describe("App 路由接线", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(apiMe).mockResolvedValue({ username: "admin", role: "admin" });
    setSession("app-route-token", { username: "admin", role: "admin" });
    window.history.replaceState({}, "", "/metrics-labels");
  });

  it("基础指标四个配置路由可达，数据字典与标签字典互不混淆", async () => {
    render(<App />);

    expect(await screen.findByText("指标与标签页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("指标与标签");

    const user = userEvent.setup();
    await user.click(screen.getByRole("link", { name: "测量单元" }));
    expect(await screen.findByText("测量单元页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("基础指标");

    await user.click(screen.getByRole("link", { name: "基线管理" }));
    expect(await screen.findByText("基线管理页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("基线管理");

    await user.click(screen.getByRole("link", { name: "标签字典" }));
    expect(await screen.findByText("标签字典页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("标签字典");

    await user.click(screen.getByRole("link", { name: "数据字典" }));
    expect(await screen.findByText("数据字典页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("数据字典");

    const nav = screen.getByRole("navigation", { name: "主导航" });
    expect(within(nav).queryByRole("link", { name: /KPI/ })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "基础指标" })).toBeNull();
  });

  it("任务 KPI 路由指向 v7 结果工作台，任务详情入口保持唯一", async () => {
    window.history.replaceState({}, "", "/dicts");
    render(<App />);
    expect(await screen.findByText("数据字典页")).toBeTruthy();

    window.history.pushState({}, "", "/tasks/task-1/kpi");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByText("KPI 结果工作台页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("KPI 结果工作台");

    window.history.pushState({}, "", "/tasks/task-1");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByText("任务详情页")).toBeTruthy();

    const nav = screen.getByRole("navigation", { name: "主导航" });
    expect(within(nav).queryByRole("link", { name: /KPI/ })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "基础指标" })).toBeNull();
  });
});
