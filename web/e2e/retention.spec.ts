import { expect, test } from "@playwright/test";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";

import type { Page } from "@playwright/test";

/**
 * KPI v7 磁盘留存治理端到端场景。
 *
 * 由 `playwright.retention.config.ts` 在独立后端（e2e/.tmp-retention、8011/5184）运行。
 * seed 只按本场景记录清理 output/<task_id>/kpi/；上传包与普通任务现场保留，v7 读取
 * 通过 completed fence 精确区分“已清理”“需重建”“结果未发布”。
 */

const E2E_DIR = path.join(process.cwd(), "e2e", ".tmp-retention");
const OUTPUT_DIR = path.join(E2E_DIR, "output");
const UPLOADS_DIR = path.join(E2E_DIR, "uploads");
const REPORT_PATH = path.join(E2E_DIR, "retention-report.json");
const SOURCE_PACKAGE = path.join(E2E_DIR, "retention-source", "retention-scene-01.zip");
const CLEANED_TASK_ID = "task-retention_scene_01";
const NEWEST_TASK_ID = "task-retention_scene_51";
const RETENTION_SCENE_PREFIX = "task-retention_scene_";

type FileFingerprint = {
  size: number;
  mtime_ns: number;
  sha256: string;
};

type RetentionReport = {
  package_file: string;
  package_checksum: string;
  seeded_task_ids: string[];
  cleaned_task_id: string;
  newest_task_id: string;
  retained_task_ids: string[];
  purged_tasks: string[];
  already_cleaned: string[];
  failed_tasks: string[];
  duplicate_cleanup: {
    purged_tasks: string[];
    already_cleaned: string[];
    failed_tasks: string[];
  };
  package_fingerprint: {
    before: FileFingerprint;
    after: FileFingerprint;
  };
  fence_matrix: Array<{
    task_id: string;
    expected_status: number;
    expected_code: string | null;
  }>;
  published: {
    result_id: string;
    evidence_id: string;
    generation_id: string;
  };
  config_counts: Record<string, number>;
};

const report: RetentionReport = JSON.parse(readFileSync(REPORT_PATH, "utf-8"));

