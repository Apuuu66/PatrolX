// 用 web/ 中已安装的 Playwright 把效果图 HTML 渲染为 PNG。运行（在 web/ 目录）：node ../specs/046-unit-base-data/assets/shoot.mjs
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import path from "node:path";
import fs from "node:fs";

const here = path.dirname(new URL(import.meta.url).pathname);
const root = path.resolve(here, "../../..");
const require = createRequire(path.join(root, "web/package.json"));
const { chromium } = require("playwright");

const files = fs.readdirSync(here).filter((f) => f.endsWith(".html")).sort();
const browser = await chromium.launch();
const errors = [];
for (const f of files) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  page.on("pageerror", (e) => errors.push(`${f}: ${e.message}`));
  await page.goto(pathToFileURL(path.join(here, f)).href);
  await page.waitForTimeout(150);
  const out = path.join(here, f.replace(/\.html$/, ".png"));
  if (f.startsWith("00-")) {
    const h = await page.evaluate(() => document.documentElement.scrollHeight);
    await page.setViewportSize({ width: 1464, height: h });
    await page.waitForTimeout(100);
    await page.screenshot({ path: out, fullPage: true });
  } else {
    const overflow = await page.evaluate(() => {
      const c = document.querySelector(".content");
      return c ? c.scrollHeight - c.clientHeight : 0;
    });
    if (overflow > 1) errors.push(`${f}: content overflow ${overflow}px`);
    await page.screenshot({ path: out });
  }
  await page.close();
  console.log("ok", f);
}
await browser.close();
if (errors.length) { console.log("WARN\n" + errors.join("\n")); process.exit(1); }
