import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(webRoot, "..");
const e2eDir = path.join(webRoot, "e2e");
const token = "a".repeat(64);

let tempRoot = "";
let evidenceRoot = "";
let lockPath = "";
let defaultConfig: any;
let v6Config: any;
let v6RunRoot: string | undefined;
let retentionConfig: any;

function matches(value: string, pattern: unknown): boolean {
  if (Array.isArray(pattern)) {
    return pattern.some((item) => matches(value, item));
  }
  if (pattern instanceof RegExp) {
    return pattern.test(value);
  }
  if (typeof pattern === "string") {
    return value === pattern || value.endsWith(`/${pattern}`);
  }
  return false;
}

function reporterPaths(reporter: unknown): string[] {
  if (!Array.isArray(reporter)) {
    return [];
  }
  return reporter.flatMap((entry) => {
    if (!Array.isArray(entry)) {
      return [];
    }
    const options = entry[1] as Record<string, unknown> | undefined;
    const output = options?.outputFolder ?? options?.outputFile;
    return typeof output === "string" ? [path.resolve(output)] : [];
  });
}

function isInsideRepo(target: string): boolean {
  const resolved = path.resolve(target);
  return resolved === repoRoot || resolved.startsWith(repoRoot + path.sep);
}

function runLauncher(
  script: string,
  env: Record<string, string | undefined> = {},
): ReturnType<typeof spawnSync> {
  const merged: Record<string, string> = { ...process.env };
  for (const [key, value] of Object.entries(env)) {
    if (value === undefined) {
      delete merged[key];
    } else {
      merged[key] = value;
    }
  }
  return spawnSync("bash", [path.join(e2eDir, script)], {
    cwd: webRoot,
    env: merged,
    encoding: "utf8",
    // launcher 失败路径必须 fail-fast，禁止把阻塞的服务进程带进测试进程。
    timeout: 15_000,
  });
}

beforeAll(async () => {
  tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "patrolx-v7-harness-"));
  evidenceRoot = path.join(tempRoot, "evidence");
  lockPath = path.join(tempRoot, "run.lock");
  fs.writeFileSync(lockPath, JSON.stringify({ token, pid: process.pid, path: lockPath }) + "\n");
  process.env.PATROLX_EVIDENCE_ROOT = evidenceRoot;
  process.env.PATROLX_RUN_LOCK_FD = "3";
  process.env.PATROLX_RUN_LOCK_TOKEN = token;
  process.env.PATROLX_RUN_LOCK_PATH = lockPath;
  const defaultModule = await import("../playwright.config");
  defaultConfig = defaultModule.default;
  const v6Module = await import("../playwright.v6-local.config");
  v6Config = v6Module.default;
  v6RunRoot = v6Module.v6RunRoot;
  const retentionModule = await import("../playwright.retention.config");
  retentionConfig = retentionModule.default;
});

afterAll(() => {
  fs.rmSync(tempRoot, { recursive: true, force: true });
});

describe("v7 E2E 默认配置", () => {
  it("testMatch 只收集 v7 specs，不收集 retention 或旧 v6 specs", () => {
    expect(defaultConfig.testMatch).toBeDefined();
    expect(matches("e2e/kpi-v7-upload-smoke.spec.ts", defaultConfig.testMatch)).toBe(true);
    expect(matches("e2e/kpi-v7-full-journey.spec.ts", defaultConfig.testMatch)).toBe(true);
    expect(matches("e2e/retention.spec.ts", defaultConfig.testMatch)).toBe(false);
    expect(matches("e2e/task-home.spec.ts", defaultConfig.testMatch)).toBe(false);
    expect(matches("e2e/kpi-result-workbench.spec.ts", defaultConfig.testMatch)).toBe(false);
  });

  it("固定串行、不复用 server 且成功也保留 trace", () => {
    expect(defaultConfig.workers).toBe(1);
    expect(defaultConfig.fullyParallel).toBe(false);
    expect(defaultConfig.use?.trace).toBe("on");
    const servers = defaultConfig.webServer ?? [];
    expect(servers).toHaveLength(2);
    for (const server of servers) {
      expect(server.reuseExistingServer).toBe(false);
    }
  });

  it("独立 v7 端口与仓库外输出目录", () => {
    expect(defaultConfig.use?.baseURL).toBe("http://127.0.0.1:5185");
    expect(defaultConfig.webServer?.[0]?.url).toBe("http://127.0.0.1:8013/healthz");
    expect(defaultConfig.webServer?.[0]?.env?.PATROLX_E2E_PORT).toBe("8013");
    expect(defaultConfig.webServer?.[1]?.url).toBe("http://127.0.0.1:5185");
    expect(defaultConfig.webServer?.[1]?.env?.VITE_API_PROXY).toBe("http://127.0.0.1:8013");
    expect(path.resolve(defaultConfig.outputDir)).toContain(path.join(evidenceRoot, "e2e", "v7"));
    expect(isInsideRepo(defaultConfig.outputDir)).toBe(false);
    const reportPaths = reporterPaths(defaultConfig.reporter);
    expect(reportPaths.length).toBeGreaterThan(0);
    for (const reportPath of reportPaths) {
      expect(isInsideRepo(reportPath)).toBe(false);
    }
  });
});

