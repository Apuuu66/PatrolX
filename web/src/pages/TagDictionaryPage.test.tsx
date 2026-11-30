import { configure, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { makeTagV7, type KpiTagV7 } from "../test/kpiV7Fixtures";
import { TagDictionaryPage } from "./TagDictionaryPage";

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

  return { ApiError, get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() };
});

vi.mock("../api/http", () => ({
  ApiError: mocks.ApiError,
  v7Client: { GET: mocks.get, POST: mocks.post, PATCH: mocks.patch, DELETE: mocks.delete },
}));

interface GetInit {
  params?: {
    path?: Record<string, unknown>;
    query?: Record<string, unknown>;
  };
}

const teamTag = makeTagV7({ usage_count: 3 });
const mediaTag = makeTagV7({
  tag_id: "tag-media",
  code: "media",
  name: "媒体",
  description: "媒体业务重点关注",
  color: "#fa8c16",
  sort_order: 20,
  usage_count: 0,
  state: "disabled",
});

function installHappyPath(options: { tags?: KpiTagV7[] } = {}) {
  const tags = options.tags ?? [teamTag, mediaTag];
  mocks.get.mockImplementation(async (path: string, _init?: GetInit) => {
    if (path === "/api/v7/kpi/tags") {
      return { data: { items: tags, page: 1, page_size: 20, total: tags.length } };
    }
    throw new Error(`unexpected GET ${path}`);
  });
}

function renderPage() {
  return render(
    <MemoryRouter>
      <App>
        <TagDictionaryPage />
      </App>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  authState.user = null;
  authState.canWrite = false;
  mocks.get.mockReset();
  mocks.post.mockReset();
  mocks.patch.mockReset();
  mocks.delete.mockReset();
});

