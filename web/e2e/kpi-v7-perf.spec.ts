import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

/**
 * T052 KPI v7 前端性能门禁。
 *
 * 只覆盖首屏、证据下钻耗时和首屏证据读取边界；上传与任务等待不计入阈值。
 * 1 次 warmup 用于预热浏览器/服务端链路，5 次正式样本取最大值作为 P95 等价值。
 */

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const venvPython = path.join(repoRoot, ".venv", "bin", "python");
const evidenceRoot = process.env.PATROLX_EVIDENCE_ROOT ?? "";
const backendEvidenceRoot = process.env.PATROLX_PERF_BACKEND_EVIDENCE_ROOT ?? "";
const perfRoot = path.join(evidenceRoot, "perf", "kpi-v7");
const packagesDir = path.join(perfRoot, "packages");
const artifactsRoot = path.join(perfRoot, "artifacts");
const harnessPath = path.join(backendEvidenceRoot, "e2e", "v7", "harness.json");

const FIRST_SCREEN_THRESHOLD_MS = 2_000;
const EVIDENCE_THRESHOLD_MS = 3_000;
const MEASURED_COUNT = 5;
const VIEWPORT = { width: 1440, height: 900 };

interface Harness {
  port: number;
  database: string;
  uploads: string;
  output: string;
}

interface PerfSample {
  id: string;
  measured: boolean;
}

interface RequestRecord {
  method: string;
  url: string;
  resource_type: string;
}

interface Measurement {
  sample_id: string;
  task_id: string;
  first_screen_ms: number;
  evidence_ms: number;
  first_screen_evidence_requests: number;
  evidence_request_count: number;
}

const SAMPLES: PerfSample[] = [
  { id: "warmup", measured: false },
  ...Array.from({ length: MEASURED_COUNT }, (_, index) => ({
    id: `sample-${String(index + 1).padStart(2, "0")}`,
    measured: true,
  })),
];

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

function buildPackage(sample: PerfSample): string {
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
    throw new Error(`性能夹具包生成失败：${generated}`);
  }
  const packageFile = path.join(packagesDir, `KPI_V7_Perf_20260918_${sample.id}.zip`);
  fs.copyFileSync(generated, packageFile);
  return packageFile;
}

function taskIdFor(sample: PerfSample): string {
  return `task-kpi_v7_perf_20260918_${sample.id.replace(/-/g, "_")}`;
}

function pathnameFor(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

function evidenceRequests(records: RequestRecord[]): RequestRecord[] {
  return records.filter((item) => pathnameFor(item.url).includes("/evidence"));
}

function waitForTaskCompleted(page: Page, token: string, apiBase: string, taskId: string) {
  const deadline = Date.now() + 180_000;
  let lastStatus = "";
  return async function poll(): Promise<void> {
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
        throw new Error(`任务失败：${taskId}\n${logTail}`);
      }
      await page.waitForTimeout(100);
    }
    throw new Error(`等待任务完成超时：${taskId}，最后状态 ${lastStatus}`);
  };
}

async function login(page: Page, username: string, password: string) {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password);
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText(username)).toBeVisible();
}

async function uploadPackage(page: Page, sample: PerfSample) {
  const packageFile = buildPackage(sample);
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
      .locator(`.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${option}"]`)
      .click();
  }
  await page.getByRole("button", { name: /提交巡检/ }).click();
  await page.waitForURL(new RegExp(`/tasks/${taskIdFor(sample)}(?:\\?|$)`), { timeout: 60_000 });
}

