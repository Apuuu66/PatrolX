import { expect, test } from "@playwright/test";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * US3 配置维护完整入口 E2E。
 *
 * 独立上传一个 v7 任务，先验证测量单元入口、候选视图和指标标签编辑，再确认
 * viewer 只读；编辑后通过 generation_id 断言当前任务没有被重算。测试结束后
 * 通过真实清理链路删除任务现场，并把被确认的 discovery 指标恢复为候选状态。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const PACKAGE_FILE = path.join(packagesDir, "kpi-v7-config.zip");
const TASK_ID = "task-kpi_v7_config";
const UNKNOWN_METRIC = "Custom Unknown Metric";

interface Harness {
  port: number;
  database: string;
  uploads: string;
  output: string;
}

interface KpiSummary {
  generation_id: string;
}

interface KpiMetricPage {
  items: Array<{
    metric_definition_id: string;
    metric_id: string;
    primary_behavior: string;
    lifecycle_state: string;
  }>;
}

let harness: Harness;
let apiBase = "";

function readJson<T = Record<string, unknown>>(file: string): T {
  return JSON.parse(fs.readFileSync(file, "utf-8")) as T;
}

function runPython(args: string[]): string {
  const result = spawnSync(venvPython, args, {
    cwd: repoRoot,
    env: { ...process.env, PYTHONPATH: repoRoot },
    encoding: "utf-8",
  });
  if (result.status !== 0) {
    throw new Error(`Python 命令失败：\n${result.stderr || result.stdout}`);
  }
  return result.stdout;
}

function seedDiscoveredCandidate() {
  runPython([
    "-c",
    [
      "import json, os, sqlite3, sys",
      "from app.services.kpi_v7.discovery import metric_definition_id_for, normalize_source_column",
      "database, metric_id = sys.argv[1:3]",
      "os.environ['PATROLX_SQLITE_PATH'] = database",
      "source_column = metric_id",
      "metric_definition_id = metric_definition_id_for(source_column)",
      "source_column_key = normalize_source_column(source_column)",
      "binding_id = 'binding_' + metric_definition_id.split('_', 1)[1]",
      "patterns = json.dumps(['kpi/pod_metric_unit_15_0_[^/]+\\\\.csv'])",
      "with sqlite3.connect(database) as connection:",
      "    connection.execute(",
      "        'INSERT OR IGNORE INTO kpi_v7_metric_definitions '",
      "        '(metric_definition_id, metric_id, name_zh, name_en, unit_code, display_unit, '",
      "        'primary_behavior, lifecycle_state, source, revision, created_at, updated_at) '",
      "        'VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)',",
      "        (metric_definition_id, metric_id, metric_id, metric_id, 'unknown',",
      "         'display_only', 'pending', 'discovered'),",
      "    )",
      "    connection.execute(",
      "        'INSERT OR IGNORE INTO kpi_v7_metric_bindings '",
      "        '(binding_id, measurement_unit_id, object_key, metric_definition_id, source_column, '",
      "        'source_column_key, source_path_patterns, state, source, revision, created_at, updated_at) '",
      "        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)',",
      "        (binding_id, 'pod_metric_unit', 'default/pod-cpu-high', metric_definition_id,",
      "         source_column, source_column_key, patterns, 'candidate', 'discovered'),",
      "    )",
    ].join("\n"),
    harness.database,
    UNKNOWN_METRIC,
  ]);
}

function cleanupDiscoveredCandidate() {
  runPython([
    "-c",
    [
      "import sqlite3, sys",
      "database, metric_id = sys.argv[1:3]",
      "with sqlite3.connect(database) as connection:",
      "    connection.execute(",
      "        'DELETE FROM kpi_v7_metric_bindings WHERE metric_definition_id='",
      "        '(SELECT metric_definition_id FROM kpi_v7_metric_definitions WHERE metric_id=?) '",
      "        'AND source=?',",
      "        (metric_id, 'discovered'),",
      "    )",
      "    connection.execute('DELETE FROM kpi_v7_metric_definitions WHERE metric_id=?', (metric_id,))",
    ].join("\n"),
    harness.database,
    UNKNOWN_METRIC,
  ]);
}

async function login(page: import("@playwright/test").Page, username: string, password: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password);
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText(username)).toBeVisible();
}

async function uploadPackage(page: import("@playwright/test").Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /上传/ }).first().click();
  await expect(page.getByText("上传数据包（一个压缩包 = 一个任务）")).toBeVisible();
  await page.setInputFiles('input[type="file"]', PACKAGE_FILE);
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
  await page.waitForURL(new RegExp(`/tasks/${TASK_ID}(?:\\?|$)`), { timeout: 60_000 });
}