describe("TagDictionaryPage v7 标签字典", () => {
  it("展示附加标签、颜色色块与使用数量，不提供主行为编辑入口", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("团队关注")).toBeTruthy();
    expect(screen.getByText("媒体")).toBeTruthy();
    expect(screen.getByText("#1677ff")).toBeTruthy();
    expect(screen.getByText("#fa8c16")).toBeTruthy();
    expect(screen.getByText("3 个指标")).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /新增主行为|创建主行为|编辑主行为定义|删除主行为/ }),
    ).toBeNull();
    expect(screen.getByText(/主行为定义由系统内置/)).toBeTruthy();

    const dots = document.querySelectorAll(".kpi-v7-color-dot");
    expect(
      Array.from(dots).some(
        (dot) => (dot as HTMLElement).style.background === "rgb(250, 140, 22)",
      ),
    ).toBe(true);
  });

  it("创建附加标签时提交名称、颜色和 Idempotency-Key", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.post.mockResolvedValue({
      data: makeTagV7({
        tag_id: "tag-core",
        code: "core_metric",
        name: "核心指标",
        description: "核心指标重点看护",
        color: "#52c41a",
        usage_count: 0,
      }),
    });
    renderPage();

    expect(await screen.findByText("团队关注")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "新建附加标签" }));

    const dialog = (await screen.findByRole("dialog")) as HTMLElement;
    expect(within(dialog).getByText("新建附加标签")).toBeTruthy();
    await userEvent.type(within(dialog).getByRole("textbox", { name: "标签名称" }), "核心指标");
    await userEvent.type(
      within(dialog).getByRole("textbox", { name: "标签说明" }),
      "核心指标重点看护",
    );
    await userEvent.type(within(dialog).getByRole("textbox", { name: "标签颜色" }), "#52c41a");
    await userEvent.click(within(dialog).getByRole("button", { name: "创建标签" }));

    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
    const [path, init] = mocks.post.mock.calls[0] as [
      string,
      { headers?: Record<string, string>; body?: unknown },
    ];
    expect(path).toBe("/api/v7/kpi/tags");
    expect(init.headers?.["Idempotency-Key"]).toBeTruthy();
    expect(init.body).toMatchObject({
      name: "核心指标",
      description: "核心指标重点看护",
      color: "#52c41a",
      state: "active",
      sort_order: 0,
    });
  });

  it("非法颜色不允许保存", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("团队关注")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "新建附加标签" }));

    const dialog = (await screen.findByRole("dialog")) as HTMLElement;
    await userEvent.type(within(dialog).getByRole("textbox", { name: "标签名称" }), "新标签");
    await userEvent.type(within(dialog).getByRole("textbox", { name: "标签颜色" }), "red");
    await userEvent.click(within(dialog).getByRole("button", { name: "创建标签" }));

    expect(await within(dialog).findByText("颜色只能留空或使用 #RRGGBB 格式")).toBeTruthy();
    expect(mocks.post).not.toHaveBeenCalled();
  });

  it("编辑标签时携带 revision 与变更原因，标签身份不变", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.patch.mockResolvedValue({
      data: makeTagV7({ name: "团队关注（更新）", revision: 2 }),
    });
    renderPage();

    const row = (await screen.findByText("团队关注")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: /编\s*辑/ }));

    const title = await screen.findByText("编辑附加标签：团队关注");
    const dialog = title.closest('[role="dialog"]') as HTMLElement;
    const nameInput = within(dialog).getByRole("textbox", { name: "标签名称" });
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, "团队关注（更新）");
    await userEvent.type(within(dialog).getByRole("textbox", { name: "变更原因" }), "调整展示名称");
    await userEvent.click(within(dialog).getByRole("button", { name: "保存标签" }));

    await waitFor(() => expect(mocks.patch).toHaveBeenCalledTimes(1));
    const [path, init] = mocks.patch.mock.calls[0] as [string, GetInit & { body?: unknown }];
    expect(path).toBe("/api/v7/kpi/tags/{tag_id}");
    expect(init.params?.path).toEqual({ tag_id: "tag-team" });
    expect(init.body).toMatchObject({
      expected_revision: 1,
      name: "团队关注（更新）",
      color: "#1677ff",
      state: "active",
      sort_order: 10,
      change_reason: "调整展示名称",
    });
  });

  it("使用中的标签删除按钮禁用并提示先移除使用关系", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    renderPage();

    const row = (await screen.findByText("团队关注")).closest("tr") as HTMLElement;
    const deleteButton = within(row).getByRole("button", { name: /删\s*除/ }) as HTMLButtonElement;
    expect(deleteButton.disabled).toBe(true);

    await userEvent.hover(deleteButton);
    expect(
      await screen.findByText("标签使用中，请先移除所有指标使用关系后再删除"),
    ).toBeTruthy();
    expect(mocks.delete).not.toHaveBeenCalled();
  });

  it("未使用标签可确认删除并调用 DELETE", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    installHappyPath();
    mocks.delete.mockResolvedValue({ data: undefined, error: undefined });
    renderPage();

    const row = (await screen.findByText("媒体")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: /删\s*除/ }));

    const confirmTitle = await screen.findByText("删除附加标签");
    const popconfirm = confirmTitle.closest(".ant-popconfirm") as HTMLElement;
    expect(popconfirm).toBeTruthy();
    await userEvent.click(within(popconfirm).getByRole("button", { name: /删\s*除/ }));

    await waitFor(() => expect(mocks.delete).toHaveBeenCalledTimes(1));
    const [path, init] = mocks.delete.mock.calls[0] as [string, GetInit];
    expect(path).toBe("/api/v7/kpi/tags/{tag_id}");
    expect(init.params?.path).toEqual({ tag_id: "tag-media" });
  });

  it("viewer 只读，不展示新建、编辑和删除入口", async () => {
    authState.user = { username: "viewer", role: "viewer" };
    authState.canWrite = false;
    installHappyPath();
    renderPage();

    expect(await screen.findByText("团队关注")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "新建附加标签" })).toBeNull();
    expect(screen.queryByRole("button", { name: /编\s*辑/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /删\s*除/ })).toBeNull();
    expect(screen.getAllByText("只读").length).toBeGreaterThan(0);
  });

  it("加载失败时展示错误并可重试", async () => {
    authState.user = { username: "admin", role: "admin" };
    authState.canWrite = true;
    mocks.get.mockRejectedValueOnce(new Error("network down"));
    installHappyPath();
    renderPage();

    expect(await screen.findByText("标签字典加载失败")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByText("团队关注")).toBeTruthy();
  });
});
