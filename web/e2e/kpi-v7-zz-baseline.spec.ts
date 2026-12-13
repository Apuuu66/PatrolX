import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import {
  validateKpiV8FixtureManifest,
  type KpiV8FixtureManifest,
} from "./kpi-v8-fixture-manifest";

/**
 * US4 阈值基线验收。
 *
 * 上传 smoke 已保留 A/B 任务与 v8 快照；这里覆盖阈值、建议派生与 P95 采纳，
 * 只看护 create-only 基线入口，不编辑或清空既有建议。
 */

const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const fixtureManifestPath = path.join(evidenceRoot, "e2e", "v7", "fixture-manifest.json");

interface KpiTaskResult {
  config_version: string;
}

interface KpiBaselineSuggestionPage {
  items: Array<{
    version: string;
    unit_id: string;
    column_key: string;
    p95: number;
    p99: number;
    source_task_id: string;
  }>;
  total: number;
}

async function loginAdmin(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

test("阈值与最近任务建议可采纳 P95 基线", async ({ page }) => {
  test.setTimeout(180_000);
  if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
  if (!existsSync(fixtureManifestPath)) {
    throw new Error(`缺少 fixture manifest，请先运行 v8 上传 smoke：${fixtureManifestPath}`);
  }

  const manifest = JSON.parse(readFileSync(fixtureManifestPath, "utf-8")) as KpiV8FixtureManifest;
  validateKpiV8FixtureManifest(manifest);
  const task = manifest.tasks.a;
  const apiBase = "http://127.0.0.1:8013";

  await loginAdmin(page);
  const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
  expect(token).toBeTruthy();

  const resultResponse = await page.request.get(
    `${apiBase}/api/v8/kpi/tasks/${task.task_id}/result`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  expect(resultResponse.status(), await resultResponse.text()).toBe(200);
  const result = (await resultResponse.json()) as KpiTaskResult;

  const suggestionResponse = await page.request.get(
    `${apiBase}/api/v8/kpi/baselines/suggestions?page=1&page_size=50`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  expect(suggestionResponse.status(), await suggestionResponse.text()).toBe(200);
  const suggestions = (await suggestionResponse.json()) as KpiBaselineSuggestionPage;
  const sample = suggestions.items.find(
    (item) =>
      item.unit_id === task.metric_sample.unit_id &&
      item.column_key === task.metric_sample.source_column_key,
  );
  expect(sample).toBeTruthy();
  expect(result.config_version).toBe(sample!.version);

  await page.goto("/baselines");
  await expect(page.getByRole("heading", { name: "阈值基线配置" })).toBeVisible();
  await expect(page.getByTestId("threshold-row").first()).toBeVisible();
  await expect(page.getByTestId("baseline-suggestion").first()).toBeVisible();

  const suggestionCard = page
    .getByTestId("baseline-suggestion")
    .filter({ hasText: `${sample!.unit_id} / ${sample!.column_key}` })
    .filter({ hasText: sample!.source_task_id });
  await expect(suggestionCard).toHaveCount(1);
  await expect(suggestionCard).toContainText(`P95 ${sample!.p95} · P99 ${sample!.p99}`);
  await suggestionCard.getByRole("button", { name: "采纳 P95" }).click();
  await expect(page.getByText("基线已采纳。")).toBeVisible();

  const baselineRow = page
    .getByTestId("baseline-row")
    .filter({ hasText: `${sample!.unit_id} / ${sample!.column_key}` })
    .filter({ hasText: sample!.source_task_id });
  await expect(baselineRow).toHaveCount(1);
  await expect(baselineRow).toContainText("全局基线");
  await expect(baselineRow).toContainText(String(sample!.p95));
});
