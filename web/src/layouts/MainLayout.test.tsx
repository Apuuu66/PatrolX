import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiMe, setSession } from "../api/auth";
import { AuthProvider } from "../auth/AuthContext";
import { MainLayout, resolvePageTitle } from "./MainLayout";

vi.mock("../api/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/auth")>();
  return { ...actual, apiMe: vi.fn() };
});

function renderLayout(path: string) {
  return render(
    <App>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            element={
              <AuthProvider>
                <MainLayout />
              </AuthProvider>
            }
          >
            <Route index element={<div>页面内容</div>} />
            <Route path="*" element={<div>页面内容</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </App>,
  );
}

describe("MainLayout", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.mocked(apiMe).mockResolvedValue({ username: "admin", role: "admin" });
  });

  it("按路由解析顶栏标题，不重复产品名", () => {
    expect(resolvePageTitle("/")).toBe("巡检任务");
    expect(resolvePageTitle("/tasks")).toBe("巡检任务");
    expect(resolvePageTitle("/tasks/task-a")).toBe("任务详情");
    expect(resolvePageTitle("/tasks/task-a/rules/log.filter")).toBe("规则详情");
    expect(resolvePageTitle("/tasks/task-a/report")).toBe("巡检报告");
    expect(resolvePageTitle("/tasks/task-a/kpi")).toBe("KPI 结果工作台");
    expect(resolvePageTitle("/inventory/devices/dev-1")).toBe("设备详情");
    expect(resolvePageTitle("/inspectors")).toBe("规则管理");
    expect(resolvePageTitle("/metrics-labels")).toBe("指标与标签");
    expect(resolvePageTitle("/baselines")).toBe("基线管理");
    expect(resolvePageTitle("/tag-dictionary")).toBe("标签字典");
    expect(resolvePageTitle("/dicts")).toBe("数据字典");
    expect(resolvePageTitle("/unknown")).toBe("巡检任务");
  });

  it("顶栏左侧展示当前页面标题，右侧保留用户区", () => {
    renderLayout("/inspectors");

    expect(screen.getByTestId("app-page-title").textContent).toBe("规则管理");
    expect(screen.queryByText("系统维护巡检平台")).toBeNull();
  });

  it("访客模式下登录按钮不是主按钮权重", () => {
    renderLayout("/");

    const login = screen.getByRole("button", { name: /登\s*录/ });
    expect(login.classList.contains("app-button")).toBe(true);
    expect(login.classList.contains("app-button--small")).toBe(true);
    expect(login.classList.contains("app-button--primary")).toBe(false);
  });

  it("基础指标父菜单只包含四个配置入口，且不与数据字典混淆", () => {
    setSession("token-for-test", { username: "admin", role: "admin" });
    renderLayout("/tag-dictionary");

    const nav = screen.getByRole("navigation", { name: "主导航" });
    const toggle = within(nav).getByRole("button", { name: /基础指标/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(within(nav).queryByRole("link", { name: "基础指标" })).toBeNull();

    expect(within(nav).getByRole("link", { name: "测量单元" }).getAttribute("href")).toBe(
      "/measurement-units",
    );
    expect(within(nav).getByRole("link", { name: "指标与标签" }).getAttribute("href")).toBe(
      "/metrics-labels",
    );
    expect(within(nav).getByRole("link", { name: "基线管理" }).getAttribute("href")).toBe("/baselines");
    expect(within(nav).getByRole("link", { name: "标签字典" }).getAttribute("href")).toBe(
      "/tag-dictionary",
    );
    expect(within(nav).getByRole("link", { name: "数据字典" }).getAttribute("href")).toBe("/dicts");
    expect(within(nav).queryByRole("link", { name: /KPI/ })).toBeNull();
  });

  it("基础指标子路由高亮对应入口，父菜单折叠后子入口隐藏", async () => {
    setSession("token-for-test", { username: "admin", role: "admin" });
    renderLayout("/baselines");

    const nav = screen.getByRole("navigation", { name: "主导航" });
    const active = within(nav).getByRole("link", { name: "基线管理" });
    expect(active.classList.contains("is-selected")).toBe(true);
    expect(active.getAttribute("aria-current")).toBe("page");

    const toggle = within(nav).getByRole("button", { name: /基础指标/ });
    const user = userEvent.setup();
    await user.click(toggle);

    expect(within(nav).queryByRole("link", { name: "基线管理" })).toBeNull();
    expect(within(nav).getByRole("button", { name: /基础指标/ }).getAttribute("aria-expanded")).toBe(
      "false",
    );
  });

  it("侧边栏使用深色导航底，并保留可访问的当前菜单项", () => {
    setSession("token-for-test", { username: "admin", role: "admin" });
    const { container } = renderLayout("/inspectors");

    const sider = container.querySelector(".app-sider") as HTMLElement;
    expect(sider).not.toBeNull();
    expect(container.querySelector(".app-nav")).not.toBeNull();
    const item = within(sider).getByRole("link", { name: "规则管理" });
    expect(item.classList.contains("app-nav-link")).toBe(true);
    expect(item.classList.contains("is-selected")).toBe(true);
    expect(item.getAttribute("aria-current")).toBe("page");
  });
});
