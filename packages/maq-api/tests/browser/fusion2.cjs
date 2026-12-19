// v03.23.0 AI Fusion 2.0 visual acceptance: the built dashboard in system Chrome against an ISOLATED synthetic app
// (started by test_fusion2_browser_acceptance.py; never a production URL). stdout: JSON {pages, problems}.
"use strict";
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.env.TECHI_PLAYWRIGHT_CORE || "playwright-core");
const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
if (!/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(cfg.base)) throw new Error("isolated loopback URL only");
fs.mkdirSync(cfg.out, { recursive: true });

async function code() {
  let step = Math.floor(Date.now() / 30000);
  while (step <= cfg.last_step) { await new Promise((r) => setTimeout(r, 500)); step = Math.floor(Date.now() / 30000); }
  const msg = Buffer.alloc(8); msg.writeBigUInt64BE(BigInt(step));
  const mac = crypto.createHmac("sha1", Buffer.from(cfg.secret_hex, "hex")).update(msg).digest();
  const o = mac[mac.length - 1] & 0x0f;
  return String((mac.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, "0");
}

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const problems = [];
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("response", (r) => { if (r.url().includes("/api/") && r.status() >= 500) problems.push(`${r.status()} ${new URL(r.url()).pathname}`); });
  await page.goto(`${cfg.base}/signals`);
  await page.locator('input[autocomplete="username"]').fill(cfg.username);
  await page.locator('input[type="password"]').fill(cfg.password);
  await page.locator('button[type="submit"]').click();
  await page.locator('input[autocomplete="one-time-code"]').fill(await code());
  await page.locator('button[type="submit"]').click();
  await page.locator('input[autocomplete="one-time-code"]').waitFor({ state: "detached", timeout: 20000 });
  await page.waitForTimeout(500);
  const pages = [];
  for (const { route, regions, name, width, dialog } of cfg.pages) {
    await page.setViewportSize({ width: width || 1440, height: 1000 });
    await page.goto(`${cfg.base}${route}`);
    await page.addStyleTag({ content: "header, nav { position: static !important; } @media (max-width: 767px) { nav { display: none !important; } }" }); // not over the captured regions
    if (dialog) { // a signal's decision steps
      const steps = page.getByRole("dialog").getByTestId("paper-path");
      await steps.waitFor({ timeout: 20000 });
      await page.waitForTimeout(400);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      if (wide > 1) problems.push(`${name}: the page scrolls sideways by ${wide}px`);
      await page.screenshot({ path: path.join(cfg.out, `${name}.png`) });
      pages.push({ file: `${name}.png`, label: "decision steps", height: Math.round((await steps.boundingBox()).height) });
    }
    for (const label of regions) {
      const region = page.getByRole("region", { name: label, exact: true });
      try { await region.waitFor({ timeout: 20000 }); } catch (e) {
        await page.screenshot({ path: path.join(cfg.out, `failed-${name}.png`) });
        throw new Error(`${name}: no region "${label}"; ${problems.join("; ")}; ${e.message}`);
      }
      await page.waitForTimeout(400);
      const box = await region.boundingBox();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      if (overflow > 1) problems.push(`${name}: the page scrolls sideways by ${overflow}px at ${width || 1440}`);
      const file = `${name}-${regions.indexOf(label) + 1}.png`;
      await region.screenshot({ path: path.join(cfg.out, file) });
      pages.push({ file, label, height: Math.round(box.height) });
    }
  }
  await browser.close();
  console.log(JSON.stringify({ pages, problems }));
})().catch((e) => { console.error(e); process.exit(1); });
