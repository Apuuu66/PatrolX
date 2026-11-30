import { defineConfig } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { resolveEvidenceRoot } from "./e2e/evidence-root";
import { requireInheritedRunLock } from "./e2e/run-lock-guard";

requireInheritedRunLock();
const evidenceRoot = resolveEvidenceRoot();
export const v6RunRoot = path.join(evidenceRoot, "e2e", "v6");
const v6FixtureRoot = path.join(v6RunRoot, "e2e", ".tmp");
process.env.PATROLX_E2E_TEST_ROOT = v6FixtureRoot;
fs.mkdirSync(v6RunRoot, { recursive: true });
if (!process.env.VITEST) {
  // 旧 spec 通过 process.cwd()/e2e/.tmp 定位 fixture，因此把 cwd 重定向到仓库外 v6 运行根。
  process.chdir(v6RunRoot);
}

const legacySpecs = [
  "alarm-active-recurrence",
  "alarm-flapping-rule-detail",
  "archive-classification-upload",
  "inventory-execution-time",
  "inventory",
  "kpi-result-workbench",
  "measurement-scope-v6",
  "navigation-icons",
  "page-states",
  "report-page",
  "table-density",
  "table-resize",
  "task-actions",
  "task-delete-confirm",
  "task-detail-filter",
  "task-detail-rule-browser",
  "task-detail-rule-rerun",
  "task-detail-states",
  "task-detail-tabs",
  "task-detail",
  "task-home",
  "task-rebuild-v6",
  "theme",
  "upload-precheck",
];

function escapeRegex(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

const testMatch = legacySpecs.map(
  (name) => new RegExp(`(?:^|/)${escapeRegex(name)}\\.spec\\.ts$`),
);

export default defineConfig({
  testDir: "./e2e",
  testMatch,
  timeout: 60_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  use: {
    baseURL: "http://127.0.0.1:5183",
    trace: "on",
  },
  outputDir: path.join(v6RunRoot, "playwright", "test-results"),
  reporter: [
    ["list"],
    [
      "html",
      {
        outputFolder: path.join(v6RunRoot, "playwright", "report"),
        open: "never",
      },
    ],
    ["json", { outputFile: path.join(v6RunRoot, "playwright", "results.json") }],
  ],
  webServer: [
    {
      command: "bash e2e/start-backend-v6.sh",
      url: "http://127.0.0.1:8012/healthz",
      reuseExistingServer: false,
      timeout: 180_000,
      env: {
        PATROLX_E2E_PORT: "8012",
        PATROLX_EVIDENCE_ROOT: evidenceRoot,
      },
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 5183 --strictPort",
      url: "http://127.0.0.1:5183",
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        VITE_API_PROXY: "http://127.0.0.1:8012",
      },
    },
  ],
});
