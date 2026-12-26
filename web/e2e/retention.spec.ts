import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";

/**
 * 046 留存治理端到端：51 个任务只触发最旧任务 KPI 派生数据清理；任务边界资产保留。
 */
const E2E_DIR = path.join(process.cwd(), "e2e", ".tmp-retention");
const OUTPUT_DIR = path.join(E2E_DIR, "output");
const UPLOADS_DIR = path.join(E2E_DIR, "uploads");
const REPORT_PATH = path.join(E2E_DIR, "retention-report.json");
const SOURCE_PACKAGE = path.join(E2E_DIR, "retention-source", "retention-scene-01.zip");
const RETENTION_SCENE_PREFIX = "task-kpi_retention_046_scene_";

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

async function loginAdmin(page: Page): Promise<{ Authorization: string }> {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
  const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
  expect(token).toBeTruthy();
  return { Authorization: `Bearer ${token}` };
}

test("51 个任务只清理最旧任务的 KPI 派生数据，任务边界资产保留", async () => {
  expect(report.seeded_task_ids).toHaveLength(51);
  expect(report.retained_task_ids).toHaveLength(50);
  expect(report.purged_tasks).toEqual([]);
  expect(report.already_cleaned).toEqual([report.cleaned_task_id]);
  expect(report.failed_tasks).toEqual([]);
  expect(report.duplicate_cleanup.purged_tasks).toEqual([]);
  expect(report.duplicate_cleanup.already_cleaned).toEqual([report.cleaned_task_id]);
  expect(report.duplicate_cleanup.failed_tasks).toEqual([]);

  expect(sceneDirs("output")).toEqual(report.seeded_task_ids.sort());
  expect(sceneDirs("uploads")).toEqual(report.seeded_task_ids.sort());

  const cleanedId = report.cleaned_task_id;
  expect(existsSync(taskOutput(cleanedId, "kpi"))).toBe(false);
  expect(existsSync(taskOutput(cleanedId, "prepared/kpi.measurement_units"))).toBe(false);
  expect(existsSync(taskOutput(cleanedId, "task.json"))).toBe(true);
  expect(existsSync(taskOutput(cleanedId, "rules"))).toBe(true);
  expect(existsSync(taskOutput(cleanedId, "report.html"))).toBe(true);
  expect(existsSync(taskOutput(cleanedId, "execution.log"))).toBe(true);
  expect(existsSync(path.join(UPLOADS_DIR, cleanedId, `KPI_Retention_046_Scene_01.zip`))).toBe(true);
  expect(existsSync(SOURCE_PACKAGE)).toBe(true);

  expect(report.package_fingerprint.before).toEqual(report.package_fingerprint.after);
  expect(report.package_fingerprint.before.sha256).toBe(report.package_checksum);

  const newestId = report.newest_task_id;
  expect(existsSync(taskOutput(newestId, "kpi"))).toBe(true);
  expect(existsSync(taskOutput(newestId, "prepared/kpi.measurement_units"))).toBe(true);
});

test("KPI 读取接口按 KPI-only 清理状态返回 410 或最新结果", async ({ page }) => {
  const headers = await loginAdmin(page);

  for (const scenario of report.fence_matrix) {
    const response = await page.request.get(
      `/api/v1/kpi/tasks/${scenario.task_id}/result`,
      { headers },
    );
    expect(response.status(), scenario.task_id).toBe(scenario.expected_status);
    const payload = await response.json();
    if (scenario.expected_code) {
      expect(payload.code).toBe(scenario.expected_code);
    } else {
      expect(payload.task_id).toBe(scenario.task_id);
    }
  }

  const purgedId = report.cleaned_task_id;
  for (const endpoint of [
    `/api/v1/kpi/tasks/${purgedId}/result/units/pod_metric_unit/metrics`,
    `/api/v1/kpi/tasks/${purgedId}/result/files`,
  ]) {
    const response = await page.request.get(endpoint, { headers });
    expect(response.status()).toBe(410);
    expect((await response.json()).code).toBe("TASK_DATA_PURGED");
  }

  const newestFiles = await page.request.get(
    `/api/v1/kpi/tasks/${report.newest_task_id}/result/files`,
    { headers },
  );
  expect(newestFiles.status()).toBe(200);
  expect((await newestFiles.json()).total).toBeGreaterThan(0);
});
