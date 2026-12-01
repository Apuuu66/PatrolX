import { defineConfig } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { resolveEvidenceRoot } from "./e2e/evidence-root";
import { requireInheritedRunLock } from "./e2e/run-lock-guard";

// 性能门禁必须显式运行；不得被普通 E2E、编辑器测试或 CLI 收集误触发。
if (process.env.PATROLX_RUN_PERF !== "1") {
  throw new Error("前端性能门禁必须显式设置 PATROLX_RUN_PERF=1");
}

// 与默认/留存 E2E 共用 T003A 的继承锁，但使用独立端口、数据库和证据现场。
requireInheritedRunLock();
const evidenceRoot = resolveEvidenceRoot();
const perfRoot = path.join(evidenceRoot, "perf", "kpi-v7");
const backendEvidenceRoot = path.join(perfRoot, "backend");
fs.mkdirSync(perfRoot, { recursive: true });
fs.mkdirSync(backendEvidenceRoot, { recursive: true });
process.env.PATROLX_PERF_BACKEND_EVIDENCE_ROOT = backendEvidenceRoot;

const backendPort = 8014;
const frontendPort = 5186;
const backendURL = `http://127.0.0.1:${backendPort}`;

export default defineConfig({
  testDir: "./e2e",
  testMatch: /kpi-v7-perf\.spec\.ts$/,
  timeout: 300_000,
  workers: 1,
  fullyParallel: false,
  retries: 0,
  use: {
    baseURL: `http://127.0.0.1:${frontendPort}`,
    viewport: { width: 1440, height: 900 },
    // 成功样本也必须保留 trace，供门禁复核。
    trace: "on",
  },
  outputDir: path.join(perfRoot, "playwright", "test-results"),
  reporter: [
    ["list"],
    [
      "html",
      {
        outputFolder: path.join(perfRoot, "playwright", "report"),
        open: "never",
      },
    ],
    ["json", { outputFile: path.join(perfRoot, "playwright", "results.json") }],
  ],
  webServer: [
    {
      command: "bash e2e/start-backend-v7.sh",
      url: `${backendURL}/healthz`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        PATROLX_E2E_PORT: String(backendPort),
        PATROLX_EVIDENCE_ROOT: backendEvidenceRoot,
      },
    },
    {
      command: `npm run dev -- --host 127.0.0.1 --port ${frontendPort} --strictPort`,
      url: `http://127.0.0.1:${frontendPort}`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        VITE_API_PROXY: backendURL,
      },
    },
  ],
});