describe("v6 legacy 配置", () => {
  it("显式 allowlist 承载全部旧 spec，且不收集 v7/retention", () => {
    const legacySpecs = fs
      .readdirSync(e2eDir)
      .filter((name) => name.endsWith(".spec.ts"))
      .filter((name) => name !== "retention.spec.ts" && !name.startsWith("kpi-v7-"));
    expect(legacySpecs.length).toBeGreaterThan(0);
    expect(Array.isArray(v6Config.testMatch)).toBe(true);
    for (const spec of legacySpecs) {
      expect(matches(`e2e/${spec}`, v6Config.testMatch)).toBe(true);
    }
    expect(matches("e2e/kpi-v7-upload-smoke.spec.ts", v6Config.testMatch)).toBe(false);
    expect(matches("e2e/retention.spec.ts", v6Config.testMatch)).toBe(false);
  });

  it("固定串行、trace on、独立端口与仓库外输出目录", () => {
    expect(v6Config.workers).toBe(1);
    expect(v6Config.fullyParallel).toBe(false);
    expect(v6Config.use?.trace).toBe("on");
    expect(v6Config.use?.baseURL).toBe("http://127.0.0.1:5183");
    expect(v6Config.webServer?.[0]?.url).toBe("http://127.0.0.1:8012/healthz");
    for (const server of v6Config.webServer ?? []) {
      expect(server.reuseExistingServer).toBe(false);
    }
    expect(path.resolve(v6Config.outputDir)).toContain(path.join(evidenceRoot, "e2e", "v6"));
    expect(isInsideRepo(v6Config.outputDir)).toBe(false);
  });

  it("旧 spec 的 cwd 被重定向到仓库外 v6 运行根", () => {
    expect(v6RunRoot).toBeDefined();
    expect(v6RunRoot).toContain(path.join(evidenceRoot, "e2e", "v6"));
    expect(isInsideRepo(v6RunRoot ?? "")).toBe(false);
    const source = fs.readFileSync(path.join(webRoot, "playwright.v6-local.config.ts"), "utf8");
    expect(source).toContain("process.chdir(v6RunRoot)");
    expect(source).toContain("!process.env.VITEST");
  });
});

describe("retention 配置", () => {
  it("与 v7/v6 隔离且全部产物在仓库外", () => {
    expect(retentionConfig.use?.baseURL).toBe("http://127.0.0.1:5184");
    expect(retentionConfig.webServer?.[0]?.url).toBe("http://127.0.0.1:8011/healthz");
    expect(retentionConfig.workers).toBe(1);
    expect(retentionConfig.fullyParallel).toBe(false);
    expect(retentionConfig.use?.trace).toBe("on");
    for (const server of retentionConfig.webServer ?? []) {
      expect(server.reuseExistingServer).toBe(false);
    }
    expect(isInsideRepo(retentionConfig.outputDir)).toBe(false);
    expect(path.resolve(retentionConfig.outputDir)).toContain(path.join(evidenceRoot, "e2e", "retention"));
  });
});

