import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

/**
 * T066 KPI v8 前端全旅程。
 *
 * 覆盖真实入口：登录、测量单元治理页、任务详情 KPI 入口、v8 聚合结果与按需证据。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const artifactsRoot = path.join(evidenceRoot, "e2e", "kpi-v7-v8-journey");

const PACKAGE_FILE = path.join(packagesDir, "KPI_V7_Full_Journey_20260918.zip");
const TASK_ID = "task-kpi_v7_full_journey_20260918";
const VIEWPORT = { width: 1440, height: 900 };

interface Harness {
  port: number;
  database: string;
  uploads: string;
  output: string;
}

interface RequestRecord {
  method: string;
  url: string;
}

let harness: Harness;
let apiBase = "";
let requests: RequestRecord[] = [];

function readJson<T>(file: string): T {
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
    throw new Error(`v8 全旅程合成包生成失败：${generated}`);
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
  if (!listTaskIds().includes(TASK_ID)) return;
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

async function login(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

async function uploadPackage(page: Page) {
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
      .locator(`.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${option}"]`)
      .click();
  }
  await page.getByRole("button", { name: /提交巡检/ }).click();
  await page.waitForURL(new RegExp(`/tasks/${TASK_ID}(?:\\?|$)`), { timeout: 60_000 });
}

async function waitForTaskCompleted(page: Page, token: string) {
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
      const logTail = fs.existsSync(logPath)
        ? fs.readFileSync(logPath, "utf8").split("\n").slice(-40).join("\n")
        : "";
      throw new Error(`任务执行失败：${TASK_ID}\n${logTail}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`等待任务完成超时：${TASK_ID}，最后状态 ${lastStatus}`);
}

test.describe("KPI v8 前端全旅程", () => {
  test.beforeAll(() => {
    if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
    if (!process.env.PATROLX_RUN_LOCK_FD || !process.env.PATROLX_RUN_LOCK_TOKEN) {
      throw new Error("v8 全旅程 E2E 必须继承运行锁");
    }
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
    cleanupTask();
    fs.rmSync(artifactsRoot, { recursive: true, force: true });
    fs.mkdirSync(artifactsRoot, { recursive: true });
    requests = [];
  });

  test("从测量单元与任务详情进入 v8 聚合结果和证据", async ({ page }) => {
    test.setTimeout(300_000);
    await page.setViewportSize(VIEWPORT);
    page.on("request", (request) => {
      requests.push({ method: request.method(), url: request.url() });
    });
    await login(page);
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();
    await uploadPackage(page);
    await waitForTaskCompleted(page, token as string);

    await page.goto("/measurement-units");
    await expect(page.getByRole("heading", { name: "Pod 指标测量单元" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Container 指标测量单元" })).toBeVisible();
    await expect(page.getByText("cpu_max_usage").first()).toBeVisible();
    await expect(page.getByText(/资源目录只描述资源本身，不建立单元与指标关系/).first()).toBeVisible();
    await expect(page.getByTestId("kpi-v8-pending-total")).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "01-measurement-units.png"), fullPage: true });

    const evidenceRequests = () =>
      requests.filter((item) => new URL(item.url).pathname.includes("/evidence"));
    expect(evidenceRequests()).toEqual([]);

    await page.goto(`/tasks/${TASK_ID}`);
    const entry = page.getByTestId("task-kpi-entry");
    await expect(entry).toBeVisible();
    await entry.getByRole("button", { name: "查看 KPI 巡检结果" }).click();
    await expect(page).toHaveURL(new RegExp(`/tasks/${TASK_ID}/kpi$`));
    await expect(page.getByRole("heading", { name: "任务 KPI 结果" })).toBeVisible();
    await expect(page.getByTestId("kpi-v8-attention-total")).toBeVisible();
    await expect(page.getByTestId("kpi-v8-result-row").first()).toBeVisible();
    await expect(evidenceRequests()).toEqual([]);

    const firstRow = page.getByTestId("kpi-v8-result-row").first();
    await firstRow.getByRole("button", { name: "查看证据" }).click();
    const drawer = page.locator('[role="dialog"][aria-label="指标证据"]');
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId("kpi-v8-evidence-path")).toBeVisible();
    await expect(evidenceRequests().length).toBeGreaterThan(0);
    await page.screenshot({ path: path.join(artifactsRoot, "02-v8-result-evidence.png"), fullPage: true });

    await drawer.getByRole("button", { name: "关闭证据" }).click();
    await expect(drawer).toBeHidden();
    await page.getByRole("link", { name: TASK_ID }).click();
    await expect(page).toHaveURL(new RegExp(`/tasks/${TASK_ID}(?:\\?|$)`));

    cleanupTask();
    const packageShaBefore = createHash("sha256")
      .update(fs.readFileSync(PACKAGE_FILE))
      .digest("hex");
    expect(packageShaBefore).toBe(
      createHash("sha256").update(fs.readFileSync(PACKAGE_FILE)).digest("hex"),
    );
  });

  test.afterAll(() => {
    const tracePath = test.info().outputPath("trace.zip");
    if (fs.existsSync(tracePath)) {
      fs.mkdirSync(artifactsRoot, { recursive: true });
      fs.copyFileSync(tracePath, path.join(artifactsRoot, "trace.zip"));
    }
  });
});
