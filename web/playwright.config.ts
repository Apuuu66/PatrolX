import { defineConfig } from "@playwright/test";
import path from "node:path";
import { resolveEvidenceRoot } from "./e2e/evidence-root";
import { requireInheritedRunLock } from "./e2e/run-lock-guard";

// 运行锁与 evidence root 都必须在收集任何 spec 之前 fail-closed 校验。
requireInheritedRunLock();
const evidenceRoot = resolveEvidenceRoot();
const runRoot = path.join(evidenceRoot, "e2e", "kpi046");

export default defineConfig({
  testDir: "./e2e",
  testMatch: /kpi-04[67]-[\w-]+\.spec\.ts$/,
  timeout: 120_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  use: {
    baseURL: "http://127.0.0.1:5185",
    trace: "on",
  },
  outputDir: path.join(runRoot, "playwright", "test-results"),
  reporter: [
    ["list"],
    ["html", { outputFolder: path.join(runRoot, "playwright", "report"), open: "never" }],
    ["json", { outputFile: path.join(runRoot, "playwright", "results.json") }],
  ],
  webServer: [
    {
      command: "bash e2e/start-backend.sh",
      url: "http://127.0.0.1:8013/healthz",
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        PATROLX_E2E_PORT: "8013",
        PATROLX_EVIDENCE_ROOT: evidenceRoot,
      },
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 5185 --strictPort",
      url: "http://127.0.0.1:5185",
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        VITE_API_PROXY: "http://127.0.0.1:8013",
      },
    },
  ],
});
