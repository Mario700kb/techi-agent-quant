// v03.19.3 Research 012 protocol acceptance: the REAL dashboard in system Chrome (playwright-core), driven like the
// operator: sign in with password + TOTP, fill the campaign wizard, create and start the campaigns, inspect the saved
// configuration. ISOLATED and SYNTHETIC only (started by test_r012_browser_acceptance.py; never a production URL).
//
//   node r012_wizard.cjs <create|inspect> <config.json>
// config: {base, username, password, secret_b32, last_step, out, arms: [{name, information, seed}], keys: [...]}
// stdout (last line): JSON {keys: [...], ...}
"use strict";
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.env.TECHI_PLAYWRIGHT_CORE || "playwright-core");

const [mode, configPath] = process.argv.slice(2);
const cfg = JSON.parse(fs.readFileSync(configPath, "utf8"));
if (!/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(cfg.base)) throw new Error("isolated loopback URL only");
const out = cfg.out;
fs.mkdirSync(out, { recursive: true });
let lastStep = cfg.last_step;

function b32decode(s) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const c of s.replace(/=+$/, "")) bits += alphabet.indexOf(c).toString(2).padStart(5, "0");
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}
async function freshCode() { // a step never used before (the server accepts each step once)
  let step = Math.floor(Date.now() / 1000 / 30);
  while (step <= lastStep) { await new Promise((r) => setTimeout(r, 1000)); step = Math.floor(Date.now() / 1000 / 30); }
  lastStep = step;
  const msg = Buffer.alloc(8); msg.writeBigUInt64BE(BigInt(step));
  const mac = crypto.createHmac("sha1", b32decode(cfg.secret_b32)).update(msg).digest();
  const o = mac[mac.length - 1] & 0x0f;
  const n = ((mac[o] & 0x7f) << 24) | (mac[o + 1] << 16) | (mac[o + 2] << 8) | mac[o + 3];
  return String(n % 1e6).padStart(6, "0");
}
const shot = async (page, name, locator) => {
  const file = path.join(out, `${name}.png`);
  if (locator) await locator.screenshot({ path: file }); else await page.screenshot({ path: file, fullPage: true });
  return file;
};

async function signIn(page) {
  await page.goto(`${cfg.base}/research`);
  await page.getByLabel("Username").fill(cfg.username);
  await page.locator('input[type="password"]').fill(cfg.password);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Authenticator code").fill(await freshCode());
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL(/\/research/);
  await page.waitForLoadState("networkidle");
}
async function confirmReauth(page) {
  const form = page.getByRole("form", { name: "Confirm with password and code" });
  try { await form.waitFor({ timeout: 5000 }); } catch { return; } // inside the 5-minute reauth window: no dialog
  if (await form.getByLabel("Authenticator code").count()) {
    await form.locator('input[type="password"]').fill(cfg.password);
    await form.getByLabel("Authenticator code").fill(await freshCode());
  }
  await form.locator('button[type="submit"]').click();
  await form.waitFor({ state: "detached", timeout: 60000 });
}
async function setNumber(page, label, value) {
  const field = page.getByLabel(label, { exact: true });
  await field.fill(String(value));
}

async function fillWizard(page, arm, { floor = 780, protocol = "techi-mi-r012/4" } = {}) {
  await page.goto(`${cfg.base}/research/new`);
  await page.getByLabel("Campaign name").fill(arm.name);
  await page.getByRole("radio", { name: "Local Algorithmic Research" }).check();
  await page.getByRole("radio", { name: "Strategy Factory 2.2 · structured (recommended)" }).check();
  for (const [label, v] of [["Population size", 25], ["Generation limit", 5], ["Maximum unique evaluations", 125],
    ["Runtime limit (hours)", 2], ["Finalists", 5]]) await setNumber(page, label, v);
  await page.getByText("Advanced evolution settings").click();
  for (const [label, v] of [["Mutation rate", 0.6], ["Crossover rate", 0.3], ["Random immigrants share", 0.15], ["Niche cap", 0.25],
    ["Screening batch size", 100], ["Minimum trades (feasibility)", 40], ["Stagnation patience (generations)", 3]]) await setNumber(page, label, v);
  const ranges = page.getByLabel("London and New York opening ranges");
  if (await ranges.isChecked()) await ranges.uncheck();
  await page.locator(`input[name="information-level"][value="${arm.information}"]`).check();
  await page.getByTestId("wizard-eligibility-floor").fill(String(floor));
  await page.getByTestId("wizard-protocol").selectOption(protocol);
  await page.getByTestId("wizard-pairing-seed").fill(String(arm.seed));
}

