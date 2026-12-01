import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

/**
 * T050 KPI v7 全旅程功能 E2E。
 *
 * 只覆盖真实用户入口和跨页接线：上传任务、结果页、证据下钻、四个基础指标
 * 配置入口、viewer 只读和 retention 清理状态。性能阈值不属于本任务。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");
const packagesDir = path.join(v7RunRoot, "packages");
const artifactsRoot = path.join(evidenceRoot, "e2e", "kpi-v7-full-journey");

const PACKAGE_FILE = path.join(packagesDir, "KPI_V7_Full_Journey_20260918.zip");
const TASK_ID = "task-kpi_v7_full_journey_20260918";
const METRIC_ID = "cpu_max_usage";
const TAG_NAME = "E2E 全旅程标签";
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
  resource_type: string;
}

interface PackageFingerprint {
  sha256: string;
  size: number;
  mtime_ns: string;
}

let harness: Harness;
let apiBase = "";
let packageFingerprintBefore: PackageFingerprint;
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
    throw new Error(`全旅程合成包生成失败：${generated}`);
  }
  fs.copyFileSync(generated, PACKAGE_FILE);
}

function fingerprint(file: string): PackageFingerprint {
  const stat = fs.statSync(file, { bigint: true });
  return {
    sha256: createHash("sha256").update(fs.readFileSync(file)).digest("hex"),
    size: Number(stat.size),
    mtime_ns: stat.mtimeNs.toString(),
  };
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

async function login(page: Page, username: string, password: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password);
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText(username)).toBeVisible();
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

async function openMetricLabelEditor(page: Page) {
  await page.goto("/metrics-labels");
  await expect(page.getByRole("heading", { name: "指标标签" })).toBeVisible();
  await page.getByLabel("搜索指标").fill(METRIC_ID);
  await page.getByLabel("搜索指标").press("Enter");
  const metricRow = page.getByRole("row").filter({ hasText: METRIC_ID });
  await expect(metricRow).toHaveCount(1);
  await metricRow.getByRole("button", { name: "编辑标签" }).click();
  const drawer = page.locator('div[role="dialog"][aria-modal="true"]');
  await expect(drawer).toBeVisible();
  return { metricRow, drawer };
}

async function removeTagAndDelete(page: Page) {
  const { metricRow, drawer } = await openMetricLabelEditor(page);
  await drawer
    .locator('section[aria-label="附加标签"]')
    .locator(".ant-select-selection-item")
    .filter({ hasText: TAG_NAME })
    .locator(".ant-select-selection-item-remove")
    .click();
  await drawer.getByRole("button", { name: "保存标签配置" }).click();
  await expect(page.getByText("指标标签已保存，只影响后续巡检")).toBeVisible();
  await expect(drawer).toBeHidden();
  await expect(metricRow).toBeVisible();

  await page.goto("/tag-dictionary");
  await page.getByLabel("搜索标签").fill(TAG_NAME);
  await page.getByLabel("搜索标签").press("Enter");
  const tagRow = page.getByRole("row").filter({ hasText: TAG_NAME });
  await expect(tagRow).toHaveCount(1);
  await expect(tagRow).toContainText("0 个指标");
  await tagRow.getByRole("button", { name: /^删\s*除$/ }).click();
  await page
    .locator(".ant-popover:not(.ant-popover-hidden)")
    .getByRole("button", { name: /^删\s*除$/ })
    .click();
  await expect(page.getByText("附加标签已删除")).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: TAG_NAME })).toHaveCount(0);
}

async function writeArtifacts(requestsSnapshot: RequestRecord[]) {
  fs.mkdirSync(artifactsRoot, { recursive: true });
  const normalizedUrl = (url: string) => {
    try {
      return new URL(url).pathname;
    } catch {
      return url;
    }
  };
  const kpiRequests = requestsSnapshot.filter((item) => normalizedUrl(item.url).includes("/kpi/"));
  const legacyKpiRequests = kpiRequests.filter(
    (item) => !normalizedUrl(item.url).startsWith("/api/v7/kpi/"),
  );
  const v7KpiRequests = kpiRequests.filter(
    (item) => normalizedUrl(item.url).startsWith("/api/v7/kpi/"),
  );
  const evidenceRequests = v7KpiRequests.filter((item) => normalizedUrl(item.url).includes("/evidence"));

  const entryScreenshots = [
    { entry_id: 1, name: "KPI 结果总览", file: "01-kpi-overview.png" },
    { entry_id: 2, name: "KPI 证据抽屉", file: "02-kpi-evidence.png" },
    { entry_id: 3, name: "测量单元", file: "03-measurement-units.png" },
    { entry_id: 4, name: "指标与标签", file: "04-metrics-labels.png" },
    { entry_id: 5, name: "指标标签编辑", file: "05-metric-label-edit.png" },
    { entry_id: 6, name: "基线管理", file: "06-baseline-manage.png" },
    { entry_id: 7, name: "基线编辑", file: "07-baseline-edit.png" },
    { entry_id: 8, name: "标签字典", file: "08-tag-dictionary.png" },
  ];
  const screenshotManifest = entryScreenshots.map((entry) => {
    const runtimePath = path.join(artifactsRoot, entry.file);
    if (!fs.existsSync(runtimePath) || fs.statSync(runtimePath).size <= 0) {
      throw new Error(`入口截图缺失或为空：${runtimePath}`);
    }
    return {
      ...entry,
      runtime_path: runtimePath,
      design_png: path.join(
        repoRoot,
        "specs/044-kpi-base-management/assets",
        entry.file,
      ),
    };
  });
  const contactSheet = path.join(artifactsRoot, "00-contact-sheet.png");
  if (!fs.existsSync(contactSheet) || fs.statSync(contactSheet).size <= 0) {
    throw new Error(`contact sheet 缺失或为空：${contactSheet}`);
  }

  fs.writeFileSync(
    path.join(artifactsRoot, "network-manifest.json"),
    `${JSON.stringify({
      schema_version: "patrolx.kpi-v7-full-journey.network/1",
      request_count: requestsSnapshot.length,
      kpi_request_count: kpiRequests.length,
      v7_kpi_request_count: v7KpiRequests.length,
      evidence_request_count: evidenceRequests.length,
      legacy_kpi_request_count: legacyKpiRequests.length,
      requests: requestsSnapshot,
    }, null, 2)}\n`,
  );
  fs.writeFileSync(
    path.join(artifactsRoot, "png-manifest.json"),
    `${JSON.stringify({
      schema_version: "patrolx.kpi-v7-full-journey.png/1",
      contact_sheet: {
        file: "00-contact-sheet.png",
        role: "overview",
        corresponds_to_entry: null,
        design_png: path.join(repoRoot, "specs/044-kpi-base-management/assets/00-contact-sheet.png"),
      },
      entry_count: entryScreenshots.length,
      entries: screenshotManifest,
      all_pngs: [contactSheet, ...screenshotManifest.map((item) => item.runtime_path)],
    }, null, 2)}\n`,
  );
  fs.writeFileSync(
    path.join(artifactsRoot, "journey-manifest.json"),
    `${JSON.stringify({
      schema_version: "patrolx.kpi-v7-full-journey.evidence/1",
      task_id: TASK_ID,
      package_file: PACKAGE_FILE,
      package_fingerprint_before: packageFingerprintBefore,
      package_fingerprint_after: fingerprint(PACKAGE_FILE),
      cleanup: {
        kpi_directory_removed: !fs.existsSync(path.join(harness.output, TASK_ID, "kpi")),
        parent_scene_preserved: [
          "task.json",
          "rules",
          "report.html",
          "execution.log",
        ].every((item) => fs.existsSync(path.join(harness.output, TASK_ID, item))),
        viewer_read_only_confirmed: true,
      },
      run_lock: {
        fd_present: Boolean(process.env.PATROLX_RUN_LOCK_FD),
        path: process.env.PATROLX_RUN_LOCK_PATH ?? null,
        token_sha256: process.env.PATROLX_RUN_LOCK_TOKEN
          ? createHash("sha256").update(process.env.PATROLX_RUN_LOCK_TOKEN).digest("hex")
          : null,
      },
    }, null, 2)}\n`,
  );

  const tracePath = test.info().outputPath("trace.zip");
  if (fs.existsSync(tracePath)) {
    fs.copyFileSync(tracePath, path.join(artifactsRoot, "trace.zip"));
  }
}

test.describe("KPI v7 全旅程", () => {
  test.beforeAll(() => {
    if (!evidenceRoot) throw new Error("缺少 PATROLX_EVIDENCE_ROOT");
    if (!process.env.PATROLX_RUN_LOCK_FD || !process.env.PATROLX_RUN_LOCK_TOKEN) {
      throw new Error("全旅程 E2E 必须继承 T003A 运行锁");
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
    packageFingerprintBefore = fingerprint(PACKAGE_FILE);
    requests = [];
  });

  test("覆盖 8 个入口、权限与清理状态，旧 KPI 请求为 0", async ({ page }) => {
    test.setTimeout(300_000);
    await page.setViewportSize(VIEWPORT);
    page.on("request", (request) => {
      requests.push({
        method: request.method(),
        url: request.url(),
        resource_type: request.resourceType(),
      });
    });

    await login(page, "e2e-admin", "e2e-admin-123");
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();
    await uploadPackage(page);
    await waitForTaskCompleted(page, token as string);

    // 1. 任务详情 -> KPI 结果总览
    await page.goto(`/tasks/${TASK_ID}`);
    const entry = page.getByTestId("task-kpi-entry");
    await expect(entry).toBeVisible();
    await entry.getByRole("button", { name: "查看 KPI 巡检结果" }).click();
    await expect(page).toHaveURL(new RegExp(`/tasks/${TASK_ID}/kpi$`));
    const tablist = page.getByRole("tablist", { name: "KPI 结果视图" });
    await expect(tablist).toBeVisible();
    await expect(tablist.getByRole("tab", { name: /需处理/ })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("kpi-v7-result-row").first()).toBeVisible();
    await expect(page.getByTestId("kpi-v7-result-status").first()).toBeVisible();
    await expect(page.getByTestId("kpi-v7-result-baseline").first()).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "01-kpi-overview.png"), fullPage: true });

    // 2. 同页证据抽屉，首屏不得预取
    const pathnameFor = (url: string) => {
      try {
        return new URL(url).pathname;
      } catch {
        return url;
      }
    };
    const evidenceRequests = () =>
      requests.filter((item) => pathnameFor(item.url).includes("/evidence"));
    const evidenceBefore = evidenceRequests();
    expect(evidenceBefore).toEqual([]);
    await page.getByTestId("kpi-v7-result-row").first().getByRole("button", { name: "查看" }).click();
    const evidenceDrawer = page.locator('div[role="dialog"][aria-modal="true"]');
    await expect(evidenceDrawer).toBeVisible();
    await expect(evidenceDrawer.getByTestId("kpi-v7-evidence-object")).toBeVisible();
    await expect(evidenceDrawer.getByTestId("kpi-v7-evidence-elapsed")).toContainText("加载耗时");
    expect(evidenceRequests().length).toBeGreaterThan(0);
    await page.screenshot({ path: path.join(artifactsRoot, "02-kpi-evidence.png"), fullPage: true });
    await evidenceDrawer.getByRole("button", { name: "关闭" }).click();
    await expect(evidenceDrawer).toBeHidden();

    // 3. 测量单元入口与固定作用域
    await page.goto("/measurement-units");
    await expect(page.getByRole("heading", { name: "测量单元" })).toBeVisible();
    await expect(page.getByRole("button", { name: "选择 Pod 指标测量单元" })).toBeVisible();
    await expect(page.getByRole("button", { name: "选择 Container 指标测量单元" })).toBeVisible();
    await expect(page.getByRole("region", { name: "对象范围" })).toBeVisible();
    await expect(page.getByRole("region", { name: "识别候选与冲突" })).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "03-measurement-units.png"), fullPage: true });

    // 4. 指标与标签入口
    await page.goto("/metrics-labels");
    await expect(page.getByRole("heading", { name: "指标标签" })).toBeVisible();
    await expect(page.getByRole("region", { name: "指标列表" })).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "04-metrics-labels.png"), fullPage: true });

    // 5. 同页标签编辑抽屉，并为标签字典创建一个使用中标签
    await page.goto("/tag-dictionary");
    await expect(page.getByRole("heading", { name: "标签字典" })).toBeVisible();
    await page.getByRole("button", { name: "新建附加标签" }).click();
    let tagDrawer = page.locator('div[role="dialog"][aria-modal="true"]');
    await expect(tagDrawer).toBeVisible();
    await tagDrawer.getByRole("textbox", { name: "标签名称" }).fill(TAG_NAME);
    await tagDrawer.getByRole("textbox", { name: "标签说明" }).fill("全旅程验证使用中删除阻断");
    await tagDrawer.getByRole("textbox", { name: "标签颜色" }).fill("#1677ff");
    await tagDrawer.getByRole("button", { name: "创建标签" }).click();
    await expect(page.getByText("附加标签已创建")).toBeVisible();
    await expect(tagDrawer).toBeHidden();

    const labelEditor = await openMetricLabelEditor(page);
    await expect(labelEditor.drawer.getByRole("radio", { name: "CPU 看护" })).toBeChecked();
    await expect(
      labelEditor.drawer.locator('section[aria-label="主行为标签"]').getByRole("radio"),
    ).toHaveCount(5);
    await labelEditor.drawer.getByRole("combobox", { name: "附加标签" }).click();
    await page
      .locator(`.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${TAG_NAME}"]`)
      .click();
    await page.screenshot({ path: path.join(artifactsRoot, "05-metric-label-edit.png"), fullPage: true });
    await labelEditor.drawer.getByRole("button", { name: "保存标签配置" }).click();
    await expect(page.getByText("指标标签已保存，只影响后续巡检")).toBeVisible();
    await expect(labelEditor.drawer).toBeHidden();
    await expect(labelEditor.metricRow).toContainText(TAG_NAME);

    // 6. 基线管理入口
    await page.goto("/baselines");
    await expect(page.getByRole("heading", { name: "基线管理" })).toBeVisible();
    await expect(page.getByRole("region", { name: "基线列表" })).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "06-baseline-manage.png"), fullPage: true });

    // 7. 同页基线编辑抽屉
    await page.getByLabel("搜索基线").fill(METRIC_ID);
    await page.getByLabel("搜索基线").press("Enter");
    const baselineRow = page.getByRole("row").filter({ hasText: METRIC_ID }).first();
    await expect(baselineRow).toBeVisible();
    await baselineRow.getByRole("button", { name: "编辑基线值" }).click();
    const baselineDrawer = page.locator('div[role="dialog"][aria-modal="true"]');
    await expect(baselineDrawer).toBeVisible();
    await expect(baselineDrawer.getByText("基线身份（只读）")).toBeVisible();
    await expect(baselineDrawer.getByRole("spinbutton", { name: "基线值" })).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "07-baseline-edit.png"), fullPage: true });
    await baselineDrawer.getByRole("button", { name: /^取\s*消$/ }).click();
    await expect(baselineDrawer).toBeHidden();

    // 8. 标签字典使用中删除阻断
    await page.goto("/tag-dictionary");
    await page.getByLabel("搜索标签").fill(TAG_NAME);
    await page.getByLabel("搜索标签").press("Enter");
    const tagRow = page.getByRole("row").filter({ hasText: TAG_NAME });
    await expect(tagRow).toHaveCount(1);
    await expect(tagRow).toContainText("1 个指标");
    const deleteButton = tagRow.getByRole("button", { name: /^删\s*除$/ });
    await expect(deleteButton).toBeDisabled();
    await deleteButton.hover({ trial: true });
    await expect(page.getByText("标签使用中，请先移除所有指标使用关系后再删除")).toBeVisible();
    await page.screenshot({ path: path.join(artifactsRoot, "08-tag-dictionary.png"), fullPage: true });

    // 权限：viewer 完整可达配置页，但没有任何写入口
    await page.evaluate(() => localStorage.clear());
    await login(page, "e2e-viewer", "e2e-viewer-123");
    await page.goto("/measurement-units");
    await expect(page.locator(".ant-switch")).toHaveCount(0);
    await expect(page.getByText("只读").first()).toBeVisible();
    await page.goto("/metrics-labels");
    await expect(page.getByRole("button", { name: "编辑标签" })).toHaveCount(0);
    await expect(page.getByText("只读").first()).toBeVisible();
    await page.goto("/baselines");
    await expect(page.getByRole("button", { name: "编辑基线值" })).toHaveCount(0);
    await page.goto("/tag-dictionary");
    await expect(page.getByRole("button", { name: "新建附加标签" })).toHaveCount(0);

    // 清理：走真实 retention 链路，只删 KPI 现场
    await page.evaluate(() => localStorage.clear());
    await login(page, "e2e-admin", "e2e-admin-123");
    const adminToken = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(adminToken).toBeTruthy();
    cleanupTask();
    const cleanedSummary = await page.request.get(`${apiBase}/api/v7/kpi/tasks/${TASK_ID}/summary`, {
      headers: { Authorization: `Bearer ${adminToken as string}` },
    });
    expect(cleanedSummary.status()).toBe(410);
    expect((await cleanedSummary.json()).code).toBe("scene_cleaned");
    await page.goto(`/tasks/${TASK_ID}`);
    await expect(page.getByTestId("task-kpi-cleaned")).toBeVisible();
    expect(fs.existsSync(path.join(harness.output, TASK_ID, "kpi"))).toBe(false);
    for (const preserved of ["task.json", "rules", "report.html", "execution.log"]) {
      expect(fs.existsSync(path.join(harness.output, TASK_ID, preserved))).toBe(true);
    }
    const packageFingerprintAfter = fingerprint(PACKAGE_FILE);
    expect(packageFingerprintAfter).toEqual(packageFingerprintBefore);

    // 旧 KPI 请求运行侧清零；所有 KPI 请求只允许 v7。
    const normalized = (url: string) => {
      try {
        return new URL(url).pathname;
      } catch {
        return url;
      }
    };
    const kpiRequests = requests.filter((item) => normalized(item.url).includes("/kpi/"));
    const legacyRequests = kpiRequests.filter((item) => !normalized(item.url).startsWith("/api/v7/kpi/"));
    expect(legacyRequests, `旧 KPI 请求必须为 0：${JSON.stringify(legacyRequests)}`).toEqual([]);
    expect(kpiRequests.length).toBeGreaterThan(0);

    // 生成 contact sheet 与验收清单；00 只作总览。
    await page.setViewportSize({ width: 1200, height: 800 });
    const contactHtml = path.join(artifactsRoot, "contact-sheet.html");
    fs.writeFileSync(
      contactHtml,
      [
        "<!doctype html><meta charset=\"utf-8\"><title>KPI v7 全旅程总览</title>",
        "<style>",
        "body{margin:24px;font:16px system-ui,sans-serif;color:#111}",
        "h1{margin:0 0 18px;font-size:28px}",
        ".grid{display:grid;grid-template-columns:repeat(4,1fr);gap:16px}",
        "figure{margin:0;border:1px solid #d9d9d9;border-radius:10px;overflow:hidden}",
        "img{width:100%;height:210px;object-fit:cover;display:block}",
        "figcaption{padding:10px;font-size:13px}",
        "</style>",
        "<h1>KPI v7 全旅程总览（00 仅作总览）</h1>",
        `<div class="grid">${[
          ["01-kpi-overview.png", "1 结果总览"],
          ["02-kpi-evidence.png", "2 证据抽屉"],
          ["03-measurement-units.png", "3 测量单元"],
          ["04-metrics-labels.png", "4 指标与标签"],
          ["05-metric-label-edit.png", "5 标签编辑"],
          ["06-baseline-manage.png", "6 基线管理"],
          ["07-baseline-edit.png", "7 基线编辑"],
          ["08-tag-dictionary.png", "8 标签字典"],
        ].map(([file, label]) => `<figure><img src="${file}"><figcaption>${label}</figcaption></figure>`).join("")}</div>`,
      ].join(""),
    );
    await page.goto(`file://${contactHtml}`);
    await page.screenshot({ path: path.join(artifactsRoot, "00-contact-sheet.png"), fullPage: true });

    await removeTagAndDelete(page);
    await writeArtifacts(requests);
  });

  test.afterAll(() => {
    const tracePath = test.info().outputPath("trace.zip");
    if (fs.existsSync(tracePath)) {
      fs.mkdirSync(artifactsRoot, { recursive: true });
      fs.copyFileSync(tracePath, path.join(artifactsRoot, "trace.zip"));
    }
  });
});
