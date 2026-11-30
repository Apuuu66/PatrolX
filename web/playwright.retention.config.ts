import { defineConfig } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { resolveEvidenceRoot } from "./e2e/evidence-root";
import { requireInheritedRunLock } from "./e2e/run-lock-guard";

requireInheritedRunLock();
const evidenceRoot = resolveEvidenceRoot();
export const retentionRunRoot = path.join(evidenceRoot, "e2e", "retention");
fs.mkdirSync(retentionRunRoot, { recursive: true });
if (!process.env.VITEST) {
  // retention.spec.ts 通过 process.cwd()/e2e/.tmp-retention 定位现场。
  process.chdir(retentionRunRoot);
}

export default defineConfig({
  testDir: "./e2e",
  testMatch: /retention\.spec\.ts$/,
  timeout: 120_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  use: {
    baseURL: "http://127.0.0.1:5184",
    trace: "on",
  },
  outputDir: path.join(retentionRunRoot, "playwright", "test-results"),
  reporter: [
    ["list"],
    [
      "html",
      {
        outputFolder: path.join(retentionRunRoot, "playwright", "report"),
        open: "never",
      },
    ],
    ["json", { outputFile: path.join(retentionRunRoot, "playwright", "results.json") }],
  ],
  webServer: [
    {
      command: "bash e2e/start-backend.sh",
      url: "http://127.0.0.1:8011/healthz",
      reuseExistingServer: false,
      timeout: 180_000,
      env: {
        PATROLX_E2E_PORT: "8011",
        PATROLX_E2E_SCENARIO: "retention",
        PATROLX_EVIDENCE_ROOT: evidenceRoot,
      },
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 5184 --strictPort",
      url: "http://127.0.0.1:5184",
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        VITE_API_PROXY: "http://127.0.0.1:8011",
      },
    },
  ],
});
