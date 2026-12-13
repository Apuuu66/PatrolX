import { expect, test, type Page } from "@playwright/test";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  FIXTURE_MANIFEST_SCHEMA_VERSION,
  validateKpiV8FixtureManifest,
  type KpiV8FixtureCounts,
  type KpiV8FixtureManifest,
  type KpiV8FixtureTask,
} from "./kpi-v8-fixture-manifest";
import { isWithin } from "./evidence-root";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRootEnv = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRootEnv, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const fixtureManifestPath = path.join(v7RunRoot, "fixture-manifest.json");

const PACKAGE_BASENAME = "KPI_V7_Representative_20260918";
const TASK_IDS = {
  a: "task-kpi_v7_representative_20260918_a",
  b: "task-kpi_v7_representative_20260918_b",
  c: "task-kpi_v7_representative_20260918_c",
} as const;

const EXPECTED_COUNTS: KpiV8FixtureCounts = {
  units_total: 3,
  metrics_total: 12,
  metric_results_total: 84,
  needs_attention_total: 4,
  no_data_total: 17,
  conflict_total: 0,
  ignored_columns_total: 0,
  pending_total: 16,
};

interface Harness {
  port: number;
  evidence_root: string;
  database: string;
  uploads: string;
  output: string;
}

interface MetricResult {
  unit_id: string;
  source_column_key: string;
  object_key: string;
  judgment: { need_action: boolean };
}

interface ResultPayload {
  counts: KpiV8FixtureCounts;
  pending_total: number;
  units: Array<{ metrics: MetricResult[] }>;
}

interface FixtureBundle {
  taskId: string;
  packagePath: string;
  task: KpiV8FixtureTask;
}

let harness: Harness;
let apiBase = "";

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, "utf8")) as T;
}

function sha256File(file: string): string {
  return createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

function runPython(args: string[]): { status: number; stdout: string; stderr: string } {
  const result = spawnSync(venvPython, args, {
    cwd: repoRoot,
    env: { ...process.env, PYTHONPATH: repoRoot },
    encoding: "utf8",
  });
  if (result.error) throw result.error;
  return { status: result.status ?? -1, stdout: result.stdout, stderr: result.stderr };
}

function buildPackages(): Record<"a" | "b" | "c", string> {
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
  ]);
  if (generated.status !== 0) {
    throw new Error(`生成 KPI v8 合成包失败：\n${generated.stderr}`);
  }
  const basePackage = generated.stdout.trim().split("\n").pop() ?? "";
  if (!basePackage || !fs.existsSync(basePackage)) {
    throw new Error(`合成包生成结果不可读：${generated.stdout}`);
  }
  const packages = {
    a: path.join(packagesDir, `${PACKAGE_BASENAME}_A.zip`),
    b: path.join(packagesDir, `${PACKAGE_BASENAME}_B.zip`),
    c: path.join(packagesDir, `${PACKAGE_BASENAME}_C.zip`),
  };
  for (const packagePath of Object.values(packages)) {
    fs.copyFileSync(basePackage, packagePath);
  }
  return packages;
}

async function loginAdmin(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

async function uploadPackage(page: Page, file: string, taskId: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /上传/ }).first().click();
  await expect(page.getByText("上传数据包（一个压缩包 = 一个任务）")).toBeVisible();
  await page.setInputFiles('input[type="file"]', file);
  const selectByLabel = (label: string) =>
    page.locator(".ant-form-item").filter({ hasText: label }).locator(".ant-select");
  for (const [label, option] of [
    ["省份", "江苏"],
    ["运营商", "移动"],
    ["网元类型", "UMF"],
  ] as const) {
    await selectByLabel(label).click();
    await page
      .locator(`.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${option}"]`)
      .click();
  }
  await page.getByRole("button", { name: /提交巡检/ }).click();
  await page.waitForURL(new RegExp(`/tasks/${taskId}(?:\\?|$)`), { timeout: 60_000 });
}