describe("隔离目录与端口", () => {
  it("v7/v6/retention 的端口、运行根和数据库路径互不串扰", () => {
    const backends = [
      defaultConfig.webServer[0].env.PATROLX_E2E_PORT,
      v6Config.webServer[0].env.PATROLX_E2E_PORT,
      retentionConfig.webServer[0].env.PATROLX_E2E_PORT,
    ];
    const frontends = [5185, 5183, 5184];
    expect(new Set(backends).size).toBe(3);
    expect(new Set(frontends).size).toBe(3);
    const runRoots = [
      path.join(evidenceRoot, "e2e", "v7"),
      path.join(evidenceRoot, "e2e", "v6"),
      path.join(evidenceRoot, "e2e", "retention"),
    ];
    expect(new Set(runRoots).size).toBe(3);
    for (const runRoot of runRoots) {
      expect(isInsideRepo(runRoot)).toBe(false);
      expect(runRoot).not.toContain(`${path.sep}.tmp${path.sep}`);
      expect(runRoot).not.toMatch(/[\\/]\.tmp$/);
    }
  });
});

describe("evidence root fail-closed", () => {
  it("未设置时启动失败", () => {
    const result = runLauncher("start-backend-v7.sh", { PATROLX_EVIDENCE_ROOT: undefined });
    expect(result.status).not.toBe(0);
    expect(result.stderr).toContain("PATROLX_EVIDENCE_ROOT");
  });

  it("位于仓库内时启动失败", () => {
    const inside = path.join(webRoot, "e2e", "evidence-inside-repo");
    const result = runLauncher("start-backend-v7.sh", {
      PATROLX_EVIDENCE_ROOT: inside,
      PATROLX_E2E_DRY_RUN: "1",
    });
    expect(result.status).not.toBe(0);
    expect(result.stderr).toContain("仓库外");
    expect(fs.existsSync(inside)).toBe(false);
  });

  it("包含 .tmp 路径段时启动失败", () => {
    const result = runLauncher("start-backend-v7.sh", {
      PATROLX_EVIDENCE_ROOT: path.join(tempRoot, "evidence", ".tmp"),
      PATROLX_E2E_DRY_RUN: "1",
    });
    expect(result.status).not.toBe(0);
    expect(result.stderr).toContain(".tmp");
  });
});

describe("v7 launcher", () => {
  it("dry-run 输出独立端口与数据库/uploads/output 路径", () => {
    const result = runLauncher("start-backend-v7.sh", {
      PATROLX_EVIDENCE_ROOT: evidenceRoot,
      PATROLX_E2E_DRY_RUN: "1",
    });
    expect(result.status).toBe(0);
    const payload = JSON.parse(result.stdout);
    expect(payload.scenario).toBe("v7");
    expect(payload.port).toBe(8013);
    expect(payload.evidence_root).toBe(fs.realpathSync(evidenceRoot));
    expect(payload.run_dir).toBe(path.join(fs.realpathSync(evidenceRoot), "e2e", "v7"));
    expect(payload.database).toBe(path.join(fs.realpathSync(evidenceRoot), "e2e", "v7", "database", "patrolx.db"));
    expect(payload.uploads).toBe(path.join(fs.realpathSync(evidenceRoot), "e2e", "v7", "uploads"));
    expect(payload.output).toBe(path.join(fs.realpathSync(evidenceRoot), "e2e", "v7", "output"));
  });

  it("支持显式端口覆盖", () => {
    const result = runLauncher("start-backend-v7.sh", {
      PATROLX_EVIDENCE_ROOT: evidenceRoot,
      PATROLX_E2E_DRY_RUN: "1",
      PATROLX_E2E_PORT: "18013",
    });
    expect(result.status).toBe(0);
    expect(JSON.parse(result.stdout).port).toBe(18013);
  });

  it("公共 launcher 默认走 v7，并拒绝旧 v6 场景", () => {
    const v7 = runLauncher("start-backend.sh", {
      PATROLX_EVIDENCE_ROOT: evidenceRoot,
      PATROLX_E2E_DRY_RUN: "1",
    });
    expect(v7.status).toBe(0);
    expect(JSON.parse(v7.stdout).scenario).toBe("v7");

    const legacy = runLauncher("start-backend.sh", {
      PATROLX_EVIDENCE_ROOT: evidenceRoot,
      PATROLX_E2E_DRY_RUN: "1",
      PATROLX_E2E_SCENARIO: "v6",
    });
    expect(legacy.status).not.toBe(0);
    expect(legacy.stderr).toContain("e2e:v6");
  });

  it("retention 场景使用独立目录与 8011", () => {
    const result = runLauncher("start-backend.sh", {
      PATROLX_EVIDENCE_ROOT: evidenceRoot,
      PATROLX_E2E_DRY_RUN: "1",
      PATROLX_E2E_SCENARIO: "retention",
    });
    expect(result.status).toBe(0);
    const payload = JSON.parse(result.stdout);
    expect(payload.scenario).toBe("retention");
    expect(payload.port).toBe(8011);
    expect(payload.run_dir).toBe(path.join(fs.realpathSync(evidenceRoot), "e2e", "retention"));
  });

  it("v7 公共 launcher 不调用旧 v6 seed，也不写 current.json", () => {
    const publicLauncher = fs.readFileSync(path.join(e2eDir, "start-backend.sh"), "utf8");
    const v7Launcher = fs.readFileSync(path.join(e2eDir, "start-backend-v7.sh"), "utf8");
    const combined = `${publicLauncher}\n${v7Launcher}`;
    for (const forbidden of [
      "seed_kpi_v6_workbench.py",
      "seed_kpi_measurement_history.py",
      "seed_home_task.py",
      "seed_alarm_flapping.py",
      "seed_alarm_active_recurrence.py",
      "task-legacy-e2e",
      "current.json",
      "web/e2e/.tmp",
    ]) {
      expect(combined).not.toContain(forbidden);
    }
  });

  it("v6 legacy launcher 才承载旧 seed", () => {
    const legacy = fs.readFileSync(path.join(e2eDir, "start-backend-v6.sh"), "utf8");
    expect(legacy).toContain("seed_kpi_v6_workbench.py");
    expect(legacy).toContain("seed_kpi_measurement_history.py");
    const dryRun = runLauncher("start-backend-v6.sh", {
      PATROLX_EVIDENCE_ROOT: evidenceRoot,
      PATROLX_E2E_DRY_RUN: "1",
    });
    expect(dryRun.status).toBe(0);
    const payload = JSON.parse(dryRun.stdout);
    expect(payload.scenario).toBe("v6");
    expect(payload.port).toBe(8012);
    expect(payload.run_dir).toBe(path.join(fs.realpathSync(evidenceRoot), "e2e", "v6"));
  });
});

