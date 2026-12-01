import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import type { ExpectedCounts } from "./kpi-v7-fixture-manifest";

/**
 * US1 结果页完整入口 E2E。
 *
 * 复用同一次 v7 套件中上传 smoke 派生的 fixture manifest，只覆盖从任务详情进入
 * 结果页、三个视图切换和首屏禁止预取证据的完整用户路径。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const fixtureManifestPath = path.join(evidenceRoot, "e2e", "v7", "fixture-manifest.json");

interface FixtureTask {
  task_id: string;
  expected_counts: ExpectedCounts;
}

async function loginAdmin(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

test("从任务详情进入结果页并切换三个视图", async ({ page }) => {
  test.setTimeout(120_000);
  if (!evidenceRoot) {
    throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
  }
  if (!existsSync(fixtureManifestPath)) {
    throw new Error(`缺少 fixture manifest，请先运行 v7 上传 smoke：${fixtureManifestPath}`);
  }

  const manifest = JSON.parse(readFileSync(fixtureManifestPath, "utf-8")) as { tasks: { a: FixtureTask } };
  const task = manifest.tasks.a;
  const counts = task.expected_counts;
  const evidenceRequests: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.includes("/evidence")) {
      evidenceRequests.push(request.url());
    }
  });

  await loginAdmin(page);
  await page.goto(`/tasks/${task.task_id}`);
  const entry = page.getByTestId("task-kpi-entry");
  await expect(entry).toBeVisible();
  await expect(entry).toContainText(`全部指标 ${counts.total}`);
  await expect(entry).toContainText(`需要处理 ${counts.needs_attention}`);

  await entry.getByRole("button", { name: "查看 KPI 巡检结果" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${task.task_id}/kpi$`));
  const tablist = page.getByRole("tablist", { name: "KPI 结果视图" });
  await expect(tablist).toBeVisible();

  const rows = page.getByTestId("kpi-v7-result-row");
  const views = [
    { label: "需处理", count: counts.needs_attention },
    { label: "团队关注", count: counts.team_focus },
    { label: "全部指标", count: counts.total },
  ];
  for (const [index, view] of views.entries()) {
    const tab = tablist.getByRole("tab", { name: `${view.label} ${view.count}` });
    await tab.click();
    await expect(tab).toBeVisible();
    await expect(tab).toHaveAttribute("aria-selected", "true");
    // 结果页首屏固定 page_size=50；视图总数由 tab 计数看护，行数只看护当前页。
    if (view.count === 0) {
      await expect(rows).toHaveCount(0);
    } else {
      await expect(rows.first()).toBeVisible();
      await expect(rows).toHaveCount(Math.min(50, view.count));
    }
    if (index < views.length - 1) {
      await expect(tablist.getByRole("tab", { name: `${views[index + 1]!.label} ${views[index + 1]!.count}` })).toBeVisible();
    }
  }

  expect(evidenceRequests, "结果页首屏和视图切换不得预取证据").toEqual([]);
});
