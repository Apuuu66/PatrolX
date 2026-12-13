import { configure, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiMe, setSession } from "./api/auth";
import App from "./App";

configure({ asyncUtilTimeout: 5000 });

vi.mock("./api/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/auth")>();
  return { ...actual, apiMe: vi.fn() };
});

vi.mock("./pages/TaskListPage", () => ({ TaskListPage: () => "任务列表页" }));
vi.mock("./pages/TaskDetailPage", () => ({ TaskDetailPage: () => "任务详情页" }));
vi.mock("./pages/TaskKpiResultPage", () => ({ TaskKpiResultPage: () => "KPI 结果页" }));
vi.mock("./pages/RuleDetailPage", () => ({ RuleDetailPage: () => "规则详情页" }));
vi.mock("./pages/ReportPage", () => ({ ReportPage: () => "巡检报告页" }));
vi.mock("./pages/LogsPage", () => ({ LogsPage: () => "执行日志页" }));
vi.mock("./pages/InspectorsPage", () => ({ InspectorsPage: () => "规则管理页" }));
vi.mock("./pages/DictsPage", () => ({ DictsPage: () => "数据字典页" }));
vi.mock("./pages/MeasurementUnitsPage", () => ({ MeasurementUnitsPage: () => "测量单元页" }));
vi.mock("./pages/UsersPage", () => ({ UsersPage: () => "用户管理页" }));
vi.mock("./pages/TagDictionaryPage", () => ({ TagDictionaryPage: () => "标签字典页" }));
vi.mock("./pages/InventoryPage", () => ({ InventoryPage: () => "设备台账页" }));
vi.mock("./pages/InventoryDevicePage", () => ({ InventoryDevicePage: () => "设备详情页" }));

describe("App 路由接线", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(apiMe).mockResolvedValue({ username: "admin", role: "admin" });
    setSession("app-route-token", { username: "admin", role: "admin" });
    window.history.replaceState({}, "", "/");
  });

  it("只保留 046 测量单元入口，旧 KPI 配置路由不可达", async () => {
    render(<App />);

    expect(await screen.findByText("任务列表页")).toBeTruthy();
    const nav = screen.getByRole("navigation", { name: "主导航" });
    expect(within(nav).getByRole("link", { name: /测\s*量\s*单\s*元/ })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "标签字典" })).toBeTruthy();
    expect(within(nav).queryByRole("link", { name: "指标与标签" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "基线管理" })).toBeNull();

    const user = userEvent.setup();
    await user.click(screen.getByRole("link", { name: /测\s*量\s*单\s*元/ }));
    expect(await screen.findByText("测量单元页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("测量单元");
  });

  it("任务 KPI 路由指向 046 结果页，任务详情入口保持唯一", async () => {
    window.history.replaceState({}, "", "/dicts");
    render(<App />);
    expect(await screen.findByText("数据字典页")).toBeTruthy();

    window.history.pushState({}, "", "/tasks/task-1/kpi");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByText("KPI 结果页")).toBeTruthy();
    expect(screen.getByTestId("app-page-title").textContent).toBe("KPI 结果");

    window.history.pushState({}, "", "/tasks/task-1");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByText("任务详情页")).toBeTruthy();

    const nav = screen.getByRole("navigation", { name: "主导航" });
    expect(within(nav).queryByRole("link", { name: /KPI/ })).toBeNull();
    expect(within(nav).getByRole("link", { name: /测\s*量\s*单\s*元/ })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "标签字典" })).toBeTruthy();
  });
});
