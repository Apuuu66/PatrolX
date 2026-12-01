import { expect, test } from "@playwright/test";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * US2 证据下钻完整入口 E2E。
 *
 * 独立播种一个 v7 任务：先证明结果页首屏不请求 evidence，再验证一次点击只加载
 * 一个目标，最后损坏同一目标文件并确认 fail-closed 错误提示。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const PACKAGE_FILE = path.join(packagesDir, "kpi-v7-evidence.zip");
const TASK_ID = "task-kpi_v7_evidence";

interface Harness {
  port: number;
  database: string;
  uploads: string;
  output: string;
}

interface EvidenceCall {
  url: string;
  resultId: string;
}

let harness: Harness;
let apiBase = "";
let brokenEvidencePath = "";
let brokenEvidenceOriginal: Buffer | null = null;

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
    throw new Error(`seed 命令失败：\n${result.stderr || result.stdout}`);
  }
  return result.stdout;
}

async function loginAdmin(page: import("@playwright/test").Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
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

async function waitForTaskCompleted(page: import("@playwright/test").Page, token: string) {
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

function generationDirectory(): string {
  const kpiRoot = path.join(harness.output, TASK_ID, "kpi");
  const current = readJson<{ generation_dir: string }>(path.join(kpiRoot, "current.json"));
  return path.join(kpiRoot, current.generation_dir);
}

function evidenceIdForResult(generationDir: string, resultId: string): string {
  const result = readJson<{ result_shards: Array<{ path: string }> }>(
    path.join(generationDir, "result.json"),
  );
  for (const shard of result.result_shards) {
    const payload = readJson<{
      rows: Array<{ result_id: string; evidence?: { evidence_id?: string } }>;
    }>(path.join(generationDir, shard.path));
    const row = payload.rows.find((item) => item.result_id === resultId);
    const evidenceId = row?.evidence?.evidence_id;
    if (evidenceId) return evidenceId;
  }
  throw new Error(`未找到结果 ${resultId} 对应的证据 ID`);
}

function resultIdFromCall(url: string): string {
  const segments = new URL(url).pathname.split("/").filter(Boolean);
  const index = segments.indexOf("metrics");
  const resultId = segments[index + 1];
  if (!resultId?.startsWith("kr_")) {
    throw new Error(`evidence URL 缺少 result_id：${url}`);
  }
  return resultId;
}

test.describe("KPI v7 证据下钻", () => {
  test.beforeAll(() => {
    if (!evidenceRoot) {
      throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
    }
    const harnessPath = path.join(v7RunRoot, "harness.json");
    if (!fs.existsSync(harnessPath)) {
      throw new Error(`缺少 v7 harness：${harnessPath}`);
    }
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
      throw new Error(`合成证据场景包生成失败：${generated}`);
    }
    fs.copyFileSync(generated, PACKAGE_FILE);
    if (!fs.existsSync(PACKAGE_FILE)) {
      throw new Error(`合成证据场景包不存在：${PACKAGE_FILE}`);
    }
    runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      PACKAGE_FILE,
    ]);
  });

  test("首屏不预取证据，点击只加载单目标且损坏文件可见报错", async ({ page }) => {
    test.setTimeout(300_000);

    const evidenceCalls: EvidenceCall[] = [];
    page.on("response", (response) => {
      if (new URL(response.url()).pathname.endsWith("/evidence")) {
        evidenceCalls.push({ url: response.url(), resultId: resultIdFromCall(response.url()) });
      }
    });

    await loginAdmin(page);
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();
    await uploadPackage(page);
    await waitForTaskCompleted(page, token as string);

    await page.goto(`/tasks/${TASK_ID}/kpi`);
    const tablist = page.getByRole("tablist", { name: "KPI 结果视图" });
    await expect(tablist).toBeVisible();
    const rows = page.getByTestId("kpi-v7-result-row");
    const availableRow = rows.filter({ hasText: "证据可用" }).first();
    await expect(availableRow).toBeVisible();
    expect(evidenceCalls).toEqual([]);

    await availableRow.getByRole("button", { name: "查看" }).click();
    const drawer = page.locator('div[role="dialog"][aria-modal="true"]');
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId("kpi-v7-evidence-object")).toBeVisible();
    await expect(drawer.getByTestId("kpi-v7-evidence-elapsed")).toContainText("加载耗时");
    expect(evidenceCalls.length).toBeGreaterThan(0);
    const targetResultId = evidenceCalls[0]!.resultId;
    const targetCallCount = evidenceCalls.length;
    expect(new Set(evidenceCalls.map((call) => call.resultId))).toEqual(new Set([targetResultId]));
    await drawer.getByRole("button", { name: "关闭" }).click();
    await expect(drawer).toBeHidden();

    const generationDir = generationDirectory();
    const evidenceId = evidenceIdForResult(generationDir, targetResultId);
    brokenEvidencePath = path.join(generationDir, "evidence", `${evidenceId}.json`);
    brokenEvidenceOriginal = fs.readFileSync(brokenEvidencePath);
    fs.writeFileSync(
      brokenEvidencePath,
      JSON.stringify({ schema_version: "broken" }),
      "utf-8",
    );

    await availableRow.getByRole("button", { name: "查看" }).click();
    await expect(drawer).toBeVisible();
    const alert = drawer.getByRole("alert");
    await expect(alert).toContainText("指标证据加载失败");
    await expect(alert).toContainText("证据文件已损坏，无法解析该指标证据。");
    const reloadCallCount = evidenceCalls.length - targetCallCount;
    expect(reloadCallCount).toBeGreaterThan(0);
    expect(new Set(evidenceCalls.map((call) => call.resultId))).toEqual(new Set([targetResultId]));
  });

  test.afterAll(() => {
    if (!harness) return;
    if (brokenEvidencePath && brokenEvidenceOriginal && fs.existsSync(brokenEvidencePath)) {
      fs.writeFileSync(brokenEvidencePath, brokenEvidenceOriginal);
    }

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