async function create(browser) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
  await signIn(page);
  const files = [];
  // a refused configuration first: the wrong floor is shown and Create stays disabled (never repaired)
  await fillWizard(page, { name: "r012 refused floor", information: "price_only", seed: 12001 }, { floor: 500 });
  await page.getByRole("button", { name: "3. Datasets, costs and review" }).click();
  const disabled = await page.getByRole("button", { name: "Create campaign" }).isDisabled();
  const refusalText = await page.locator("body").innerText();
  files.push(await shot(page, "01_refused_floor_500"));
  const keys = [];
  for (const [i, arm] of cfg.arms.entries()) {
    await fillWizard(page, arm);
    if (i === 0) files.push(await shot(page, "02_wizard_randomness_controls", page.getByTestId("wizard-randomness")));
    await page.getByRole("button", { name: "2. AI agent and budget" }).click();
    await setNumber(page, "Maximum strategy versions", 5);
    await page.getByRole("button", { name: "3. Datasets, costs and review" }).click();
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: "Create campaign" }).waitFor();
    await page.waitForFunction(() => !document.body.innerText.includes("Checking"), null, { timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(1500); // the server validation of the last change (debounced)
    const ack = page.getByText("Accept: robustness unavailable", { exact: false });
    if (await ack.count()) { // the operator's explicit development-only declaration (the synthetic template reads the bar spread)
      await ack.first().click();
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(1500);
    }
    files.push(await shot(page, `03_review_${arm.information}`));
    if (await page.getByRole("button", { name: "Create campaign" }).isDisabled()) {
      await shot(page, `error_create_disabled_${arm.information}`);
      throw new Error(`Create campaign is disabled for ${arm.name}`);
    }
    const created = page.waitForResponse((r) => r.request().method() === "POST" && /\/api\/v1\/research\/campaigns$/.test(r.url()));
    await page.getByRole("button", { name: "Create campaign" }).click();
    await confirmReauth(page);
    const response = await created;
    const body = await response.json();
    if (!response.ok()) throw new Error(`create refused: ${JSON.stringify(body)}`);
    keys.push(body.key);
  }
  // start every arm from the campaign list (the reauth window of the creation covers it: no new code)
  await page.goto(`${cfg.base}/research`);
  await page.waitForLoadState("networkidle");
  for (const arm of cfg.arms) {
    const row = page.getByRole("row").filter({ hasText: arm.name });
    const started = page.waitForResponse((r) => r.request().method() === "POST" && /\/actions$/.test(r.url()));
    await row.getByRole("button", { name: "Start" }).click();
    await confirmReauth(page);
    const r = await started;
    if (!r.ok()) throw new Error(`start refused: ${r.status()}`);
  }
  await page.waitForLoadState("networkidle");
  files.push(await shot(page, "04_campaign_list_local_mode"));
  return { keys, files, refused_create_disabled: disabled,
    refused_problem_shown: refusalText.includes("common eligibility floor must be 780") };
}

async function inspect(browser) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
  await signIn(page);
  const files = [];
  const texts = {};
  for (const [i, arm] of cfg.arms.entries()) {
    await page.goto(`${cfg.base}/research`);
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: arm.name, exact: true }).click();
    const rnd = page.getByTestId("population-randomness");
    await rnd.waitFor({ timeout: 30000 });
    texts[cfg.keys[i]] = await rnd.innerText();
    files.push(await shot(page, `05_saved_configuration_${arm.information}`, page.getByTestId("population-panel")));
  }
  await page.goto(`${cfg.base}/research`);
  await page.waitForLoadState("networkidle");
  files.push(await shot(page, "06_campaign_list_after_run"));
  const list = await page.locator("table").first().innerText();
  return { files, randomness_text: texts, list_text: list };
}

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const result = mode === "create" ? await create(browser) : await inspect(browser);
    result.last_step = lastStep;
    console.log(JSON.stringify(result));
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