describe("T003A 运行锁保护", () => {
  it("缺少继承锁时 npm e2e 守卫立即失败", () => {
    const env = { ...process.env };
    env.PATROLX_RUN_LOCK_FD = "";
    env.PATROLX_RUN_LOCK_TOKEN = "";
    env.PATROLX_RUN_LOCK_PATH = "";
    const result = spawnSync(process.execPath, [path.join(e2eDir, "require-run-lock.mjs")], {
      cwd: webRoot,
      env,
      encoding: "utf8",
    });
    expect(result.status).not.toBe(0);
    expect(result.stderr).toContain("运行锁");
  });

  it("令牌不匹配时 fail-closed", async () => {
    const guard = await import("./run-lock-guard");
    expect(() =>
      guard.requireInheritedRunLock({
        PATROLX_RUN_LOCK_FD: "3",
        PATROLX_RUN_LOCK_TOKEN: "b".repeat(64),
        PATROLX_RUN_LOCK_PATH: lockPath,
      }),
    ).toThrow(/令牌/);
    expect(() =>
      guard.requireInheritedRunLock({
        PATROLX_RUN_LOCK_FD: "3",
        PATROLX_RUN_LOCK_TOKEN: token,
        PATROLX_RUN_LOCK_PATH: lockPath,
      }),
    ).not.toThrow();
  });

  it("package scripts 显式受锁保护且默认 e2e 不含 v6", () => {
    const pkg = JSON.parse(fs.readFileSync(path.join(webRoot, "package.json"), "utf8")) as {
      scripts: Record<string, string>;
    };
    expect(pkg.scripts.e2e).toContain("node e2e/require-run-lock.mjs");
    expect(pkg.scripts.e2e).toContain("playwright test");
    expect(pkg.scripts.e2e).toContain("playwright.retention.config.ts");
    expect(pkg.scripts.e2e).not.toContain("playwright.v6-local.config.ts");
    expect(pkg.scripts["e2e:v6"]).toContain("node e2e/require-run-lock.mjs");
    expect(pkg.scripts["e2e:v6"]).toContain("playwright.v6-local.config.ts");
    expect(pkg.scripts["e2e:retention"]).toContain("playwright.retention.config.ts");
  });
});

