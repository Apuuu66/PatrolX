import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import {
  validateKpiV8FixtureManifest,
  type KpiV8FixtureManifest,
} from "./kpi-v8-fixture-manifest";

/**
 * US5 测量单元治理 E2E。
 *
 * 复用上传 smoke 保留的任务现场，验证动态单元统计、待处理项显式忽略，
 * 以及 viewer 的只读边界。
 */

const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const fixtureManifestPath = path.join(evidenceRoot, "e2e", "v7", "fixture-manifest.json");

interface KpiPendingPage {
  items: Array<{
    item_id: string;
    title: string;
    task_id: string | null;
    status: "open" | "resolved" | "ignored";
  }>;
  total: number;
}

async function login(page: Page, username: string, password: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password);
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText(username)).toBeVisible();
}

async function assertUnitOverview(page: Page, manifest: KpiV8FixtureManifest) {
  const counts = manifest.tasks.a.expected_counts;
  await expect(page.getByTestId("kpi-v8-unit-total")).toHaveText(String(counts.units_total));
  await expect(page.getByTestId("kpi-v8-unit-enabled")).toHaveText("3");
  await expect(page.getByTestId("kpi-v8-observed-total")).toHaveText(String(counts.metrics_total));
  await expect(page.getByTestId("kpi-v8-pending-total")).toHaveText(String(counts.pending_total));
  await expect(page.getByTestId("kpi-v8-unit-card")).toHaveCount(counts.units_total);
  await expect(page.getByTestId("kpi-v8-pending-item")).toHaveCount(counts.pending_total);
}

test("管理员治理测量单元，查看者保持只读", async ({ page }) => {
  test.setTimeout(180_000);
  if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
  if (!existsSync(fixtureManifestPath)) {
    throw new Error(`缺少 fixture manifest，请先运行 v8 上传 smoke：${fixtureManifestPath}`);
  }

  const manifest = JSON.parse(readFileSync(fixtureManifestPath, "utf-8")) as KpiV8FixtureManifest;
  validateKpiV8FixtureManifest(manifest);
  const apiBase = "http://127.0.0.1:8013";

  await login(page, "e2e-admin", "e2e-admin-123");
  const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
  expect(token).toBeTruthy();

  await page.goto("/measurement-units");
  await expect(page.getByRole("heading", { name: "测量单元", exact: true })).toBeVisible();
  await assertUnitOverview(page, manifest);

  const pendingResponse = await page.request.get(
    `${apiBase}/api/v8/kpi/pending?page=1&page_size=200&status=open`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  expect(pendingResponse.status(), await pendingResponse.text()).toBe(200);
  const pending = (await pendingResponse.json()) as KpiPendingPage;
  expect(pending.total).toBe(manifest.tasks.a.expected_counts.pending_total);
  const pendingItem = pending.items[0];
  expect(pendingItem).toBeTruthy();

  // API 是跨任务去重视图；页面按相同顺序展示同组 pending 卡片，直接治理首项。
  const pendingCard = page.getByTestId("kpi-v8-pending-item").first();
  await expect(pendingCard).toContainText(pendingItem!.title);
  await pendingCard.getByRole("button", { name: `忽略 ${pendingItem!.title}` }).click();
  await expect(page.getByTestId("kpi-v8-pending-item")).toHaveCount(
    manifest.tasks.a.expected_counts.pending_total - 1,
  );
  await expect(page.getByTestId("kpi-v8-pending-total")).toHaveText(
    String(manifest.tasks.a.expected_counts.pending_total - 1),
  );

  await page.evaluate(() => localStorage.clear());
  await login(page, "e2e-viewer", "e2e-viewer-123");
  await page.goto("/measurement-units");
  await expect(page.getByText("只读").first()).toBeVisible();
  await expect(page.locator(".ant-switch")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^忽略 / })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "编辑片段" })).toHaveCount(0);
  await expect(page.getByText("只读", { exact: true }).first()).toBeVisible();
});