async function apiGet(page: Page, token: string, urlPath: string) {
  return page.request.get(`${apiBase}${urlPath}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
}

async function waitForTaskCompleted(page: Page, token: string, taskId: string) {
  const deadline = Date.now() + 180_000;
  let lastStatus = "";
  while (Date.now() < deadline) {
    const response = await apiGet(page, token, `/api/v2/tasks/${taskId}`);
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

function readFixtureTask(taskId: string, packagePath: string): KpiV8FixtureTask {
  const summary = readJson<ResultPayload>(path.join(harness.output, taskId, "kpi_v8", "summary.json"));
  expect(summary.status).toBe("ready");
  const counts: KpiV8FixtureCounts = { ...summary.counts, pending_total: summary.pending_total };
  expect(counts).toEqual(EXPECTED_COUNTS);
  const metric = summary.units
    .flatMap((unit) => unit.metrics)
    .find((item) => item.judgment.need_action);
  if (!metric) throw new Error(`任务 ${taskId} 没有可复用的需处理指标样本`);
  return {
    task_id: taskId,
    package_file: packagePath,
    package_sha256: sha256File(packagePath),
    expected_counts: counts,
    metric_sample: {
      unit_id: metric.unit_id,
      source_column_key: metric.source_column_key,
      object_key: metric.object_key,
    },
  };
}

async function assertTaskResult(page: Page, token: string, task: KpiV8FixtureTask) {
  const response = await apiGet(page, token, `/api/v8/kpi/tasks/${task.task_id}/result`);
  expect(response.status(), await response.text()).toBe(200);
  const result = (await response.json()) as ResultPayload;
  expect({ ...result.counts, pending_total: result.pending_total }).toEqual(task.expected_counts);

  await page.goto(`/tasks/${task.task_id}`);
  const entry = page.getByTestId("task-kpi-entry");
  await expect(entry).toBeVisible({ timeout: 30_000 });
  await expect(entry).toContainText(`测量单元 ${task.expected_counts.units_total}`);
  await expect(entry).toContainText(`指标结果 ${task.expected_counts.metric_results_total}`);
  await expect(entry).toContainText(`缺失 ${task.expected_counts.no_data_total}`);
  await expect(entry).toContainText(`冲突 ${task.expected_counts.conflict_total}`);
  await expect(entry).toContainText(`需要处理 ${task.expected_counts.needs_attention_total}`);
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
  if (output.status !== 0) throw new Error(output.stderr);
  return JSON.parse(output.stdout.trim()) as string[];
}

function cleanupTask(taskId: string) {
  const args = [
    path.join(webRoot, "e2e", "clean_kpi_v7_scene.py"),
    "--database",
    harness.database,
    "--output",
    harness.output,
    "--uploads",
    harness.uploads,
    "--task-id",
    taskId,
  ];
  for (const retainedTaskId of listTaskIds().filter((item) => item !== taskId)) {
    args.push("--retain-task-id", retainedTaskId);
  }
  const cleaned = runPython(args);
  expect(cleaned.status, cleaned.stderr).toBe(0);
  // v8 smoke 的清理目标是完整派生 KPI 现场；v7 retention 只保留 kpi/ 删除边界。
  fs.rmSync(path.join(harness.output, taskId, "kpi_v8"), { recursive: true, force: true });
  return cleaned;
}

test.describe("v8 真实上传 smoke", () => {
  test.beforeAll(() => {
    if (!evidenceRootEnv) {
      throw new Error("缺少 PATROLX_EVIDENCE_ROOT；v8 E2E 证据必须写入仓库外");
    }
    if (isWithin(evidenceRootEnv, repoRoot)) {
      throw new Error(`PATROLX_EVIDENCE_ROOT 必须位于仓库外：${evidenceRootEnv}`);
    }
    const harnessPath = path.join(v7RunRoot, "harness.json");
    if (!fs.existsSync(harnessPath)) {
      throw new Error(`缺少 v8 harness：${harnessPath}`);
    }
    harness = readJson<Harness>(harnessPath);
    apiBase = `http://127.0.0.1:${harness.port}`;
    const packages = buildPackages();
    runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      packages.a,
    ]);
  });

  test("上传 A/B/C 并从 v8 发布产物派生 fixture manifest", async ({ page }) => {
    test.setTimeout(300_000);
    const packages = {
      a: path.join(packagesDir, `${PACKAGE_BASENAME}_A.zip`),
      b: path.join(packagesDir, `${PACKAGE_BASENAME}_B.zip`),
      c: path.join(packagesDir, `${PACKAGE_BASENAME}_C.zip`),
    };

    await loginAdmin(page);
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();

    for (const key of ["a", "b", "c"] as const) {
      await uploadPackage(page, packages[key], TASK_IDS[key]);
      await waitForTaskCompleted(page, String(token), TASK_IDS[key]);
      const uploadedPackage = path.join(
        harness.uploads,
        TASK_IDS[key],
        path.basename(packages[key]),
      );
      expect(fs.existsSync(uploadedPackage), `上传包未落盘：${uploadedPackage}`).toBe(true);
    }

    const bundles: Record<"a" | "b" | "c", FixtureBundle> = {
      a: { taskId: TASK_IDS.a, packagePath: packages.a, task: readFixtureTask(TASK_IDS.a, packages.a) },
      b: { taskId: TASK_IDS.b, packagePath: packages.b, task: readFixtureTask(TASK_IDS.b, packages.b) },
      c: { taskId: TASK_IDS.c, packagePath: packages.c, task: readFixtureTask(TASK_IDS.c, packages.c) },
    };
    for (const bundle of Object.values(bundles)) {
      await assertTaskResult(page, String(token), bundle.task);
    }

    cleanupTask(TASK_IDS.c);
    const cleanedResponse = await apiGet(
      page,
      String(token),
      `/api/v8/kpi/tasks/${TASK_IDS.c}/result`,
    );
    expect(cleanedResponse.status()).toBe(410);
    expect((await cleanedResponse.json()) as Record<string, unknown>).toMatchObject({ code: "kpi_result_gone" });
    await page.goto(`/tasks/${TASK_IDS.c}`);
    await expect(page.getByTestId("task-kpi-cleaned")).toBeVisible({ timeout: 30_000 });

    const manifest: KpiV8FixtureManifest = {
      schema_version: FIXTURE_MANIFEST_SCHEMA_VERSION,
      evidence_root: harness.evidence_root,
      tasks: {
        a: bundles.a.task,
        b: bundles.b.task,
        cleaned: bundles.c.task,
      },
    };
    validateKpiV8FixtureManifest(manifest);
    fs.writeFileSync(fixtureManifestPath, `${JSON.stringify(manifest, null, 2)}\n`);
  });

  test("smoke 成功后保留 Playwright trace", () => {
    const traceRoot = path.join(harness.evidence_root, "e2e", "v7", "playwright", "test-results");
    const traces: string[] = [];
    const walk = (directory: string) => {
      for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
        const full = path.join(directory, entry.name);
        if (entry.isDirectory()) walk(full);
        else if (entry.name === "trace.zip") traces.push(full);
      }
    };
    if (fs.existsSync(traceRoot)) walk(traceRoot);
    expect(traces.length, `未找到 trace.zip：${traceRoot}`).toBeGreaterThan(0);
    for (const trace of traces) {
      expect(fs.statSync(trace).size, `trace 为空：${trace}`).toBeGreaterThan(0);
    }
  });
});