test.describe("KPI v7 前端性能门禁", () => {
  let harness: Harness;
  let apiBase = "";

  test.beforeAll(() => {
    if (process.env.PATROLX_RUN_PERF !== "1") {
      throw new Error("前端性能门禁必须通过 PATROLX_RUN_PERF=1 build.py perf-web 运行");
    }
    if (!process.env.PATROLX_RUN_LOCK_FD || !process.env.PATROLX_RUN_LOCK_TOKEN) {
      throw new Error("前端性能门禁未继承 T003A 运行锁");
    }
    if (!evidenceRoot || !backendEvidenceRoot) {
      throw new Error("前端性能门禁缺少 PATROLX_EVIDENCE_ROOT");
    }
    if (!fs.existsSync(harnessPath)) {
      throw new Error(`缺少性能后端 harness：${harnessPath}`);
    }
    harness = readJson<Harness>(harnessPath);
    apiBase = `http://127.0.0.1:${harness.port}`;
    runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      buildPackage(SAMPLES[0]),
    ]);
    fs.rmSync(artifactsRoot, { recursive: true, force: true });
    fs.mkdirSync(artifactsRoot, { recursive: true });
  });

  test("1 次 warmup + 5 次测量满足首屏与证据门禁", async ({ browser }) => {
    test.setTimeout(300_000);
    const measurements: Measurement[] = [];

    for (const sample of SAMPLES) {
      const context = await browser.newContext({ viewport: VIEWPORT });
      const page = await context.newPage();
      try {
        await login(page, "e2e-admin", "e2e-admin-123");
        await uploadPackage(page, sample);
        const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
        expect(token).toBeTruthy();
        await waitForTaskCompleted(page, String(token), apiBase, taskIdFor(sample))();

        const requests: RequestRecord[] = [];
        page.on("request", (request) => {
          requests.push({
            method: request.method(),
            url: request.url(),
            resource_type: request.resourceType(),
          });
        });

        const firstScreenStartedAt = Date.now();
        await page.goto(`/tasks/${taskIdFor(sample)}/kpi`);
        const tablist = page.getByRole("tablist", { name: "KPI 结果视图" });
        await expect(tablist).toBeVisible();
        await expect(page.getByTestId("kpi-v7-result-row").first()).toBeVisible();
        const firstScreenMs = Date.now() - firstScreenStartedAt;
        const firstScreenEvidenceRequests = evidenceRequests(requests);
        expect(firstScreenEvidenceRequests).toEqual([]);

        const evidenceStartedAt = Date.now();
        await page.getByTestId("kpi-v7-result-row").first().getByRole("button", { name: "查看" }).click();
        const evidenceDrawer = page.locator('div[role="dialog"][aria-modal="true"]');
        await expect(evidenceDrawer).toBeVisible();
        await expect(evidenceDrawer.getByTestId("kpi-v7-evidence-object")).toBeVisible();
        const evidenceMs = Date.now() - evidenceStartedAt;
        const evidenceRequestCount = evidenceRequests(requests).length;
        expect(evidenceRequestCount).toBeGreaterThan(0);

        measurements.push({
          sample_id: sample.id,
          task_id: taskIdFor(sample),
          first_screen_ms: firstScreenMs,
          evidence_ms: evidenceMs,
          first_screen_evidence_requests: firstScreenEvidenceRequests.length,
          evidence_request_count: evidenceRequestCount,
        });
      } finally {
        await context.close();
      }
    }

    const measured = measurements.filter((item) => !item.sample_id.startsWith("warmup"));
    expect(measured).toHaveLength(MEASURED_COUNT);
    const maxFirstScreenMs = Math.max(...measured.map((item) => item.first_screen_ms));
    const maxEvidenceMs = Math.max(...measured.map((item) => item.evidence_ms));
    expect(maxFirstScreenMs).toBeLessThanOrEqual(FIRST_SCREEN_THRESHOLD_MS);
    expect(maxEvidenceMs).toBeLessThanOrEqual(EVIDENCE_THRESHOLD_MS);

    const token = process.env.PATROLX_RUN_LOCK_TOKEN;
    fs.writeFileSync(
      path.join(artifactsRoot, "perf-report.json"),
      `${JSON.stringify(
        {
          schema_version: "patrolx.kpi-v7-frontend-perf.evidence/1",
          kind: "kpi_v7_frontend_perf",
          pass: true,
          warmup_count: 1,
          measured_count: MEASURED_COUNT,
          thresholds_ms: {
            first_screen: FIRST_SCREEN_THRESHOLD_MS,
            evidence: EVIDENCE_THRESHOLD_MS,
          },
          p95_equivalent_ms: {
            first_screen: maxFirstScreenMs,
            evidence: maxEvidenceMs,
          },
          method: "max_of_5_measured_samples",
          first_screen_read_boundary: {
            description: "首屏证据 API 请求必须为 0；证据请求只允许在抽屉打开后发生",
            required_zero: true,
            max_observed_first_screen_evidence_requests: Math.max(
              ...measured.map((item) => item.first_screen_evidence_requests),
            ),
          },
          samples: measurements,
          trace: {
            enabled: true,
            output_dir: path.join(perfRoot, "playwright", "test-results"),
          },
          run_lock: {
            fd_present: Boolean(process.env.PATROLX_RUN_LOCK_FD),
            path: process.env.PATROLX_RUN_LOCK_PATH ?? null,
            token_sha256: token ? createHash("sha256").update(token).digest("hex") : null,
          },
        },
        null,
        2,
      )}\n`,
      "utf8",
    );
  });
});
