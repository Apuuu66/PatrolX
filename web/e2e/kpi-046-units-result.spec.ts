import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { resolveEvidenceRoot } from "./evidence-root";

/**
 * 046 KPI 完整用户路径：上传包 → 识别候选 → 人工确认 → 设置阈值 → 重跑 → 判定结果与证据。
 */
const RUN_ROOT = path.join(resolveEvidenceRoot({ create: false }), "e2e", "kpi046");
const HARNESS_PATH = path.join(RUN_ROOT, "harness.json");

type Harness = { fixture: string; evidence_root: string };

async function pickOption(page: Page, label: string, option: string): Promise<void> {
  const select = page.locator(".ant-form-item").filter({ hasText: label }).locator(".ant-select");
  const optionLocator = page.locator(
    `.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${option}"]`,
  );
  await select.click();
  await optionLocator.click();
}

async function assignKpiRule(page: Page): Promise<void> {
  await page.goto("/inspectors");
  const row = page.locator("tr", { hasText: "kpi.measurement_units" }).first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "编辑归属" }).click();
  const modal = page.locator(".ant-modal", { hasText: "编辑规则归属" });
  await modal.getByText("UMF").click();
  await modal.getByRole("button", { name: "保存归属" }).click();
  await expect(modal).toBeHidden();
  await expect(row).toContainText("UMF");
}

async function login(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

async function openTaskByName(page: Page, name: string): Promise<string> {
  await page.goto("/tasks");
  const row = page.locator("tr", { hasText: name }).first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "详情" }).click();
  await expect(page.getByTestId("task-kpi-entry")).toBeVisible();
  return page.url().split("/").pop() ?? "";
}

async function rerunAndWait(page: Page, taskName: string): Promise<void> {
  await page.goto("/tasks");
  const row = page.locator("tr", { hasText: taskName }).first();
  await row.getByRole("button", { name: "详情" }).click();
  await page.getByLabel("更多操作").click();
  await page.getByRole("menuitem", { name: "重跑全部" }).click();
  await expect(page.getByText("已受理全量重跑")).toBeVisible({ timeout: 10_000 });
  await page.goto("/tasks");
  const taskRow = page.locator("tr", { hasText: taskName }).first();
  await expect(taskRow).toBeVisible({ timeout: 60_000 });
  await expect(
    taskRow.getByText("执行中").or(taskRow.getByText("排队中")),
  ).toHaveCount(0, { timeout: 60_000 });
  await expect(taskRow.getByText("已完成")).toBeVisible({ timeout: 60_000 });
}

