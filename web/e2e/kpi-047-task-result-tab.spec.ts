import { expect, test, type Page } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { resolveEvidenceRoot } from "./evidence-root";

/**
 * 047 用户路径：KPI 规则详情承载结构化结果入口，
 * 配置测量单元资产后直接查看概览、告警、趋势与多单元状态。
 */
const RUN_ROOT = path.join(resolveEvidenceRoot({ create: false }), "e2e", "kpi046");
const HARNESS_PATH = path.join(RUN_ROOT, "harness.json");

type Harness = { fixture_047: string };
type Unit = { unit_id: string; unit_code: string; name_en: string };
type Metric = {
  metric_id: string;
  column_name: string;
  display_name: string;
  ignored: boolean;
  key: boolean;
};

async function pickOption(page: Page, label: string, option: string): Promise<void> {
  const select = page.locator(".ant-form-item").filter({ hasText: label }).locator(".ant-select");
  const optionLocator = page.locator(
    `.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option[title="${option}"]`,
  );
  await select.click();
  await optionLocator.click();
}

async function login(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("button", { name: /^登\s*录$/ }).first().click();
  await page.getByLabel("用户名").fill("e2e-admin");
  await page.getByLabel("密码").fill("e2e-admin-123");
  await page.locator(".ant-modal").getByRole("button", { name: /^登\s*录$/ }).click();
  await expect(page.getByText("e2e-admin")).toBeVisible();
}

async function assignKpiRule(page: Page): Promise<void> {
  await page.goto("/inspectors");
  const row = page.locator("tr", { hasText: "kpi.measurement_units" }).first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "编辑归属" }).click();
  const modal = page.locator(".ant-modal", { hasText: "编辑规则归属" });
  const umfCheckbox = modal.getByRole("checkbox", { name: "UMF" });
  if (!(await umfCheckbox.isChecked())) {
    await umfCheckbox.click();
  }
  await modal.getByRole("button", { name: "保存归属" }).click();
  await expect(modal).toBeHidden();
  await expect(row).toContainText("UMF");
}

async function openTaskByName(page: Page, name: string): Promise<string> {
  await page.goto("/tasks");
  const row = page.locator("tr", { hasText: name }).first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "详情" }).click();
  await expect(page.getByText("kpi.measurement_units")).toBeVisible();
  return new URL(page.url()).pathname.split("/").pop() ?? "";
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
  await expect(taskRow).toBeVisible({ timeout: 90_000 });
  await expect(
    taskRow.getByText("执行中").or(taskRow.getByText("排队中")),
  ).toHaveCount(0, { timeout: 90_000 });
  await expect(taskRow.getByText("已完成")).toBeVisible({ timeout: 90_000 });
}

