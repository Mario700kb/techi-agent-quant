// Browser smoke of the BUILT dashboard (change class A). It serves dist/ and answers /api/v1/* from the synthetic fixture the unit tests use, so
// there is no backend, account or credential. It fails on an uncaught error, a console error, a blank page or an API write.
//   npm run build && npm run smoke        (uses the installed Google Chrome; TECHI_SMOKE_CHANNEL picks another channel)
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const root = fileURLToPath(new URL("..", import.meta.url));
const dist = join(root, "dist");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2" };
const ROUTES = ["/", "/research", "/executions", "/strategies"];
const LIMIT_MS = 30_000;

const data = JSON.parse(await readFile(join(root, "src/test/fixtures/loaded.json"), "utf8"));
const later = new Date(Date.now() + 3_600_000).toISOString();
data["auth/status"] ??= { auth_configured: true, stage: "full" };
data["auth/session"] ??= {
  stage: "full", operator: { username: "operator", role: "admin", totp_enrolled: true }, csrf_token: "synthetic", expires_at: later, absolute_expires_at: later,
  credential_store: { available: true, reason: null }, recovery_codes_remaining: 10, enrolment_expires_at: null, reauth_expires_at: null,
};
const writes = [];

const server = createServer(async (request, response) => {
  const url = new URL(request.url, "http://127.0.0.1");
  const send = (status, type, body) => response.writeHead(status, { "Content-Type": type }).end(body);
  if (url.pathname.startsWith("/api/")) {
    if (request.method !== "GET") writes.push(`${request.method} ${url.pathname}`);
    const answer = data[url.pathname.replace(/^\/api\/v1\//, "")];
    return answer === undefined ? send(404, "application/json", '{"detail":"not in the synthetic fixture"}') : send(200, "application/json", JSON.stringify(answer));
  }
  const file = normalize(join(dist, decodeURIComponent(url.pathname)));
  try {
    if (!file.startsWith(dist) || !extname(file)) throw new Error("application route");
    return send(200, TYPES[extname(file)] ?? "application/octet-stream", await readFile(file));
  } catch {
    return send(200, "text/html", await readFile(join(dist, "index.html")));
  }
});
await new Promise((done) => server.listen(0, "127.0.0.1", done));
const base = `http://127.0.0.1:${server.address().port}`;

const problems = [];
const browser = await chromium.launch({ channel: process.env.TECHI_SMOKE_CHANNEL ?? "chrome" });
try {
  for (const route of ROUTES) {
    const page = await browser.newPage();
    page.on("pageerror", (error) => problems.push(`${route}: uncaught ${error.message}`));
    page.on("console", (message) => {
      // an endpoint the fixture does not hold answers 404; the browser logs that line itself, the page handles it
      if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) problems.push(`${route}: console ${message.text()}`);
    });
    await page.goto(base + route, { waitUntil: "domcontentloaded", timeout: LIMIT_MS });
    try {
      await page.locator("main h1").first().waitFor({ timeout: LIMIT_MS });
      await page.waitForTimeout(500); // the queries of the page have answered and rendered
      const text = (await page.locator("main").innerText()).trim();
      if (text.length < 40) problems.push(`${route}: the page is almost empty`);
      console.log(`ok ${route}: ${(await page.locator("main h1").first().innerText()).trim()}`);
    } catch (error) {
      problems.push(`${route}: no page heading (${String(error.message).split("\n")[0]})`);
    }
    await page.close();
  }
} finally {
  await browser.close();
  server.close();
}
if (writes.length) problems.push(`the page wrote to the API by itself: ${writes.join(", ")}`);
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
