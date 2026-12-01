import { expect, test, type Page } from "@playwright/test";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * US5 标签字典完整链路 E2E。
 *
 * 先创建附加标签并分配给 CPU 指标，再上传合成任务；随后验证标签进入任务结果、
 * 标签字典展示使用关系且删除被阻断，同时确认主行为定义没有被本次标签操作修改。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const PACKAGE_FILE = path.join(packagesDir, "kpi_v7_tag_dictionary.zip");
const TASK_ID = "task-kpi_v7_tag_dictionary";
const TAG_NAME = "E2E 团队关注标签";
const METRIC_ID = "cpu_max_usage";

interface Harness {
  port: number;
  database: string;
  uploads: string;
  output: string;
}

interface KpiSummary {
  generation_id: string;
}

let harness: Harness;
let apiBase = "";

function readJson<T = Record<string, unknown>>(file: string): T {
  return JSON.parse(fs.readFileSync(file, "utf8")) as T;
}

function runPython(args: string[]): string {
  const result = spawnSync(venvPython, args, {
    cwd: repoRoot,
    env: { ...process.env, PYTHONPATH: repoRoot },
    encoding: "utf8",
  });
  if (result.status !== 0) {
    throw new Error(`Python 命令失败：\n${result.stderr || result.stdout}`);
  }
  return result.stdout;
}

function buildPackage() {
  fs.mkdirSync(packagesDir, { recursive: true });
  const generated = runPython([
    "-c",
    [
      "from pathlib import Path",
      "from tests.fixtures.make_real_package import build_kpi_v7_fixture",
      "import sys",
      "print(build_kpi_v7_fixture(Path(sys.argv[1])))",
    ].join("\n"),
    packagesDir,
  ]).trim().split("\n").pop() ?? "";
  if (!generated || !fs.existsSync(generated)) {
    throw new Error(`合成标签场景包生成失败：${generated}`);
  }
  fs.copyFileSync(generated, PACKAGE_FILE);
}

function listTaskIds(): string[] {
  const output = runPython([
    "-c",
    [
      "import json, os, sys",
      "os.environ['PATROLX_SQLITE_PATH'] = sys.argv[1]",
      "from app.services import task_db",
      "print(json.dumps([record.task_id for record in task_db.list_task_records()]))",
    ].join("\n"),
    harness.database,
  ]);
  return JSON.parse(output.trim()) as string[];
}

function cleanupTask() {
  if (!harness || !listTaskIds().includes(TASK_ID)) return;

  const args = [
    path.join(webRoot, "e2e", "clean_kpi_v7_scene.py"),
    "--database",
    harness.database,
    "--output",
    harness.output,
    "--uploads",
    harness.uploads,
    "--task-id",
    TASK_ID,
  ];
  for (const retainedTaskId of listTaskIds().filter((item) => item !== TASK_ID)) {
    args.push("--retain-task-id", retainedTaskId);
  }
  runPython(args);
}

async function login(page: Page, username: string, password: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password);
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText(username)).toBeVisible();
}

async function uploadPackage(page: Page, packageFile: string, taskId: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /上传/ }).first().click();
  await expect(page.getByText("上传数据包（一个压缩包 = 一个任务）")).toBeVisible();
  await page.setInputFiles('input[type="file"]', packageFile);
  const selectByLabel = (label: string) =>
    page.locator(".ant-form-item").filter({ hasText: label }).locator(".ant-select");
  for (const [label, option] of [
    ["省份", "江苏"],
    ["运营商", "移动"],
    ["网元类型", "UMF"],
  ] as const) {
    await selectByLabel(label).click();
    await page
      .locator(
        `.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${option}"]`,
      )
      .click();
  }
  await page.getByRole("button", { name: /提交巡检/ }).click();
  await page.waitForURL(new RegExp(`/tasks/${taskId}(?:\\?|$)`), { timeout: 60_000 });
}