async function apiJson<T>(
  page: Page,
  pathName: string,
  init: { method?: "GET" | "POST" | "PATCH" | "PUT"; body?: unknown } = {},
): Promise<T> {
  const token = await page.evaluate(() => localStorage.getItem("patrolx_token"));
  const response = await page.request.fetch(pathName, {
    method: init.method ?? "GET",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    data: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  expect(response.status(), await response.text()).toBe(200);
  return (await response.json()) as T;
}

async function findUnit(page: Page, name: string): Promise<Unit | undefined> {
  const response = await apiJson<{ items: Unit[] }>(
    page,
    `/api/v1/kpi/units?keyword=${encodeURIComponent(name)}&page_size=100`,
  );
  return response.items.find((item) => item.name_en === name);
}

async function ensureUnit(page: Page, name: string): Promise<Unit> {
  const existing = await findUnit(page, name);
  if (existing) return existing;

  const candidates = await apiJson<{
    items: Array<{ name_norm: string; display_name: string }>;
  }>(
    page,
    `/api/v1/kpi/candidates?status=pending&keyword=${encodeURIComponent(name)}&page_size=100`,
  );
  const candidate = candidates.items.find((item) => item.display_name === name);
  expect(candidate, `缺少候选测量单元 ${name}`).toBeTruthy();
  const confirmed = await apiJson<{ unit: Unit }>(
    page,
    `/api/v1/kpi/candidates/${encodeURIComponent(candidate!.name_norm)}/confirm`,
    {
      method: "POST",
      body: {
        mode: "create",
        unit_code: candidate!.name_norm.replace(/\s+/g, "_").toLowerCase(),
        name_en: candidate!.display_name,
        network_element_types: ["UMF"],
        actor: "e2e-admin",
      },
    },
  );
  return confirmed.unit;
}

async function unitMetrics(page: Page, unit: Unit): Promise<Metric[]> {
  const response = await apiJson<{ items: Metric[] }>(
    page,
    `/api/v1/kpi/units/${encodeURIComponent(unit.unit_id)}/metrics?page_size=200`,
  );
  return response.items;
}

async function configureMetric(
  page: Page,
  metric: Metric,
  config: {
    comparison?: "above" | "below";
    warn?: number | null;
    fail?: number | null;
    key?: boolean;
    ignored?: boolean;
  },
): Promise<void> {
  if (config.comparison) {
    await apiJson(page, `/api/v1/kpi/metrics/${encodeURIComponent(metric.metric_id)}/threshold`, {
      method: "PUT",
      body: {
        comparison: config.comparison,
        warn_value: config.warn ?? null,
        fail_value: config.fail ?? null,
        actor: "e2e-admin",
      },
    });
  }
  if (config.key !== undefined || config.ignored !== undefined) {
    await apiJson(page, `/api/v1/kpi/metrics/${encodeURIComponent(metric.metric_id)}`, {
      method: "PATCH",
      body: {
        key: config.key,
        ignored: config.ignored,
        actor: "e2e-admin",
      },
    });
  }
}

test("KPI 规则详情支持概览与趋势", async ({ page }) => {
  expect(existsSync(HARNESS_PATH), "047 E2E harness 必须由后端 launcher 生成").toBe(true);
  const harness = JSON.parse(readFileSync(HARNESS_PATH, "utf-8")) as Harness;
  expect(existsSync(harness.fixture_047)).toBe(true);

  await login(page);
  await assignKpiRule(page);
  const taskName = path.basename(harness.fixture_047).replace(/\.zip$/i, "");

  await page.goto("/tasks");
  await page.locator("header").getByRole("button", { name: "上传数据包" }).click();
  await page.setInputFiles('input[type="file"]', harness.fixture_047);
  await pickOption(page, "省份", "上海");
  await pickOption(page, "运营商", "电信");
  await pickOption(page, "网元类型", "UMF");
  await expect(page.getByTestId("upload-precheck")).toHaveAttribute("data-precheck-valid", "true");
  await page.getByRole("button", { name: "提交巡检" }).click();
  await expect(page.locator(".ant-modal")).toHaveCount(0, { timeout: 30_000 });

  const taskId = await openTaskByName(page, taskName);
  expect(taskId).toBeTruthy();

  const callUnit = await ensureUnit(page, "Call Session 5 0");
  const mediaUnit = await ensureUnit(page, "Media Metric Unit");
  await rerunAndWait(page, taskName);

  const callMetrics = await unitMetrics(page, callUnit);
  const mediaMetrics = await unitMetrics(page, mediaUnit);
  const metricByName = (metrics: Metric[], name: string): Metric => {
    // 046 与 047 共用隔离后端；同一测量单元的归一化指标身份不重复登记，
    // 若既有任务先登记了无计量单位版本，则复用该指标并只调整当前任务配置。
    const base = name.replace(/\s*\([^)]*\)\s*$/, "").trim().toLowerCase();
    const metric =
      metrics.find((item) => item.column_name === name) ??
      metrics.find(
        (item) =>
          item.column_name.trim().toLowerCase() === base ||
          item.display_name.trim().toLowerCase() === base,
      );
    expect(metric, `缺少指标 ${name}`).toBeTruthy();
    return metric!;
  };

  const callRequestsMetric = metricByName(callMetrics, "Call Requests(times)");
  await configureMetric(page, callRequestsMetric, {
    comparison: "above",
    warn: 800,
    fail: 1000,
    key: true,
  });
  await configureMetric(page, metricByName(callMetrics, "Call Success Rate(%)"), {
    comparison: "below",
    warn: 99.9,
    fail: 99,
    key: true,
  });
  await configureMetric(page, metricByName(callMetrics, "Call Failure Responses(times)"), {
    comparison: "above",
    warn: null,
    fail: 1,
  });
  await configureMetric(page, metricByName(callMetrics, "Unused DC Requests(times)"), {
    ignored: true,
  });
  await configureMetric(page, metricByName(mediaMetrics, "Media Success Rate(%)"), {
    comparison: "below",
    warn: 99.5,
    fail: 99,
  });

  await rerunAndWait(page, taskName);
  await openTaskByName(page, taskName);

  await page.locator("tr", { hasText: "kpi.measurement_units" }).getByRole("button", { name: "详情" }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${taskId}/rules/kpi.measurement_units`));
  await expect(page.getByTestId("task-kpi-panel")).toBeVisible();
  await expect(page.getByTestId("task-kpi-entry")).toHaveCount(0);
  const conclusion = page.getByTestId("kpi-conclusion-bar");
  await expect(conclusion).toContainText("2 个指标失败、1 个指标告警");
  await expect(conclusion).toContainText("失败 2 / 判定 4");
  await expect(conclusion).toContainText("告警 1 / 判定 4");
  await expect(conclusion).toContainText("不可靠 2 / 195");

  await expect(page.getByTestId("kpi-unit-switch")).toContainText("Call Session 5 0");
  await expect(page.getByTestId("kpi-unit-switch")).toContainText("Media Metric Unit");
  await page.locator('[data-testid="kpi-unit-switch"] button', { hasText: "Call Session 5 0" }).click();
  await expect(
    page.locator('[data-testid="kpi-unit-switch"] .ant-btn-primary', { hasText: "Call Session 5 0" }),
  ).toBeVisible();

  const alerts = page.getByTestId("kpi-alerts-section");
  await expect(alerts).toBeVisible();
  await expect(alerts.getByRole("row", { name: /Call Requests/ })).toBeVisible();
  await expect(alerts.getByRole("row", { name: /Call Success Rate\(%\)/ })).toBeVisible();
  await expect(alerts.getByRole("row", { name: /Media Success Rate\(%\)/ })).toBeVisible();

  await expect(page.getByTestId("task-kpi-panel")).toContainText("Call Requests");
  await expect(page.getByTestId("task-kpi-panel")).toContainText("Call Success Rate(%)");
  await expect(page.locator("tbody tr", { hasText: "Unused DC Requests(times)" })).toHaveCount(0);

  await alerts.getByTestId(`kpi-alert-trend-${callRequestsMetric.metric_id}`).click();
  await expect(page).toHaveURL(/kpiView=trend/);
  await expect(page).toHaveURL(new RegExp(`unit=${callUnit.unit_code}`));
  await expect(page).toHaveURL(/metric=/);
  await expect(page.getByTestId("kpi-trend-view")).toBeVisible();
  await expect(page.getByTestId("kpi-trend-chart")).toBeVisible();
  await expect(page.getByTestId("kpi-daily-health")).toBeVisible();
  await expect(page.getByTestId("kpi-daily-summary")).toBeVisible();

  await page.reload();
  await expect(page).toHaveURL(/kpiView=trend/);
  await expect(page.getByTestId("kpi-trend-view")).toBeVisible();

  await page.locator('[data-testid="kpi-unit-switch"] button', { hasText: "Media Metric Unit" }).click();
  await expect(page).toHaveURL(new RegExp(`unit=${mediaUnit.unit_code}`));
  await expect(page.getByTestId("kpi-trend-view")).toBeVisible();

  await page.reload();
  await expect(page).toHaveURL(new RegExp(`unit=${mediaUnit.unit_code}`));
  await expect(page.locator('[data-testid="kpi-unit-switch"] .ant-btn-primary', { hasText: "Media Metric Unit" })).toBeVisible();
  await expect(page.getByTestId("kpi-trend-view")).toBeVisible();
});

test("访客可直接查看 KPI 规则详情", async ({ page }) => {
  expect(existsSync(HARNESS_PATH), "047 E2E harness 必须由后端 launcher 生成").toBe(true);
  const harness = JSON.parse(readFileSync(HARNESS_PATH, "utf-8")) as Harness;
  const taskName = path.basename(harness.fixture_047).replace(/\.zip$/i, "");
  const taskId = `task-${taskName.toLowerCase()}`;

  await page.goto(`/tasks/${taskId}/rules/kpi.measurement_units`);
  await expect(page.getByTestId("task-kpi-panel")).toBeVisible();
  await expect(page.getByTestId("kpi-conclusion-bar")).toBeVisible();
  await expect(page.getByText("登录后查看 KPI 巡检结果")).toHaveCount(0);
});
