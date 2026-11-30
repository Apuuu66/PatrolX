import { expect, test, type Page } from "@playwright/test";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  FIXTURE_MANIFEST_SCHEMA_VERSION,
  deriveEvidenceIds,
  deriveGenerationId,
  deriveResultIds,
  validateFixtureManifest,
  type ExpectedCounts,
  type FixtureManifestSnapshots,
  type PublicationSnapshot,
} from "./kpi-v7-fixture-manifest";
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

interface Harness {
  port: number;
  evidence_root: string;
  database: string;
  uploads: string;
  output: string;
}

interface PublicationBundle {
  taskId: string;
  packagePath: string;
  packageSha256: string;
  snapshot: PublicationSnapshot;
  kpiRoot: string;
  generationDir: string;
}

let harness: Harness;
let apiBase = "";

function readJson<T = Record<string, any>>(file: string): T {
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
  if (result.error) {
    throw result.error;
  }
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
    throw new Error(`生成 KPI v7 合成包失败：\n${generated.stderr}`);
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
  await selectByLabel("省份").click();
  await page
    .locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="江苏"]')
    .click();
  await selectByLabel("运营商").click();
  await page
    .locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="移动"]')
    .click();
  await selectByLabel("网元类型").click();
  await page
    .locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="UMF"]')
    .click();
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
    if (task.status === "completed") {
      return;
    }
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

function readPublication(taskId: string, packagePath: string): PublicationBundle {
  const kpiRoot = path.join(harness.output, taskId, "kpi");
  const current = readJson(path.join(kpiRoot, "current.json"));
  const generationId = deriveGenerationId(current);
  const generationDir = path.join(kpiRoot, String(current.generation_dir));
  const manifest = readJson(path.join(generationDir, "manifest.json"));
  const summary = readJson(path.join(generationDir, "summary.json"));
  const result = readJson(path.join(generationDir, "result.json"));
  const configSnapshot = readJson(path.join(generationDir, "config-snapshot.json"));
  const indexShards = (result.views.all.index_shards as Array<{ path: string }>).map((descriptor) =>
    readJson(path.join(generationDir, descriptor.path)),
  );

  const resultIds = deriveResultIds(result, indexShards);
  const evidenceIds = deriveEvidenceIds(manifest);
  for (const evidenceId of evidenceIds) {
    const evidencePath = path.join(generationDir, "evidence", `${evidenceId}.json`);
    if (!fs.existsSync(evidencePath)) {
      throw new Error(`证据文件缺失：${evidencePath}`);
    }
  }

  const counts = summary.counts;
  const expectedCounts: ExpectedCounts = {
    total: counts.all_metrics_total,
    needs_attention: counts.needs_attention_total,
    team_focus: counts.team_focus_total,
    no_baseline: counts.no_baseline_total,
    unjudgeable: counts.unjudgeable_total,
  };

  const baselineRevisions: Record<string, string> = {};
  const configEntityIds: Record<string, string> = {};
  for (const unit of configSnapshot.measurement_units as Array<Record<string, any>>) {
    configEntityIds[`measurement_unit:${String(unit.measurement_unit_id)}`] = "measurement_unit";
    for (const metric of (unit.metrics ?? []) as Array<Record<string, any>>) {
      configEntityIds[`metric:${String(metric.metric_definition_id)}`] = "metric";
    }
    for (const binding of (unit.bindings ?? []) as Array<Record<string, any>>) {
      configEntityIds[`binding:${String(binding.binding_id)}`] = "binding";
    }
    for (const baseline of (unit.baselines ?? []) as Array<Record<string, any>>) {
      baselineRevisions[String(baseline.baseline_id)] = String(baseline.revision);
    }
  }

  return {
    taskId,
    packagePath,
    packageSha256: sha256File(packagePath),
    snapshot: {
      taskId,
      generationId,
      resultIds,
      evidenceIds,
      damagedEvidenceIds: [],
      expectedCounts,
      baselineRevisions,
      configEntityIds,
    },
    kpiRoot,
    generationDir,
  };
}

async function assertPublishedApis(page: Page, token: string, bundle: PublicationBundle) {
  const { taskId, snapshot } = bundle;
  const summaryResponse = await apiGet(page, token, `/api/v7/kpi/tasks/${taskId}/summary`);
  expect(summaryResponse.status(), await summaryResponse.text()).toBe(200);
  const summary = (await summaryResponse.json()) as Record<string, any>;
  expect(summary.generation_id).toBe(snapshot.generationId);
  expect(summary.counts.all_metrics_total).toBe(snapshot.expectedCounts.total);
  expect(summary.counts.needs_attention_total).toBe(snapshot.expectedCounts.needs_attention);
  expect(summary.counts.team_focus_total).toBe(snapshot.expectedCounts.team_focus);
  expect(summary.counts.no_baseline_total).toBe(snapshot.expectedCounts.no_baseline);
  expect(summary.counts.unjudgeable_total).toBe(snapshot.expectedCounts.unjudgeable);

  const metricsResponse = await apiGet(
    page,
    token,
    `/api/v7/kpi/tasks/${taskId}/metrics?view=all&page_size=200`,
  );
  expect(metricsResponse.status(), await metricsResponse.text()).toBe(200);
  const metrics = (await metricsResponse.json()) as Record<string, any>;
  expect(metrics.total).toBe(snapshot.resultIds.length);
  expect(metrics.view_total).toBe(snapshot.resultIds.length);
  expect(metrics.items).toHaveLength(snapshot.resultIds.length);
}