function sceneDirs(kind: "output" | "uploads"): string[] {
  return readdirSync(path.join(E2E_DIR, kind), { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && entry.name.startsWith(RETENTION_SCENE_PREFIX))
    .map((entry) => entry.name)
    .sort();
}

function taskOutput(taskId: string, relativePath = ""): string {
  return path.join(OUTPUT_DIR, taskId, relativePath);
}

async function loginAdmin(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

async function authorizationHeaders(page: Page): Promise<{ Authorization: string }> {
  const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
  expect(token).toBeTruthy();
  return { Authorization: `Bearer ${token}` };
}

test("51 个任务只清理最旧任务的 KPI 目录，上传包和普通现场保留", async () => {
  expect(report.seeded_task_ids).toHaveLength(51);
  expect(report.retained_task_ids).toHaveLength(50);
  expect(report.cleaned_task_id).toBe(CLEANED_TASK_ID);
  expect(report.newest_task_id).toBe(NEWEST_TASK_ID);
  expect(report.purged_tasks).toEqual([CLEANED_TASK_ID]);
  expect(report.already_cleaned).toEqual([]);
  expect(report.failed_tasks).toEqual([]);

  expect(sceneDirs("output")).toEqual(
    [CLEANED_TASK_ID, ...report.retained_task_ids].sort(),
  );
  expect(sceneDirs("uploads")).toEqual(
    [CLEANED_TASK_ID, ...report.retained_task_ids].sort(),
  );
  expect(existsSync(taskOutput(CLEANED_TASK_ID, "kpi"))).toBe(false);
  expect(existsSync(taskOutput(CLEANED_TASK_ID, "task.json"))).toBe(true);
  expect(existsSync(taskOutput(CLEANED_TASK_ID, "rules"))).toBe(true);
  expect(existsSync(taskOutput(CLEANED_TASK_ID, "report.html"))).toBe(true);
  expect(existsSync(taskOutput(CLEANED_TASK_ID, "execution.log"))).toBe(true);
  expect(existsSync(path.join(UPLOADS_DIR, CLEANED_TASK_ID, report.package_file))).toBe(true);
  expect(existsSync(path.join(UPLOADS_DIR, CLEANED_TASK_ID, `${CLEANED_TASK_ID}.zip`))).toBe(true);
  expect(existsSync(SOURCE_PACKAGE)).toBe(true);

  expect(report.package_fingerprint.before).toEqual(report.package_fingerprint.after);
  expect(report.package_fingerprint.before.sha256).toBe(report.package_checksum);
  expect(report.package_fingerprint.after.sha256).toBe(report.package_checksum);
  expect(existsSync(taskOutput(NEWEST_TASK_ID, "kpi"))).toBe(true);
});

test("v7 读取闸门按 completed fence 精确区分清理、重建和未发布", async ({ page }) => {
  await loginAdmin(page);
  const headers = await authorizationHeaders(page);

  for (const scenario of report.fence_matrix) {
    const response = await page.request.get(`/api/v7/kpi/tasks/${scenario.task_id}/summary`, { headers });
    expect(response.status(), scenario.task_id).toBe(scenario.expected_status);
    if (scenario.expected_code === null) {
      const summary = await response.json();
      expect(summary.task_id).toBe(scenario.task_id);
      expect(summary.generation_id).toBe(report.published.generation_id);
      continue;
    }
    expect((await response.json()).code, scenario.task_id).toBe(scenario.expected_code);
  }

  const evidenceResponse = await page.request.get(
    `/api/v7/kpi/tasks/${NEWEST_TASK_ID}/metrics/${report.published.result_id}/evidence`,
    { headers },
  );
  expect(evidenceResponse.status()).toBe(200);
  const evidence = await evidenceResponse.json();
  expect(evidence.evidence_id).toBe(report.published.evidence_id);
  expect(evidence.points).toHaveLength(3);
  expect(evidence.daily_summary).toHaveLength(3);
});

test("清理后的任务详情提示 KPI 已清理，但报告和日志仍可查看", async ({ page }) => {
  await loginAdmin(page);
  const headers = await authorizationHeaders(page);

  const summaryResponse = await page.request.get(`/api/v7/kpi/tasks/${CLEANED_TASK_ID}/summary`, { headers });
  expect(summaryResponse.status()).toBe(410);
  expect((await summaryResponse.json()).code).toBe("scene_cleaned");

  await page.goto(`/tasks/${CLEANED_TASK_ID}`);
  await expect(page.getByTestId("task-kpi-cleaned")).toBeVisible();
  await expect(page.getByTestId("logs-scene-cleaned")).toHaveCount(0);
  await expect(page.getByTestId("report-scene-cleaned")).toHaveCount(0);

  await page.getByRole("tab", { name: "执行日志" }).click();
  await expect(page.getByText("留存场景 01")).toBeVisible();
  await page.getByRole("tab", { name: "报告预览" }).click();
  await expect(
    page.frameLocator('iframe[title="巡检报告"]').getByText("合成留存治理任务报告"),
  ).toBeVisible();
});

test("最新任务可进入 v7 结果页并查看三点测量历史证据", async ({ page }) => {
  await loginAdmin(page);
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto(`/tasks/${NEWEST_TASK_ID}`);
  const entry = page.getByTestId("task-kpi-entry");
  await expect(entry).toBeVisible();
  await expect(entry).toContainText("全部指标 1");
  await expect(entry).toContainText("团队关注 1");
  await expect(entry).toContainText("需要处理 1");

  await entry.getByRole("button", { name: "查看 KPI 巡检结果" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${NEWEST_TASK_ID}/kpi$`));
  await expect(page.getByRole("tablist", { name: "KPI 结果视图" })).toBeVisible();

  const resultRow = page.getByTestId("kpi-v7-result-row");
  await expect(resultRow).toBeVisible();
  await expect(resultRow).toContainText("成功率");

  await resultRow.getByRole("button", { name: "查看" }).click();
  const drawer = page.locator('div[role="dialog"][aria-label="成功率证据"]');
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText("输入点数3");
  await expect(drawer).toContainText("有效点数3");
});
