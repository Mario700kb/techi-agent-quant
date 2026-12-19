// CH-2: the Scalping chart in system Chrome with the real mouse, against the ISOLATED synthetic app of
// test_charts_browser_acceptance.py (loopback only). stdout: JSON of what was drawn and selected.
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
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, hasTouch: true });
  const page = await context.newPage();
  const out = { problems: [], requests: { before: [], after: [] } };
  let phase = "before";
  page.on("pageerror", (e) => out.problems.push(`pageerror: ${e.message}`));
  page.on("response", (r) => { if (r.url().includes("/api/") && r.status() >= 500) out.problems.push(`${r.status()} ${new URL(r.url()).pathname}`); });
  page.on("request", (r) => { const u = new URL(r.url()); const t = u.searchParams.get("terminal"); if (u.pathname.includes("/market/") && page.url().includes("/charts/scalping") && t && !out.requests[phase].includes(t)) out.requests[phase].push(t); });
  await page.goto(`${cfg.base}/signals`);
  await page.locator('input[autocomplete="username"]').fill(cfg.username);
  await page.locator('input[type="password"]').fill(cfg.password);
  await page.locator('button[type="submit"]').click();
  await page.locator('input[autocomplete="one-time-code"]').fill(await code());
  await page.locator('button[type="submit"]').click();
  await page.locator('input[autocomplete="one-time-code"]').waitFor({ state: "detached", timeout: 20000 });
  await page.goto(`${cfg.base}/charts/scalping`);
  const region = page.getByRole("region", { name: "Scalping Experimental PAPER", exact: true });
  const marks = region.locator("[data-trade]");
  const drawn = async (prefix) => {
    await region.locator(`[data-trade^="${prefix}"]`).first().waitFor({ timeout: 20000 });
    return { trades: await marks.evaluateAll((all) => all.map((m) => m.getAttribute("data-trade"))) };
  };
  const pressed = async () => region.locator('[data-trade][aria-pressed="true"]').evaluateAll((all) => all.map((m) => m.getAttribute("data-trade"))[0] ?? null);
  await region.getByRole("button", { name: "M5", exact: true }).click(); // five hours fit
  out.ea_scalping = await drawn("s");
  await region.screenshot({ path: path.join(cfg.out, "binding-870.png") });
  // a label drawn over a mark must never take its click or tap (which label covers which mark changes with the minute)
  out.catching_labels = await region.locator("svg[role='group'] text").evaluateAll((all) => all.filter((x) => getComputedStyle(x).pointerEvents !== "none").map((x) => x.textContent));
  // the real mouse on the exit mark of a trade
  const centre = async (id) => { const b = await region.locator(`[data-trade-exit="${id}"], [data-trade="${id}"] circle, [data-trade="${id}"] rect`).last().boundingBox(); return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
  // what a click at the centre of every mark would really hit: the mark itself, whatever is drawn above it
  out.covered = [];
  for (const id of out.ea_scalping.trades) {
    const c = await centre(id);
    const hit = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.closest("[data-trade]")?.getAttribute("data-trade") ?? null, c);
    if (hit === null) out.covered.push(id);
  }
  out.clicked = out.ea_scalping.trades[0];
  let at = await centre(out.clicked);
  await page.mouse.click(at.x, at.y);
  await page.waitForFunction((id) => document.querySelector(`[data-trade="${id}"]`)?.getAttribute("aria-pressed") === "true", out.clicked, { timeout: 5000 }).catch(() => {});
  out.click = { selected: await pressed(), pressed: await region.locator(`[data-trade="${out.clicked}"]`).getAttribute("aria-pressed") };
  await page.mouse.click(...Object.values(await centre(out.clicked))); // again: cleared
  await page.waitForFunction(() => !document.querySelector('[data-trade][aria-pressed="true"]'), null, { timeout: 5000 }).catch(() => {});
  await page.touchscreen.tap(...Object.values(await centre(out.clicked)));
  await page.waitForFunction(() => document.querySelector('[data-trade][aria-pressed="true"]'), null, { timeout: 5000 }).catch(() => {});
  out.tap = await pressed();
  await page.touchscreen.tap(...Object.values(await centre(out.clicked))); // a fast second tap is a double tap: it keeps the selection
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  out.double_tap = await pressed();
  await region.getByRole("button", { name: "Clear selection" }).click();
  await page.waitForFunction(() => !document.querySelector('[data-trade][aria-pressed="true"]'), null, { timeout: 5000 });
  out.before_drag = await pressed();
  at = await centre(out.clicked); // a drag that starts on a mark moves the chart and selects nothing
  await page.mouse.move(at.x, at.y); await page.mouse.down(); await page.mouse.move(at.x + 60, at.y, { steps: 6 }); await page.mouse.up();
  out.drag_selected = await pressed();
  const stop = region.locator('[data-trade][tabindex="0"]').first();
  await stop.focus(); await page.keyboard.press("Enter");
  out.keyboard = (await pressed()) !== null;
  await page.keyboard.press("Enter");
  phase = "after"; // the other terminal, by its button
  await region.getByRole("button", { name: /361/ }).click();
  out.primary = await drawn("p");
  await region.screenshot({ path: path.join(cfg.out, "binding-361.png") });
  await region.getByRole("button", { name: /870/ }).click();
  await drawn("s");
  // a row of the earlier experiment brings its own terminal's candles
  await region.getByRole("row", { name: /Earlier experiment/ }).first().click();
  await drawn("p");
  out.row = { terminal: (await region.getByRole("button", { name: /361/ }).getAttribute("aria-pressed")) === "true" ? "primary" : "other", selected: await pressed() };
  await page.setViewportSize({ width: 390, height: 900 }); // the open page on a narrow window: it follows within a moment
  const fits = () => document.documentElement.scrollWidth - window.innerWidth <= 1;
  await page.waitForFunction(fits, null, { timeout: 5000 }).catch(async () => {
    const wide = await page.evaluate(() => [...document.querySelectorAll("main *")].filter((e) => e.getBoundingClientRect().right > window.innerWidth + 1).slice(0, 8).map((e) => `${e.tagName.toLowerCase()}.${String(e.className?.baseVal ?? e.className).slice(0, 60)}:${Math.round(e.getBoundingClientRect().width)}`));
    out.problems.push(`the page scrolls sideways at 390: ${wide.join(" | ")}`);
  });
  await browser.close();
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e.stack || e)); process.exit(1); });
