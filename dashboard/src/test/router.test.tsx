import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { routerApi } from "../api/client";
import type { RouterStatus } from "../api/types";
import { NAV_GROUPS } from "../components/Layout";
import routerFixture from "./fixtures/router.json";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

// The English list of pages.test.tsx and the Albanian list of i18n.test.tsx.
const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;
const FORBIDDEN_SQ = /\b(bli|shit|urdhër|ekzekuto|vendos urdhër|mbyll pozicionin|aktivizo tregtimin|zhblloko)\b/i;

/** The router fixture captured from the API (test_strategy_router.py), outside any reauth window. */
function routerStatus(): RouterStatus {
  const data = JSON.parse(JSON.stringify(routerFixture)) as RouterStatus;
  data.reauth_expires_at = null;
  return data;
}

function outcome(status: RouterStatus) {
  const s = status.strategies[0]!;
  return { accepted: true, created: true, mode: "disabled", version_id: s.version_id, gateway_id: "primary", reasons: [], assignment: s.assignment, audit_event_id: 7 };
}

function albanian(): Scenario {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
  return data;
}

describe("Strategy Router", () => {
  it("is in the navigation under DEMO Trading, with MT5 and the terminals", () => {
    const infra = NAV_GROUPS.find((g) => g.group === "DEMO Trading")!;
    const paths = infra.items.map((i) => i.to);
    expect(paths).toEqual(["/mt5", "/terminals", "/router"]);
    expect(infra.items.find((i) => i.to === "/router")!.label).toBe("Strategy Router");
  });

  it("shows the gateway, the locks, and an incompatible, unqualified strategy", async () => {
    mockApi(scenarios.loaded, { router: routerStatus() });
    renderApp("/router");
    const gateway = await screen.findByRole("region", { name: "Gateway" });
    expect(within(gateway).getByText("MetaQuotes-Demo")).toBeInTheDocument();
    const locks = screen.getByRole("region", { name: "Execution locks" });
    expect(within(locks).getByText("BROKER_WRITES_LOCKED")).toBeInTheDocument();
    expect(within(locks).getByText("LOCKED")).toBeInTheDocument();
    expect(screen.getAllByText("Execution locks are enabled").length).toBeGreaterThan(0);
    expect(screen.getAllByText("INCOMPATIBLE").length).toBeGreaterThan(0);
    expect(screen.getAllByText("NOT QUALIFIED 0/3").length).toBeGreaterThan(0);
    const card = screen.getByRole("region", { name: /^Router strategy SF-XAU-M5-MOM-001/ });
    expect(within(card).getByText("Hold-out evaluated and passed")).toBeInTheDocument();
    expect(within(card).getByText(/^INCOMPATIBLE: the evidence is from/)).toBeInTheDocument();
  });

  it("offers no enabled activation: every other mode is disabled with the lock reason", async () => {
    mockApi(scenarios.loaded, { router: routerStatus() });
    renderApp("/router");
    const card = await screen.findByRole("region", { name: /^Router strategy / });
    for (const label of ["PAPER shadow", "DEMO manual", "DEMO automatic"]) {
      const button = within(card).getByRole("button", { name: label });
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("title", "Execution locks are enabled");
    }
    const enabled = screen.queryAllByRole("button").filter((b) => !(b as HTMLButtonElement).disabled);
    for (const button of enabled) {
      expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
      expect(button.textContent ?? "").not.toMatch(/paper shadow|demo manual|demo automatic/i);
    }
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("keeps every activation disabled even if the server ever reported the locks lifted", async () => {
    const status = routerStatus();
    status.locks = { ...status.locks, broker_writes_locked: false, manual_demo_writes_enabled: true, activation_available: true, activation_blocked_reason: null };
    for (const s of status.strategies) s.blocked = { paper_shadow: [], demo_manual: [], demo_auto: [] };
    mockApi(scenarios.loaded, { router: status });
    renderApp("/router");
    const card = await screen.findByRole("region", { name: /^Router strategy / });
    for (const label of ["PAPER shadow", "DEMO manual", "DEMO automatic"]) {
      expect(within(card).getByRole("button", { name: label })).toBeDisabled();
    }
  });

  it("records a DISABLED assignment with a reason, password and code (and nothing else)", async () => {
    const status = routerStatus();
    const { calls } = mockApi(scenarios.loaded, { router: status, "router/assignments": outcome(status) });
    renderApp("/router");
    const form = await screen.findByRole("form", { name: /^Record assignment for / });
    const submit = within(form).getByRole("button", { name: "Record DISABLED assignment" });
    expect(submit).toBeDisabled(); // a reason is required
    await userEvent.type(within(form).getByLabelText("Reason"), "parked until the hold-out is evaluated");
    await userEvent.click(submit);
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Password"), "operator-password-1");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record DISABLED" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/router/assignments")).toBe(true));
    const posts = calls.filter((c) => c.method === "POST" && c.url.startsWith("/api/v1/router"));
    expect(posts).toHaveLength(1);
    expect(posts[0]!.body).toEqual({
      version_id: status.strategies[0]!.version_id, mode: "disabled", reason: "parked until the hold-out is evaluated",
      password: "operator-password-1", code: "123456",
    });
    expect(posts[0]!.headers["X-CSRF-Token"]).toBe("csrf-test-token");
  });

  it("has no client function that could request another mode", () => {
    expect(Object.keys(routerApi).sort()).toEqual(["recordDisabled", "status"]);
  });

  it("shows the page in Albanian without an order-like button", async () => {
    mockApi(albanian(), { router: routerStatus() });
    renderApp("/router");
    expect((await screen.findAllByText("Router-i i strategjive")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Bllokimet e ekzekutimit janë aktive").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Regjistro caktim të ÇAKTIVIZUAR" })).toBeInTheDocument();
    for (const button of screen.queryAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(FORBIDDEN_SQ);
    }
  });
});