async function assertTaskDetailEntry(page: Page, bundle: PublicationBundle) {
  await page.goto(`/tasks/${bundle.taskId}`);
  const entry = page.getByTestId("task-kpi-entry");
  await expect(entry).toBeVisible({ timeout: 30_000 });
  const text = await entry.innerText();
  expect(text).toContain(`全部指标 ${bundle.snapshot.expectedCounts.total}`);
  expect(text).toContain(`需要处理 ${bundle.snapshot.expectedCounts.needs_attention}`);
}

function findFirstEvidenceRow(bundle: PublicationBundle): { resultId: string; evidenceId: string } {
  const result = readJson(path.join(bundle.generationDir, "result.json"));
  for (const shard of result.result_shards as Array<{ path: string }>) {
    const payload = readJson(path.join(bundle.generationDir, shard.path));
    for (const row of payload.rows as Array<Record<string, any>>) {
      if (row.evidence?.available && typeof row.evidence.evidence_id === "string") {
        return { resultId: String(row.result_id), evidenceId: String(row.evidence.evidence_id) };
      }
    }
  }
  throw new Error(`任务 ${bundle.taskId} 没有可损坏的可用证据`);
}

test.describe("v7 真实上传 smoke", () => {
  test.beforeAll(() => {
    if (!evidenceRootEnv) {
      throw new Error("缺少 PATROLX_EVIDENCE_ROOT；v7 E2E 证据必须写入仓库外");
    }
    if (isWithin(evidenceRootEnv, repoRoot)) {
      throw new Error(`PATROLX_EVIDENCE_ROOT 必须位于仓库外：${evidenceRootEnv}`);
    }
    const harnessPath = path.join(evidenceRootEnv, "e2e", "v7", "harness.json");
    if (!fs.existsSync(harnessPath)) {
      throw new Error(`缺少 v7 harness：${harnessPath}`);
    }
    harness = readJson<Harness>(harnessPath);
    apiBase = `http://127.0.0.1:${harness.port}`;
    buildPackages();
  });

  test("上传 A/B/C 并从真实发布产物派生 fixture manifest", async ({ page }) => {
    test.setTimeout(300_000);

    const packages = {
      a: path.join(packagesDir, `${PACKAGE_BASENAME}_A.zip`),
      b: path.join(packagesDir, `${PACKAGE_BASENAME}_B.zip`),
      c: path.join(packagesDir, `${PACKAGE_BASENAME}_C.zip`),
    };
    const seed = runPython([
      path.join(webRoot, "e2e", "seed_kpi_v7_config.py"),
      "--database",
      harness.database,
      "--package",
      packages.a,
    ]);
    expect(seed.status, seed.stderr).toBe(0);

    await loginAdmin(page);
    const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
    expect(token).toBeTruthy();

    for (const key of ["a", "b", "c"] as const) {
      await uploadPackage(page, packages[key], TASK_IDS[key]);
      await waitForTaskCompleted(page, String(token), TASK_IDS[key]);
      const uploadedPackage = path.join(harness.uploads, TASK_IDS[key], path.basename(packages[key]));
      expect(fs.existsSync(uploadedPackage), `真实上传包未落盘：${uploadedPackage}`).toBe(true);
    }

    const bundleA = readPublication(TASK_IDS.a, packages.a);
    const bundleB = readPublication(TASK_IDS.b, packages.b);
    const bundleC = readPublication(TASK_IDS.c, packages.c);

    for (const bundle of [bundleA, bundleB, bundleC]) {
      await assertPublishedApis(page, String(token), bundle);
      await assertTaskDetailEntry(page, bundle);
    }

    // 只损坏 A 的一个 evidence 文件，验证真实证据 API fail-closed。
    const damaged = findFirstEvidenceRow(bundleA);
    const damagedPath = path.join(bundleA.generationDir, "evidence", `${damaged.evidenceId}.json`);
    fs.writeFileSync(damagedPath, JSON.stringify({ schema_version: "broken" }));
    bundleA.snapshot.damagedEvidenceIds = [damaged.evidenceId];

    const evidenceResponse = await apiGet(
      page,
      String(token),
      `/api/v7/kpi/tasks/${TASK_IDS.a}/metrics/${damaged.resultId}/evidence`,
    );
    expect(evidenceResponse.status()).toBe(424);
    const evidenceError = (await evidenceResponse.json()) as Record<string, any>;
    expect(evidenceError.code).toBe("kpi_evidence_unavailable");
    expect(["file_corrupt", "schema_invalid"]).toContain(evidenceError.detail?.reason);

    // 通过真实 retention 清理链路清理 C，验证 410 scene_cleaned 与前端 cleaned 提示。
    const cleaned = runPython([
      path.join(webRoot, "e2e", "clean_kpi_v7_scene.py"),
      "--database",
      harness.database,
      "--output",
      harness.output,
      "--uploads",
      harness.uploads,
      "--task-id",
      TASK_IDS.c,
      "--retain-task-id",
      TASK_IDS.a,
      "--retain-task-id",
      TASK_IDS.b,
    ]);
    expect(cleaned.status, cleaned.stderr).toBe(0);
    const cleanedJsonLine = cleaned.stdout.trim().split("\n").pop() ?? "";
    const cleanedPayload = JSON.parse(cleanedJsonLine) as Record<string, any>;
    expect(cleanedPayload.purged_tasks).toContain(TASK_IDS.c);

    const cleanedResponse = await apiGet(page, String(token), `/api/v7/kpi/tasks/${TASK_IDS.c}/summary`);
    expect(cleanedResponse.status()).toBe(410);
    const cleanedError = (await cleanedResponse.json()) as Record<string, any>;
    expect(cleanedError.code).toBe("scene_cleaned");

    await page.goto(`/tasks/${TASK_IDS.c}`);
    await expect(page.getByTestId("task-kpi-cleaned")).toBeVisible({ timeout: 30_000 });

    const snapshots: FixtureManifestSnapshots = {
      a: bundleA.snapshot,
      b: bundleB.snapshot,
      cleaned: bundleC.snapshot,
    };
    const manifest = {
      schema_version: FIXTURE_MANIFEST_SCHEMA_VERSION,
      evidence_root: harness.evidence_root,
      derivation: {
        result_ids: "result.json views.all.index_shards + result-index 分片 entries[].result_id",
        evidence_ids: "manifest.json files[].path=evidence/ev_*.json",
        baseline_revisions: "config-snapshot.json measurement_units[].baselines[].revision",
        config_entity_ids: "config-snapshot.json measurement_units/metrics/bindings",
      },
      tasks: {
        a: {
          task_id: TASK_IDS.a,
          package_file: bundleA.packagePath,
          package_sha256: bundleA.packageSha256,
          generation_id: bundleA.snapshot.generationId,
          result_ids: bundleA.snapshot.resultIds,
          evidence_ids: bundleA.snapshot.evidenceIds,
          damaged_evidence_ids: bundleA.snapshot.damagedEvidenceIds,
          expected_counts: bundleA.snapshot.expectedCounts,
          baseline_revisions: bundleA.snapshot.baselineRevisions,
          config_entity_ids: bundleA.snapshot.configEntityIds,
        },
        b: {
          task_id: TASK_IDS.b,
          package_file: bundleB.packagePath,
          package_sha256: bundleB.packageSha256,
          generation_id: bundleB.snapshot.generationId,
          result_ids: bundleB.snapshot.resultIds,
          evidence_ids: bundleB.snapshot.evidenceIds,
          damaged_evidence_ids: bundleB.snapshot.damagedEvidenceIds,
          expected_counts: bundleB.snapshot.expectedCounts,
          baseline_revisions: bundleB.snapshot.baselineRevisions,
          config_entity_ids: bundleB.snapshot.configEntityIds,
        },
        cleaned: {
          task_id: TASK_IDS.c,
          package_file: bundleC.packagePath,
          package_sha256: bundleC.packageSha256,
          generation_id: bundleC.snapshot.generationId,
          result_ids: bundleC.snapshot.resultIds,
          evidence_ids: bundleC.snapshot.evidenceIds,
          damaged_evidence_ids: bundleC.snapshot.damagedEvidenceIds,
          expected_counts: bundleC.snapshot.expectedCounts,
          baseline_revisions: bundleC.snapshot.baselineRevisions,
          config_entity_ids: bundleC.snapshot.configEntityIds,
        },
      },
    };
    validateFixtureManifest(manifest, snapshots);
    fs.writeFileSync(fixtureManifestPath, `${JSON.stringify(manifest, null, 2)}\n`);
  });

  test("smoke 成功后保留 Playwright trace", () => {
    const traceRoot = path.join(harness.evidence_root, "e2e", "v7", "playwright", "test-results");
    const traces: string[] = [];
    const walk = (directory: string) => {
      for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
        const full = path.join(directory, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (entry.name === "trace.zip") {
          traces.push(full);
        }
      }
    };
    if (fs.existsSync(traceRoot)) {
      walk(traceRoot);
    }
    expect(traces.length, `未找到 trace.zip：${traceRoot}`).toBeGreaterThan(0);
    for (const trace of traces) {
      expect(fs.statSync(trace).size, `trace 为空：${trace}`).toBeGreaterThan(0);
    }
  });
});