async function waitForTaskCompleted(page: Page, token: string, taskId: string) {
  const deadline = Date.now() + 180_000;
  let lastStatus = "";
  while (Date.now() < deadline) {
    const response = await page.request.get(`${apiBase}/api/v2/tasks/${taskId}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (response.status() !== 200) {
      throw new Error(`读取任务失败 HTTP ${response.status()}：${await response.text()}`);
    }
    const task = (await response.json()) as { status: string };
    lastStatus = task.status;
    if (task.status === "completed") return;
    if (task.status === "failed") {
      const logPath = path.join(harness.output, taskId, "execution.log");
      const logTail = fs.existsSync(logPath)
        ? fs.readFileSync(logPath, "utf8").split("\n").slice(-40).join("\n")
        : "";
      throw new Error(`任务执行失败：${taskId}\n${logTail}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`等待任务完成超时：${taskId}，最后状态 ${lastStatus}`);
}

async function readSummaryGeneration(page: Page, token: string, taskId: string): Promise<string> {
  const response = await page.request.get(
    `${apiBase}/api/v7/kpi/tasks/${taskId}/summary`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  if (response.status() !== 200) {
    throw new Error(`读取 KPI summary 失败 HTTP ${response.status()}：${await response.text()}`);
  }
  const summary = (await response.json()) as KpiSummary;
  return summary.generation_id;
}

async function createAdditionalTag(page: Page) {
  await page.goto("/tag-dictionary");
  await expect(page.getByRole("heading", { name: "标签字典" })).toBeVisible();
  await page.getByRole("button", { name: "新建附加标签" }).click();

  const drawer = page.locator('div[role="dialog"][aria-modal="true"]');
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("主行为定义由系统内置，只读且不可新增")).toBeVisible();
  await drawer.getByRole("textbox", { name: "标签名称" }).fill(TAG_NAME);
  await drawer.getByRole("textbox", { name: "标签说明" }).fill("E2E 验证指标分配与结果筛选");
  await drawer.getByRole("textbox", { name: "标签颜色" }).fill("#1677ff");
  await drawer.getByRole("button", { name: "创建标签" }).click();

  await expect(page.getByText("附加标签已创建")).toBeVisible();
  await expect(drawer).toBeHidden();
  await page.getByLabel("搜索标签").fill(TAG_NAME);
  await page.getByLabel("搜索标签").press("Enter");

  const tagRow = page.getByRole("row").filter({ hasText: TAG_NAME });
  await expect(tagRow).toHaveCount(1);
  await expect(tagRow).toContainText("0 个指标");
}

async function assignTagToCpuMetric(page: Page) {
  await page.goto("/metrics-labels");
  await expect(page.getByRole("heading", { name: "指标标签" })).toBeVisible();
  await page.getByLabel("搜索指标").fill(METRIC_ID);
  await page.getByLabel("搜索指标").press("Enter");

  const metricRow = page.getByRole("row").filter({ hasText: METRIC_ID });
  await expect(metricRow).toHaveCount(1);
  await metricRow.getByRole("button", { name: "编辑标签" }).click();

  const drawer = page.locator('div[role="dialog"][aria-modal="true"]');
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("radio", { name: "CPU 看护" })).toBeChecked();
  await expect(drawer.locator('section[aria-label="主行为标签"]').getByRole("radio")).toHaveCount(5);
  await expect(
    drawer.getByText("五个主行为定义由系统内置，只能为单个指标选择，不能新增、删除或修改判定语义。"),
  ).toBeVisible();

  await drawer.getByRole("combobox", { name: "附加标签" }).click();
  await page
    .locator(
      `.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${TAG_NAME}"]`,
    )
    .click();
  await drawer.getByRole("button", { name: "保存标签配置" }).click();
  await expect(page.getByText("指标标签已保存，只影响后续巡检")).toBeVisible();
  await expect(drawer).toBeHidden();

  await expect(metricRow).toBeVisible();
  await expect(metricRow).toContainText(TAG_NAME);
}

async function assertUsedTagCannotBeDeleted(page: Page) {
  await page.goto("/tag-dictionary");
  await expect(page.getByRole("heading", { name: "标签字典" })).toBeVisible();
  await page.getByLabel("搜索标签").fill(TAG_NAME);
  await page.getByLabel("搜索标签").press("Enter");

  const tagRow = page.getByRole("row").filter({ hasText: TAG_NAME });
  await expect(tagRow).toHaveCount(1);
  await expect(tagRow).toContainText("1 个指标");

  const deleteButton = tagRow.getByRole("button", { name: /^删\s*除$/ });
  await expect(deleteButton).toBeDisabled();
  await deleteButton.hover({ trial: true });
  await expect(
    page.getByText("标签使用中，请先移除所有指标使用关系后再删除"),
  ).toBeVisible();
}

test.describe("KPI v7 标签字典", () => {
  test.beforeAll(() => {
    if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
    const harnessPath = path.join(v7RunRoot, "harness.json");
    if (!fs.existsSync(harnessPath)) throw new Error(`缺少 v7 harness：${harnessPath}`);
    harness = readJson<Harness>(harnessPath);
    apiBase = `http://127.0.0.1:${harness.port}`;
    buildPackage();

    runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      PACKAGE_FILE,
    ]);
  });

  test("管理员分配附加标签并在结果页按标签筛选", async ({ page }) => {
    test.setTimeout(300_000);

    await login(page, "e2e-admin", "e2e-admin-123");
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();

    await createAdditionalTag(page);
    await assignTagToCpuMetric(page);
    await assertUsedTagCannotBeDeleted(page);

    await uploadPackage(page, PACKAGE_FILE, TASK_ID);
    await waitForTaskCompleted(page, token as string, TASK_ID);
    const generationBeforeFilter = await readSummaryGeneration(page, token as string, TASK_ID);

    await page.goto(`/tasks/${TASK_ID}/kpi`);
    const tablist = page.getByRole("tablist", { name: "KPI 结果视图" });
    await expect(tablist).toBeVisible();
    await tablist.getByRole("tab", { name: /全部指标 75/ }).click();

    const tagCheckbox = page.getByRole("checkbox", { name: TAG_NAME });
    await expect(tagCheckbox).toBeVisible();
    await tagCheckbox.check();
    await expect(page.getByTestId("kpi-v7-filter-count")).toHaveText(
      /筛选后 [1-9][0-9]* 项/,
    );

    const taggedRow = page
      .getByTestId("kpi-v7-result-row")
      .filter({ hasText: "pod-cpu-high" })
      .filter({ hasText: METRIC_ID });
    await expect(taggedRow).toHaveCount(1);
    await expect(taggedRow).toContainText(TAG_NAME);
    await expect(taggedRow).toContainText("CPU 看护");

    const generationAfterFilter = await readSummaryGeneration(page, token as string, TASK_ID);
    expect(generationAfterFilter).toBe(generationBeforeFilter);

    const screenshotPath = path.join(
      v7RunRoot,
      "screenshots",
      "tag-dictionary-filter-results.png",
    );
    fs.mkdirSync(path.dirname(screenshotPath), { recursive: true });
    await page.screenshot({ path: screenshotPath, fullPage: true });
    expect(fs.statSync(screenshotPath).size).toBeGreaterThan(0);
  });

  test.afterAll(() => {
    if (!harness) return;
    cleanupTask();
  });
});
