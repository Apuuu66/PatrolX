import { expect, test } from "@playwright/test";

test("宽屏 Windows 下主内容紧跟左侧导航且保持最大宽度约束", async ({ page }) => {
  await page.setViewportSize({ width: 2560, height: 1440 });
  await page.goto("/");

  const shell = page.locator(".app-content > .app-shell-inner");
  await expect(shell).toBeVisible();

  const layout = await page.evaluate(() => {
    const sider = document.querySelector(".app-sider");
    const header = document.querySelector(".app-shell-header");
    const inner = document.querySelector(".app-content > .app-shell-inner");
    const rect = (node: Element | null) => node?.getBoundingClientRect() ?? null;
    const siderRect = rect(sider);
    const innerRect = rect(inner);
    const headerRect = rect(header);
    return {
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      siderRight: siderRect?.right ?? 0,
      contentLeft: innerRect?.left ?? 0,
      headerLeft: headerRect?.left ?? 0,
      contentWidth: innerRect?.width ?? 0,
    };
  });

  expect(layout.scrollWidth).toBeLessThanOrEqual(layout.clientWidth);
  expect(layout.contentWidth).toBeLessThanOrEqual(1600);
  expect(layout.headerLeft).toBe(layout.contentLeft);
  // shell 与导航间最多保留 app-content 的 24px 内边距，不允许宽屏居中造成的额外空白。
  expect(layout.contentLeft - layout.siderRight).toBeLessThanOrEqual(24);
});