describe("fixture manifest schema", () => {
  const snapshotA = {
    taskId: "task-kpi_v7_e2e-a",
    generationId: "g_20261101T000000Z_aaaaaaaaaaaa",
    resultIds: [`kr_${"a".repeat(32)}`, `kr_${"b".repeat(32)}`],
    evidenceIds: [`ev_${"c".repeat(32)}`],
    damagedEvidenceIds: [`ev_${"d".repeat(32)}`],
    expectedCounts: { total: 2, needs_attention: 1, team_focus: 1, no_baseline: 0, unjudgeable: 0 },
    baselineRevisions: { cpu: "rev-cpu-1" },
    configEntityIds: { measurement_unit: "mu-1", metric: "metric-1" },
  };
  const snapshotB = {
    ...snapshotA,
    taskId: "task-kpi_v7_e2e-b",
    generationId: "g_20261101T000001Z_bbbbbbbbbbbb",
    resultIds: [`kr_${"e".repeat(32)}`],
    evidenceIds: [`ev_${"f".repeat(32)}`],
    damagedEvidenceIds: [],
    expectedCounts: { total: 1, needs_attention: 1, team_focus: 0, no_baseline: 0, unjudgeable: 0 },
  };
  const snapshotCleaned = {
    ...snapshotA,
    taskId: "task-kpi_v7_e2e-cleaned",
    generationId: "g_20261101T000002Z_cccccccccccc",
    resultIds: [`kr_${"1".repeat(32)}`],
    evidenceIds: [`ev_${"2".repeat(32)}`],
    damagedEvidenceIds: [],
    expectedCounts: { total: 1, needs_attention: 0, team_focus: 0, no_baseline: 1, unjudgeable: 0 },
  };

  function taskFrom(snapshot: typeof snapshotA) {
    return {
      task_id: snapshot.taskId,
      package_file: `${snapshot.taskId}.zip`,
      package_sha256: "0".repeat(64),
      generation_id: snapshot.generationId,
      result_ids: [...snapshot.resultIds],
      evidence_ids: [...snapshot.evidenceIds],
      damaged_evidence_ids: [...snapshot.damagedEvidenceIds],
      expected_counts: { ...snapshot.expectedCounts },
      baseline_revisions: { ...snapshot.baselineRevisions },
      config_entity_ids: { ...snapshot.configEntityIds },
    };
  }

  function manifest() {
    return {
      schema_version: "patrolx.kpi-v7-e2e-fixture-manifest/1",
      evidence_root: evidenceRoot,
      derivation: {
        result_ids: "current.json + result.json + result-index + metrics API",
        evidence_ids: "current.json + manifest.json files + evidence API",
        baseline_revisions: "config-snapshot.json + baseline API",
        config_entity_ids: "config-snapshot.json + config API",
      },
      tasks: {
        a: taskFrom(snapshotA),
        b: taskFrom(snapshotB),
        cleaned: taskFrom(snapshotCleaned),
      },
    };
  }

  it("schema 要求任务 A/B、result/evidence ID、计数、基线 revision 与配置实体", async () => {
    const mod = await import("./kpi-v7-fixture-manifest");
    const required = mod.fixtureManifestSchema.$defs.task.required;
    for (const field of [
      "task_id",
      "generation_id",
      "result_ids",
      "evidence_ids",
      "damaged_evidence_ids",
      "expected_counts",
      "baseline_revisions",
      "config_entity_ids",
    ]) {
      expect(required).toContain(field);
    }
    expect(mod.fixtureManifestSchema.properties.tasks.required).toEqual(["a", "b", "cleaned"]);
    expect(mod.fixtureManifestSchema.properties.derivation.required).toContain("result_ids");
    expect(mod.fixtureManifestSchema.properties.derivation.required).toContain("evidence_ids");
  });

  it("拒绝预固定的 result/evidence ID，必须与发布快照一致", async () => {
    const mod = await import("./kpi-v7-fixture-manifest");
    const value = manifest();
    expect(() => mod.validateFixtureManifest(value, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).not.toThrow();

    const hardcoded = manifest();
    hardcoded.tasks.a.result_ids = [`kr_${"f".repeat(32)}`];
    expect(() => mod.validateFixtureManifest(hardcoded, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).toThrow(
      /result_ids/,
    );

    const wrongEvidence = manifest();
    wrongEvidence.tasks.b.evidence_ids = [`ev_${"9".repeat(32)}`];
    expect(() => mod.validateFixtureManifest(wrongEvidence, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).toThrow(
      /evidence_ids/,
    );
  });

  it("缺少损坏 evidence、计数、基线或配置实体的 manifest 失败", async () => {
    const mod = await import("./kpi-v7-fixture-manifest");
    const missingDamaged = manifest() as Record<string, any>;
    delete missingDamaged.tasks.a.damaged_evidence_ids;
    expect(() => mod.validateFixtureManifest(missingDamaged, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).toThrow(
      /damaged_evidence_ids/,
    );

    const missingCounts = manifest() as Record<string, any>;
    delete missingCounts.tasks.a.expected_counts;
    expect(() => mod.validateFixtureManifest(missingCounts, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).toThrow(
      /expected_counts/,
    );

    const missingBaseline = manifest() as Record<string, any>;
    delete missingBaseline.tasks.b.baseline_revisions;
    expect(() => mod.validateFixtureManifest(missingBaseline, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).toThrow(
      /baseline_revisions/,
    );

    const missingConfig = manifest() as Record<string, any>;
    delete missingConfig.tasks.cleaned.config_entity_ids;
    expect(() => mod.validateFixtureManifest(missingConfig, { a: snapshotA, b: snapshotB, cleaned: snapshotCleaned })).toThrow(
      /config_entity_ids/,
    );
  });

  it("从 current.json 与 manifest.json 派生 generation/evidence ID", async () => {
    const mod = await import("./kpi-v7-fixture-manifest");
    expect(mod.deriveGenerationId({ generation_id: "g_20261101T000000Z_aaaaaaaaaaaa" })).toBe(
      "g_20261101T000000Z_aaaaaaaaaaaa",
    );
    const evidenceId = `ev_${"c".repeat(32)}`;
    expect(
      mod.deriveEvidenceIds({
        files: [
          { path: "manifest.json", size_bytes: 1, sha256: "0".repeat(64) },
          { path: "config-snapshot.json", size_bytes: 1, sha256: "0".repeat(64) },
          { path: `evidence/${evidenceId}.json`, size_bytes: 1, sha256: "0".repeat(64) },
        ],
      }),
    ).toEqual([evidenceId]);
    expect(() => mod.deriveEvidenceIds({ files: { "manifest.json": {} } })).toThrow(/files 数组/);
  });

  it("从 result.json 与 result-index 分片派生 result ID，并拒绝缺字段或不一致", async () => {
    const mod = await import("./kpi-v7-fixture-manifest");
    const first = `kr_${"a".repeat(32)}`;
    const second = `kr_${"b".repeat(32)}`;
    const third = `kr_${"c".repeat(32)}`;
    const descriptor = (path: string, entryCount: number) => ({
      path,
      entry_count: entryCount,
      shard_kind: "view",
      view: "all",
    });
    const shard = (ids: string[]) => ({
      schema_version: "patrolx.kpi.result-index/1",
      shard_kind: "view",
      view: "all",
      entries: ids.map((result_id) => ({ ordinal: 0, result_id })),
    });
    const result = {
      views: { all: { index_shards: [descriptor("result-index/shard-0001.json", 2), descriptor("result-index/shard-0002.json", 1)], total: 3 } },
    };
    expect(mod.deriveResultIds(result, [shard([second, first]), shard([third])])).toEqual([first, second, third]);

    expect(() => mod.deriveResultIds({}, [])).toThrow(/views\.all/);
    expect(() =>
      mod.deriveResultIds(
        {
          views: { all: { index_shards: [descriptor("result-index/shard-0001.json", 2)], total: 2 } },
        },
        [shard([first])],
      ),
    ).toThrow(/entry_count/);
    expect(() =>
      mod.deriveResultIds(
        {
          views: { all: { index_shards: [descriptor("result-index/shard-0001.json", 1)], total: 2 } },
        },
        [shard([first])],
      ),
    ).toThrow(/总数/);
    expect(() =>
      mod.deriveResultIds(
        {
          views: { all: { index_shards: [descriptor("result-index/shard-0001.json", 2)], total: 2 } },
        },
        [shard([first, first])],
      ),
    ).toThrow(/重复 result_id/);
  });
});
