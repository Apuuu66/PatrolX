import { expect, test, type Page } from "@playwright/test";

/**
 * US5 标签字典 v7 功能验收。
 *
 * 不上传任务、不访问任务 KPI 旧结果；只覆盖附加标签创建、展示和未使用可删除。
 */

const TAG_NAME = "E2E 未使用附加标签";
const TAG_DESCRIPTION = "仅验证标签字典自身能力";

async function loginAdmin(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

function tagRow(page: Page) {
  return page.getByRole("row").filter({ hasText: TAG_NAME });
}

test("附加标签可创建、展示并在未使用时删除", async ({ page }) => {
  test.setTimeout(120_000);
  await loginAdmin(page);
  await page.goto("/tag-dictionary");
  await expect(page.getByRole("heading", { name: "标签字典" })).toBeVisible();
  await expect(page.getByText("主行为定义由系统内置，只读且不可新增。")).toBeVisible();

  await page.getByRole("button", { name: "新建附加标签" }).click();
  const drawer = page.locator("div[role=\"dialog\"][aria-modal=\"true\"]");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("主行为定义由系统内置，只读且不可新增")).toBeVisible();
  await drawer.getByRole("textbox", { name: "标签名称" }).fill(TAG_NAME);
  await drawer.getByRole("textbox", { name: "标签说明" }).fill(TAG_DESCRIPTION);
  await drawer.getByRole("textbox", { name: "标签颜色" }).fill("#1677ff");
  await drawer.getByRole("button", { name: "创建标签" }).click();
  await expect(page.getByText("附加标签已创建")).toBeVisible();
  await expect(drawer).toBeHidden();

  await page.getByLabel("搜索标签").fill(TAG_NAME);
  await page.getByLabel("搜索标签").press("Enter");
  const row = tagRow(page);
  await expect(row).toHaveCount(1);
  await expect(row).toContainText(TAG_DESCRIPTION);
  await expect(row).toContainText("#1677ff");
  await expect(row).toContainText("0 个指标");
  await expect(row.getByRole("button", { name: /^删\s*除$/ })).toBeEnabled();

  await row.getByRole("button", { name: /^删\s*除$/ }).click();
  const confirm = page.locator(".ant-popconfirm");
  await confirm.getByRole("button", { name: /删\s*除/ }).click();
  await expect(page.getByText("附加标签已删除")).toBeVisible();
  await expect(row).toHaveCount(0);
});
