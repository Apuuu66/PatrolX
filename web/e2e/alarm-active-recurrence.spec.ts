import { expect, test } from "@playwright/test";

const TASK_ID = "task-alarm-active-recurrence-e2e";

function collectPageErrors(page: import("@playwright/test").Page) {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const apiErrors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("response", (response) => {
    if (response.url().includes("/api/") && response.status() >= 400) {
      apiErrors.push(`${response.status()} ${response.url()}`);
    }
  });
  return { consoleErrors, pageErrors, apiErrors };
}

test("从任务详情区分未清除活动风险与反复上报风险", async ({ page }) => {
  const { consoleErrors, pageErrors, apiErrors } = collectPageErrors(page);
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto(`/tasks/${TASK_ID}`);
  const attention = page.getByTestId("attention-panel");
  await expect(attention).toContainText("未清除告警巡检");
  await expect(attention).toContainText("告警反复上报巡检");

  await attention.getByText("未清除告警巡检", { exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${TASK_ID}/rules/alarm\\.active_state$`));
  await expect(page.getByText("规则编码：alarm.active_state")).toBeVisible();

  await expect(page.getByTestId("alarm-rule-overview")).toContainText(
    "仍有 2 条告警未清除（2 组）",
  );
  await expect(page.getByTestId("alarm-active-clusters")).toContainText("NTP 同步失败");
  await expect(page.getByTestId("alarm-active-clusters")).toContainText("P1 · 紧急");
  await expect(page.getByTestId("alarm-active-clusters")).toContainText("pod-umf-9");
  await expect(page.getByTestId("alarm-active-severity")).toContainText("紧急 CRITICAL");
  await expect(page.getByTestId("alarm-active-severity")).toContainText("严重 HIGH");

  await page.goto(`/tasks/${TASK_ID}`);
  await page.getByTestId("attention-panel").getByText("告警反复上报巡检", { exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${TASK_ID}/rules/alarm\\.recurrence$`));
  await expect(page.getByText("规则编码：alarm.recurrence")).toBeVisible();

  await expect(page.getByTestId("alarm-rule-overview")).toContainText(
    "反复上报高度集中：NTP 同步失败 重复 32 次",
  );
  await expect(page.getByTestId("alarm-recurrence-priority")).toContainText("P0");
  await expect(page.getByTestId("alarm-recurrence-priority")).toContainText("NTP 同步失败");
  await expect(page.getByTestId("alarm-recurrence-concentration")).toContainText("上报量集中度");
  await expect(page.getByTestId("alarm-recurrence-concentration")).toContainText("32 · 72.7%");

  const recurrenceTypes = page.getByTestId("alarm-recurrence-types");
  await expect(recurrenceTypes).toContainText("iBMC 连接失败");
  await expect(recurrenceTypes).toContainText("快速复发");
  await expect(recurrenceTypes).toContainText("Reset Cleared");
  await expect(page.getByText("Reset Cleared 不代表稳定恢复", { exact: true })).toBeVisible();

  expect(pageErrors).toEqual([]);
  expect(apiErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
