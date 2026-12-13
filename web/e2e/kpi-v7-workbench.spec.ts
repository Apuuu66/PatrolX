import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import {
  validateKpiV8FixtureManifest,
  type KpiV8FixtureManifest,
} from "./kpi-v8-fixture-manifest";

/**
 * US1 结果页完整入口 E2E。
 *
 * 复用上传 smoke 派生的 v8 fixture manifest，覆盖任务详情入口到 v8 聚合结果页，
 * 并看护首屏不预取对象级证据。
 */

const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const fixtureManifestPath = path.join(evidenceRoot, "e2e", "v7", "fixture-manifest.json");

async function loginAdmin(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

test("从任务详情进入 v8 结果工作台且首屏不取证据", async ({ page }) => {
  test.setTimeout(120_000);
  if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
  if (!existsSync(fixtureManifestPath)) {
    throw new Error(`缺少 fixture manifest，请先运行 v8 上传 smoke：${fixtureManifestPath}`);
  }

  const manifest = JSON.parse(readFileSync(fixtureManifestPath, "utf-8")) as KpiV8FixtureManifest;
  validateKpiV8FixtureManifest(manifest);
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
  await expect(entry).toContainText(`测量单元 ${counts.units_total}`);
  await expect(entry).toContainText(`指标结果 ${counts.metric_results_total}`);
  await expect(entry).toContainText(`缺失 ${counts.no_data_total}`);
  await expect(entry).toContainText(`冲突 ${counts.conflict_total}`);
  await expect(entry).toContainText(`需要处理 ${counts.needs_attention_total}`);

  await entry.getByRole("button", { name: "查看 KPI 巡检结果" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${task.task_id}/kpi$`));
  await expect(page.getByRole("heading", { name: "任务 KPI 结果" })).toBeVisible();
  await expect(page.getByTestId("kpi-v8-attention-total")).toHaveText(
    String(counts.needs_attention_total),
  );
  await expect(page.getByTestId("kpi-v8-missing-total")).toHaveText(String(counts.no_data_total));
  await expect(page.getByTestId("kpi-v8-conflict-total")).toHaveText(String(counts.conflict_total));
  await expect(page.getByTestId("kpi-v8-result-row").first()).toBeVisible();
  await expect(page.getByTestId("kpi-v8-evidence-path")).toHaveCount(0);
  expect(evidenceRequests, "v8 结果首屏不得预取对象级证据").toEqual([]);
});
