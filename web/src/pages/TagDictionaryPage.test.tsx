import { configure, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { KpiTag } from "../api/kpi046";
import { TagDictionaryPage } from "./TagDictionaryPage";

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
  listTags: vi.fn(),
  createTag: vi.fn(),
  patchTag: vi.fn(),
  enableTag: vi.fn(),
  disableTag: vi.fn(),
  deleteTag: vi.fn(),
}));

vi.mock("../api/kpi046", () => ({
  listKpiTags: mocks.listTags,
  createKpiTag: mocks.createTag,
  patchKpiTag: mocks.patchTag,
  enableKpiTag: mocks.enableTag,
  disableKpiTag: mocks.disableTag,
  deleteKpiTag: mocks.deleteTag,
}));

function page(items: KpiTag[], total = items.length) {
  return { items, total, page: 1, page_size: 50 };
}

function makeTag(values: Partial<KpiTag> = {}): KpiTag {
  return {
    tag_id: "tag-custom",
    preset_key: null,
    name: "线上重点",
    color: "#52C41A",
    sort_order: 50,
    enabled: true,
    created_at: "2026-12-14T00:00:00Z",
    updated_at: "2026-12-14T00:00:00Z",
    ...values,
  } as unknown as KpiTag;
}

const tags = [
  makeTag({ tag_id: "tag-team", preset_key: "team_focus", name: "团队关注", color: "#1677FF", sort_order: 10 }),
  makeTag({ tag_id: "tag-media", preset_key: "media", name: "媒体", color: "#13C2C2", sort_order: 20 }),
  makeTag({ tag_id: "tag-core", preset_key: "core_metric", name: "核心指标", color: "#722ED1", sort_order: 30 }),
  makeTag({ tag_id: "tag-oncall", preset_key: "on_call", name: "值班关注", color: "#FA8C16", sort_order: 40 }),
  makeTag({ tag_id: "tag-custom", preset_key: null, name: "线上重点", color: "#52C41A", sort_order: 50 }),
];

function renderPage() {
  return render(<TagDictionaryPage />);
}

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset());
  authState.user = { username: "admin", role: "admin" };
  authState.canWrite = true;
  mocks.listTags.mockResolvedValue(page(tags));
  mocks.createTag.mockResolvedValue(makeTag());
  mocks.patchTag.mockResolvedValue(makeTag());
  mocks.enableTag.mockResolvedValue(makeTag());
  mocks.disableTag.mockResolvedValue(makeTag());
});

describe("TagDictionaryPage 046", () => {
  it("展示预置标签并禁止删除预置标签", async () => {
    renderPage();

    expect((await screen.findByTestId("kpi046-tag-row-tag-team")).textContent).toContain("团队关注");
    expect(screen.getByTestId("kpi046-tag-row-tag-team").textContent).toContain("预置");
    expect(within(screen.getByTestId("kpi046-tag-row-tag-team")).queryByRole("button", { name: /^删\s*除$/ })).toBeNull();
    expect(within(screen.getByTestId("kpi046-tag-row-tag-custom")).getByRole("button", { name: /^删\s*除$/ })).toBeTruthy();
  });

  it("支持新建自定义标签", async () => {
    const user = userEvent.setup();
    authState.canWrite = true;
    renderPage();

    await screen.findByTestId("kpi046-tag-row-tag-team");
    await user.click(screen.getByRole("button", { name: /^新\s*建\s*标\s*签$/ }));
    await user.type(screen.getByLabelText("标签名称"), "故障复盘");
    await user.click(screen.getByRole("button", { name: /^保\s*存\s*标\s*签$/ }));

    await expect(mocks.createTag).toHaveBeenCalledWith({
      name: "故障复盘",
      color: "#1677FF",
      sort_order: 15,
      actor: "admin",
    });
  });

  it("支持停用与恢复标签", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByTestId("kpi046-tag-row-tag-custom");
    await user.click(within(screen.getByTestId("kpi046-tag-row-tag-custom")).getByRole("button", { name: /^停\s*用$/ }));
    await expect(mocks.disableTag).toHaveBeenCalledWith("tag-custom", "admin");
  });

  it("支持恢复停用标签", async () => {
    const user = userEvent.setup();
    mocks.listTags.mockResolvedValue(page([makeTag({ tag_id: "tag-custom", name: "线上重点", enabled: false })]));
    renderPage();

    await screen.findByTestId("kpi046-tag-row-tag-custom");
    await user.click(within(screen.getByTestId("kpi046-tag-row-tag-custom")).getByRole("button", { name: /^启\s*用$/ }));
    await expect(mocks.enableTag).toHaveBeenCalledWith("tag-custom", "admin");
  });

  it("浏览者不能维护标签", async () => {
    authState.canWrite = false;
    renderPage();

    await screen.findByTestId("kpi046-tag-row-tag-custom");
    expect(screen.queryByRole("button", { name: /^新\s*建\s*标\s*签$/ })).toBeNull();
    expect(within(screen.getByTestId("kpi046-tag-row-tag-custom")).queryByRole("button", { name: /^编\s*辑$/ })).toBeNull();
  });
});
