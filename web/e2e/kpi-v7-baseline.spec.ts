import { expect, test, type Page } from "@playwright/test";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/**
 * US4 基线冻结与后续任务生效 E2E。
 *
 * 先上传任务 A 并冻结初始基线，再通过基线管理页编辑和清空两条 CPU 基线，
 * 最后上传任务 B。断言任务 A 产物保持不变，任务 B 对编辑基线使用新值、
 * 对清空基线进入 no_baseline，而不是沿用旧基线误判为超基线。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const PACKAGE_BASENAME = "kpi_v7_baseline";
const PACKAGE_FILES = {
  a: path.join(packagesDir, `${PACKAGE_BASENAME}_A.zip`),
  b: path.join(packagesDir, `${PACKAGE_BASENAME}_B.zip`),
} as const;
const TASK_IDS = {
  a: `task-${PACKAGE_BASENAME}_a`,
  b: `task-${PACKAGE_BASENAME}_b`,
} as const;
const NEEDS_ATTENTION_COUNT = 18;

interface Harness {
  port: number;
  evidence_root: string;
  database: string;
  uploads: string;
  output: string;
}

interface KpiBaseline {
  baseline_id: string;
  object_key: string;
  metric_id: string;
  baseline_value: number | null;
  state: "active" | "no_baseline";
  revision: number;
  last_edited_by: string | null;
}

interface KpiBaselinePage {
  items: KpiBaseline[];
}

interface CurrentPublication {
  generation_dir: string;
}

interface ResultShard {
  path: string;
}

interface ResultRoot {
  result_shards: ResultShard[];
}

interface CpuResultSnapshot {
  status: string;
  status_detail: string;
  status_reason: string | null;
  baseline: {
    status: string;
    value_percent: number | null;
  };
  today: {
    value: number | null;
  };
}

let harness: Harness;
let apiBase = "";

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

function buildPackages() {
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
    throw new Error(`合成基线场景包生成失败：${generated}`);
  }
  for (const packageFile of Object.values(PACKAGE_FILES)) {
    fs.copyFileSync(generated, packageFile);
  }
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

function cleanupTasks() {
  for (const taskId of Object.values(TASK_IDS)) {
    const taskIds = listTaskIds();
    if (!taskIds.includes(taskId)) continue;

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
    for (const retainedTaskId of taskIds.filter((item) => item !== taskId)) {
      args.push("--retain-task-id", retainedTaskId);
    }
    runPython(args);
  }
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

async function findBaseline(
  page: Page,
  token: string,
  objectKey: string,
): Promise<KpiBaseline> {
  const query = new URLSearchParams({ page: "1", page_size: "200" });
  const response = await page.request.get(`${apiBase}/api/v7/kpi/baselines?${query}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (response.status() !== 200) {
    throw new Error(`读取基线失败 HTTP ${response.status()}：${await response.text()}`);
  }
  const payload = (await response.json()) as KpiBaselinePage;
  const baseline = payload.items.find(
    (item) => item.object_key === objectKey && item.metric_id === "cpu_max_usage",
  );
  if (!baseline) throw new Error(`未找到基线：${objectKey}/cpu_max_usage`);
  return baseline;
}

async function assertTaskDetailEntry(page: Page, taskId: string) {
  await page.goto(`/tasks/${taskId}`);
  const entry = page.getByTestId("task-kpi-entry");
  await expect(entry).toBeVisible({ timeout: 30_000 });
  await expect(entry).toContainText("全部指标 75");
  await expect(entry).toContainText(`需要处理 ${NEEDS_ATTENTION_COUNT}`);
}

function readCpuResult(taskId: string, objectKey: string): CpuResultSnapshot {
  const kpiRoot = path.join(harness.output, taskId, "kpi");
  const current = readJson<CurrentPublication>(path.join(kpiRoot, "current.json"));
  const generationDir = path.join(kpiRoot, current.generation_dir);
  const result = readJson<ResultRoot>(path.join(generationDir, "result.json"));
  for (const shard of result.result_shards) {
    const shardPath = path.join(generationDir, shard.path);
    const payload = readJson<{ rows: Array<Record<string, any>> }>(shardPath);
    const row = payload.rows.find(
      (item) =>
        item.object?.object_key === objectKey &&
        item.metric?.metric_id === "cpu_max_usage",
    );
    if (!row) continue;
    return {
      status: String(row.status),
      status_detail: String(row.status_detail),
      status_reason:
        row.status_reason === null || row.status_reason === undefined
          ? null
          : String(row.status_reason),
      baseline: {
        status: String(row.baseline.status),
        value_percent:
          row.baseline.value_percent === null || row.baseline.value_percent === undefined
            ? null
            : Number(row.baseline.value_percent),
      },
      today: {
        value:
          row.today.value === null || row.today.value === undefined
            ? null
            : Number(row.today.value),
      },
    };
  }
  throw new Error(`未找到结果行：${taskId} ${objectKey}/cpu_max_usage`);
}

function resultRow(page: Page, objectKey: string) {
  return page
    .getByTestId("kpi-v7-result-row")
    .filter({ hasText: objectKey })
    .filter({ hasText: "cpu_max_usage" });
}

async function editBaseline(
  page: Page,
  objectKey: string,
  value: number | null,
  reason: string,
) {
  await page.goto("/baselines");
  await expect(page.getByRole("heading", { name: "基线管理" })).toBeVisible();
  const search = page.getByLabel("搜索基线");
  await search.fill(objectKey);
  await search.press("Enter");

  const row = page
    .getByRole("row")
    .filter({ hasText: objectKey })
    .filter({ hasText: "cpu_max_usage" });
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: "编辑基线值" }).click();

  const drawer = page.locator('div[role="dialog"][aria-modal="true"]');
  await expect(drawer).toBeVisible();
  if (value === null) {
    await drawer.getByRole("checkbox", { name: /清空基线值/ }).check();
  } else {
    const valueInput = drawer.getByRole("spinbutton", { name: "基线值" });
    await valueInput.clear();
    await valueInput.fill(String(value));
  }
  await drawer.getByRole("textbox", { name: "变更原因" }).fill(reason);
  await drawer.getByRole("button", { name: "保存基线值" }).click();
  await expect(page.getByText("基线已保存，只影响后续巡检")).toBeVisible();
  await expect(drawer).toBeHidden();

  await expect(row).toHaveCount(1);
  if (value === null) {
    await expect(row).toContainText("无基线");
  } else {
    await expect(row).toContainText("已配置");
    await expect(row).toContainText(`${value}%`);
  }
}

test.describe("KPI v7 基线冻结", () => {
  test.beforeAll(() => {
    if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
    const harnessPath = path.join(v7RunRoot, "harness.json");
    if (!fs.existsSync(harnessPath)) throw new Error(`缺少 v7 harness：${harnessPath}`);
    harness = readJson<Harness>(harnessPath);
    apiBase = `http://127.0.0.1:${harness.port}`;
    buildPackages();

    runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      PACKAGE_FILES.a,
    ]);
  });

  test("任务 A 冻结基线，编辑与清空只影响任务 B", async ({ page }) => {
    test.setTimeout(300_000);

    await login(page, "e2e-admin", "e2e-admin-123");
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();

    await uploadPackage(page, PACKAGE_FILES.a, TASK_IDS.a);
    await waitForTaskCompleted(page, token as string, TASK_IDS.a);
    await assertTaskDetailEntry(page, TASK_IDS.a);

    const taskABefore = {
      high: readCpuResult(TASK_IDS.a, "default/pod-cpu-high"),
      normal: readCpuResult(TASK_IDS.a, "default/pod-cpu-normal"),
    };
    expect(taskABefore.high).toMatchObject({
      status: "attention",
      status_reason: "cpu_above_baseline",
      baseline: { status: "configured", value_percent: 80 },
      today: { value: 92.5 },
    });
    expect(taskABefore.normal).toMatchObject({
      status: "normal",
      baseline: { status: "configured", value_percent: 80 },
      today: { value: 75 },
    });

    await editBaseline(
      page,
      "default/pod-cpu-normal",
      65,
      "收紧 CPU 正常范围，验证后续任务使用新基线",
    );
    const editedBaseline = await findBaseline(
      page,
      token as string,
      "default/pod-cpu-normal",
    );
    expect(editedBaseline).toMatchObject({
      baseline_value: 65,
      state: "active",
      revision: 2,
      last_edited_by: "e2e-admin",
    });

    await editBaseline(
      page,
      "default/pod-cpu-high",
      null,
      "清空超限对象基线，验证后续任务不误判",
    );
    const clearedBaseline = await findBaseline(
      page,
      token as string,
      "default/pod-cpu-high",
    );
    expect(clearedBaseline).toMatchObject({
      baseline_value: null,
      state: "no_baseline",
      revision: 2,
      last_edited_by: "e2e-admin",
    });

    await uploadPackage(page, PACKAGE_FILES.b, TASK_IDS.b);
    await waitForTaskCompleted(page, token as string, TASK_IDS.b);
    await assertTaskDetailEntry(page, TASK_IDS.b);

    await page.goto(`/tasks/${TASK_IDS.b}`);
    await page.getByTestId("task-kpi-entry").getByRole("button", { name: "查看 KPI 巡检结果" }).click();
    await expect(page).toHaveURL(new RegExp(`/tasks/${TASK_IDS.b}/kpi$`));
    const tablist = page.getByRole("tablist", { name: "KPI 结果视图" });
    await expect(tablist).toBeVisible();
    await tablist.getByRole("tab", { name: /全部指标 75/ }).click();

    const bHighRow = resultRow(page, "default/pod-cpu-high");
    await expect(bHighRow).toHaveCount(1);
    await expect(bHighRow).toContainText("暂无基线");
    await expect(bHighRow).toContainText("未配置冻结基线，暂不判定");

    const bNormalRow = resultRow(page, "default/pod-cpu-normal");
    await expect(bNormalRow).toHaveCount(1);
    await expect(bNormalRow).toContainText("需处理");
    await expect(bNormalRow).toContainText("基线 65%");

    expect(readCpuResult(TASK_IDS.b, "default/pod-cpu-high")).toMatchObject({
      status: "no_baseline",
      status_reason: "no_baseline",
      baseline: { status: "missing", value_percent: null },
      today: { value: 92.5 },
    });
    expect(readCpuResult(TASK_IDS.b, "default/pod-cpu-normal")).toMatchObject({
      status: "attention",
      status_reason: "cpu_above_baseline",
      baseline: { status: "configured", value_percent: 65 },
      today: { value: 75 },
    });

    const taskAAfter = {
      high: readCpuResult(TASK_IDS.a, "default/pod-cpu-high"),
      normal: readCpuResult(TASK_IDS.a, "default/pod-cpu-normal"),
    };
    expect(taskAAfter).toEqual(taskABefore);
  });

  test.afterAll(() => {
    if (!harness) return;
    cleanupTasks();
  });
});