test("测量单元从候选确认到阈值判定与证据完整可用", async ({ page }) => {
  expect(existsSync(HARNESS_PATH), "046 E2E harness 必须由后端 launcher 生成").toBe(true);
  const harness = JSON.parse(readFileSync(HARNESS_PATH, "utf-8")) as Harness;
  expect(existsSync(harness.fixture)).toBe(true);

  await login(page);
  await assignKpiRule(page);
  const packageName = path.basename(harness.fixture);
  const taskName = packageName.replace(/\.zip$/i, "");

  await page.goto("/tasks");
  await page.locator("header").getByRole("button", { name: "上传数据包" }).click();
  await page.setInputFiles('input[type="file"]', harness.fixture);
  await pickOption(page, "省份", "北京");
  await pickOption(page, "运营商", "移动");
  await pickOption(page, "网元类型", "UMF");
  await expect(page.getByTestId("upload-precheck")).toHaveAttribute("data-precheck-valid", "true");
  await page.getByRole("button", { name: "提交巡检" }).click();
  await expect(page.locator(".ant-modal")).toHaveCount(0, { timeout: 20_000 });

  // 首轮任务必须完成；任务行进入详情后可看到 KPI 入口。
  await page.goto("/tasks");
  const taskRow = page.locator("tr", { hasText: taskName }).first();
  await expect(taskRow).toBeVisible({ timeout: 60_000 });
  await expect(taskRow.getByText("执行中")).toHaveCount(0, { timeout: 60_000 });
  await expect(taskRow.getByText("已完成")).toBeVisible({ timeout: 60_000 });
  await taskRow.getByRole("button", { name: "详情" }).click();
  await expect(page.getByTestId("task-kpi-entry")).toBeVisible();
  const taskId = page.url().split("/").pop() ?? "";
  expect(taskId).toBeTruthy();
  await expect(page.getByText("待确认文件 7")).toBeVisible();
  await expect(page.getByText("新识别测量单元 4")).toBeVisible();

  // 全局候选表应稳定去重，仍只暴露 4 个格式与网元类型合法候选。
  await page.goto("/measurement-units");
  await expect(page.getByTestId("kpi046-pending-total")).toHaveText("4");
  const expectedCandidates = [
    "Call Session 5 0",
    "Pod Metric Unit",
    "Container Metric Unit",
    "Media Metric Unit",
  ];
  for (const name of expectedCandidates) {
    await expect(page.locator('[data-testid="kpi046-candidate-row"]', { hasText: name })).toBeVisible();
  }

  for (const name of expectedCandidates) {
    await page
      .locator('[data-testid="kpi046-candidate-row"]', { hasText: name })
      .getByRole("button", { name: "确认为新单元" })
      .click();
    await expect(page.getByTestId("kpi046-suggested-code")).toBeVisible();
    await pickOption(page, "归属网元类型", "UMF");
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "确认并启用" }).click();
    await expect(page.locator(".ant-modal")).toBeHidden();
    await expect(page.locator('[data-testid^="kpi046-unit-row-"]', { hasText: name })).toBeVisible();
    await page.goto("/measurement-units");
  }

  await openTaskByName(page, taskName);
  await page.getByTestId("task-kpi-entry").getByRole("button", { name: "查看 KPI 巡检结果" }).click();
  await expect(page.getByRole("heading", { name: "KPI 巡检结果" })).toBeVisible();

  await rerunAndWait(page, taskName);

  // 重跑后指标已登记；为 CPU 设置第一阶段直接阈值。
  await page.goto("/measurement-units");
  const podRow = page.locator('[data-testid^="kpi046-unit-row-"]', { hasText: "Pod Metric Unit" }).first();
  await podRow.getByRole("button", { name: /^指\s*标$/ }).click();
  const cpuRow = page.locator('[data-testid^="kpi046-metric-row-"]', { hasText: "CPU Usage(%)" });
  await expect(cpuRow).toBeVisible();
  await cpuRow.getByRole("button", { name: /^阈\s*值$/ }).click();
  await page.getByLabel("告警值").fill("90");
  await page.getByLabel("失败值").fill("95");
  await page.getByRole("button", { name: "保存阈值" }).click();
  await expect(cpuRow).toContainText("warn>=90 fail>=95");

  await rerunAndWait(page, taskName);
  await page.goto(`/tasks/${taskId}/kpi`);
  await expect(page.getByTestId("kpi046-unit-count")).toHaveText("4");
  await expect(page.locator(".page-header").getByText(/^fail$/)).toBeVisible();

  const podCard = page.locator(".kpi046-unit-card", { hasText: "Pod Metric Unit" });
  await podCard.click();
  await expect(page.getByText("共 5 个对象")).toBeVisible();
  const allRow = page.locator("tbody tr", { hasText: "__all__" });
  await expect(allRow).toBeVisible();
  await expect(allRow).toContainText("pass");
  await expect(allRow).toContainText("CPU Usage(%) pass");
  await expect(allRow).toContainText("Physical Memory Usage(%) not_judged");

  const warnRow = page.locator("tbody tr", { hasText: "pod-b|node-a" });
  await expect(warnRow).toBeVisible();
  await expect(warnRow).toContainText("warn");
  await expect(warnRow).toContainText("94.8");
  await warnRow.getByRole("button", { name: "查看证据" }).click();
  await expect(page.getByTestId("kpi046-evidence-value")).toHaveText("94.8");
  await expect(page.getByTestId("kpi046-evidence-path")).toContainText(".csv");
  await expect(page.getByText(/warn >= 90/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("kpi046-evidence-value")).toHaveCount(0);

  const failRow = page.locator("tbody tr", { hasText: "pod-c|node-a" });
  await expect(failRow).toBeVisible();
  await expect(failRow).toContainText("fail");
  await expect(failRow).toContainText("95.6");

  const unreliableRow = page.locator("tbody tr", { hasText: "pod-unreliable|node-a" });
  await expect(unreliableRow).toContainText("unreliable");
  await expect(page.locator('[aria-label="KPI 结果总览"]').locator(".kpi046-stat", { hasText: "匹配文件" })).toContainText("7");
});

test("新建标签并按标签筛选结果", async ({ page }) => {
  await login(page);
  await page.goto("/tags");
  await page.getByTestId("kpi046-tag-create-button").click();
  await page.getByLabel("标签名称").fill("E2E重点");
  await page.getByLabel("标签颜色").fill("#722ED1");
  await page.getByLabel("标签排序").fill("60");
  await page.getByRole("button", { name: "保存标签" }).click();
  await expect(page.locator("tbody tr", { hasText: "E2E重点" })).toBeVisible();

  await page.goto("/measurement-units");
  const podRow = page.locator('[data-testid^="kpi046-unit-row-"]', { hasText: "Pod Metric Unit" }).first();
  await podRow.getByRole("button", { name: /^指\s*标$/ }).click();
  const cpuRow = page.locator('[data-testid^="kpi046-metric-row-"]', { hasText: "CPU Usage(%)" });
  await expect(cpuRow).toBeVisible();
  await cpuRow.getByRole("button", { name: /^标\s*签$/ }).click();
  const tagModal = page.locator(".ant-modal", { hasText: "维护指标标签 · CPU Usage(%)" });
  await tagModal.locator(".ant-select").first().click();
  await page.locator('.ant-select-item-option[title="E2E重点"]').click();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "保存标签" }).click();
  await expect(cpuRow).toContainText("E2E重点");

  await page.goto("/tasks");
  const taskRow = page.locator("tr", { hasText: "KPI_046_Unit_Base_UMF_20261214" }).first();
  await taskRow.getByRole("button", { name: "详情" }).click();
  await expect(page.getByTestId("task-kpi-entry")).toBeVisible();
  await page.getByTestId("task-kpi-entry").getByRole("button", { name: "查看 KPI 巡检结果" }).click();
  await expect(page.getByRole("heading", { name: "KPI 巡检结果" })).toBeVisible();
  await page.locator(".kpi046-unit-card", { hasText: "Pod Metric Unit" }).click();
  await page.getByRole("combobox", { name: "按标签筛选" }).click();
  await page.locator('.ant-select-item-option[title="E2E重点"]').click();
  await expect(page.locator("tbody tr", { hasText: "CPU Usage(%)" }).first()).toBeVisible();
});
