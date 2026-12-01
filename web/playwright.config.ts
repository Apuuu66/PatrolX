import { defineConfig } from "@playwright/test";
import path from "node:path";
import { resolveEvidenceRoot } from "./e2e/evidence-root";
import { requireInheritedRunLock } from "./e2e/run-lock-guard";

// 运行锁与 evidence root 都必须在收集任何 spec 之前 fail-closed 校验。
requireInheritedRunLock();
const evidenceRoot = resolveEvidenceRoot();
const v7RunRoot = path.join(evidenceRoot, "e2e", "v7");

export default defineConfig({
  testDir: "./e2e",
  // 默认套件只收集 v7 specs；旧 v6 specs 由 playwright.v6-local.config.ts 的 allowlist 承载。
  testMatch: /kpi-v7-(?!perf\b)[\w-]+\.spec\.ts$/,
  timeout: 60_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  use: {
    baseURL: "http://127.0.0.1:5185",
    // 成功也保留 trace，供验收与性能证据复核。
    trace: "on",
  },
  outputDir: path.join(v7RunRoot, "playwright", "test-results"),
  reporter: [
    ["list"],
    [
      "html",
      {
        outputFolder: path.join(v7RunRoot, "playwright", "report"),
        open: "never",
      },
    ],
    ["json", { outputFile: path.join(v7RunRoot, "playwright", "results.json") }],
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