async function waitForTaskCompleted(
  page: import("@playwright/test").Page,
  token: string,
) {
  const deadline = Date.now() + 180_000;
  let lastStatus = "";
  while (Date.now() < deadline) {
    const response = await page.request.get(`${apiBase}/api/v2/tasks/${TASK_ID}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (response.status() !== 200) {
      throw new Error(`读取任务失败 HTTP ${response.status()}：${await response.text()}`);
    }
    const task = (await response.json()) as { status: string };
    lastStatus = task.status;
    if (task.status === "completed") return;
    if (task.status === "failed") {
      const logPath = path.join(harness.output, TASK_ID, "execution.log");
      throw new Error(
        `任务执行失败：${TASK_ID}\n${fs.readFileSync(logPath, "utf-8").split("\n").slice(-40).join("\n")}`,
      );
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`等待任务完成超时：${TASK_ID}，最后状态 ${lastStatus}`);
}

async function readSummaryGeneration(
  page: import("@playwright/test").Page,
  token: string,
): Promise<string> {
  const response = await page.request.get(`${apiBase}/api/v7/kpi/tasks/${TASK_ID}/summary`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (response.status() !== 200) {
    throw new Error(`读取 KPI summary 失败 HTTP ${response.status()}：${await response.text()}`);
  }
  const summary = (await response.json()) as KpiSummary;
  return summary.generation_id;
}

async function findUnknownMetric(
  page: import("@playwright/test").Page,
  token: string,
): Promise<KpiMetricPage["items"][number]> {
  const query = new URLSearchParams({ search: UNKNOWN_METRIC, page: "1", page_size: "50" });
  const response = await page.request.get(`${apiBase}/api/v7/kpi/metrics?${query}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (response.status() !== 200) {
    throw new Error(`读取 discovery 指标失败 HTTP ${response.status()}：${await response.text()}`);
  }
  const payload = (await response.json()) as KpiMetricPage;
  const metric = payload.items.find((item) => item.metric_id === UNKNOWN_METRIC);
  if (!metric) throw new Error(`任务未发现未知指标：${UNKNOWN_METRIC}`);
  return metric;
}

async function openMeasurementUnits(page: import("@playwright/test").Page) {
  await page.getByRole("link", { name: "测量单元" }).click();
  await page.waitForURL("/measurement-units");
  await expect(page.getByRole("heading", { name: "Pod 指标测量单元", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Container 指标测量单元", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "选择 Pod 指标测量单元" }).click();
}

async function openMetricsLabels(page: import("@playwright/test").Page) {
  await page.getByRole("link", { name: "指标与标签" }).click();
  await page.waitForURL("/metrics-labels");
  await expect(page.getByRole("heading", { name: "指标标签" })).toBeVisible();
}

test.describe("KPI v7 配置维护", () => {
  test.beforeAll(() => {
    if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
    const harnessPath = path.join(v7RunRoot, "harness.json");
    if (!fs.existsSync(harnessPath)) throw new Error(`缺少 v7 harness：${harnessPath}`);
    harness = readJson<Harness>(harnessPath);
    apiBase = `http://127.0.0.1:${harness.port}`;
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
      throw new Error(`合成配置场景包生成失败：${generated}`);
    }
    fs.copyFileSync(generated, PACKAGE_FILE);
    runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      PACKAGE_FILE,
    ]);
    seedDiscoveredCandidate();
  });

  test("管理员维护测量单元与指标标签，查看者保持只读", async ({ page }) => {
    test.setTimeout(300_000);

    await login(page, "e2e-admin", "e2e-admin-123");
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();

    await uploadPackage(page);
    await waitForTaskCompleted(page, token as string);
    const generationBefore = await readSummaryGeneration(page, token as string);
    const unknownMetric = await findUnknownMetric(page, token as string);
    expect(unknownMetric.lifecycle_state).toBe("pending");

    await openMeasurementUnits(page);
    const candidatePanel = page.getByRole("region", { name: "识别候选与冲突" });
    await expect(candidatePanel).toBeVisible();
    await expect(candidatePanel.getByText("Custom Unknown Metric").first()).toBeVisible();

    await openMetricsLabels(page);
    await page.getByLabel("搜索指标").fill(UNKNOWN_METRIC);
    await page.getByLabel("搜索指标").press("Enter");
    const row = page.getByRole("row").filter({ hasText: UNKNOWN_METRIC });
    await expect(row).toBeVisible();
    await row.getByRole("button", { name: "编辑标签" }).click();

    const drawer = page.locator('div[role="dialog"][aria-modal="true"]');
    await expect(drawer).toBeVisible();
    await expect(drawer.getByText("当前任务使用任务启动时冻结的配置快照，不会因本次编辑重算。")).toBeVisible();
    await drawer.getByRole("radio", { name: "CPU 看护" }).click();
    await drawer.getByRole("radio", { name: "确认绑定，进入后续巡检配置" }).click();
    await drawer.getByRole("button", { name: "保存标签配置" }).click();
    await expect(page.getByText("指标标签已保存，只影响后续巡检")).toBeVisible();
    await expect(drawer).toBeHidden();

    await expect(row).toBeVisible();
    const generationAfter = await readSummaryGeneration(page, token as string);
    expect(generationAfter).toBe(generationBefore);

    await page.evaluate(() => localStorage.clear());
    await login(page, "e2e-viewer", "e2e-viewer-123");
    await openMeasurementUnits(page);
    await expect(page.locator(".ant-switch")).toHaveCount(0);
    await expect(page.getByText("只读").first()).toBeVisible();

    await openMetricsLabels(page);
    await expect(page.getByRole("button", { name: "编辑标签" })).toHaveCount(0);
    await expect(page.getByText("只读").first()).toBeVisible();
  });

  test.afterAll(() => {
    if (!harness) return;
    cleanupDiscoveredCandidate();

    const currentFile = path.join(harness.output, TASK_ID, "kpi", "current.json");
    if (!fs.existsSync(currentFile)) return;
    runPython([
      path.join(webRoot, "e2e", "clean_kpi_v7_scene.py"),
      "--database",
      harness.database,
      "--output",
      harness.output,
      "--uploads",
      harness.uploads,
      "--task-id",
      TASK_ID,
    ]);
  });
});
