import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NAV_GROUPS } from "../components/Layout";
import { translate } from "../lib/i18n";
import { statusStyle } from "../lib/status";
import eaFixture from "./fixtures/ea.json";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;
const FORBIDDEN_SQ = /\b(bli|shit|urdhër|ekzekuto|vendos urdhër|mbyll pozicionin|aktivizo tregtimin|zhblloko)\b/i;

function ea(): Scenario {
  return JSON.parse(JSON.stringify(eaFixture)) as Scenario;
}

function outcome(action: string) {
  return { action, delivered: true, effects: { new_entries: "blocked", positions: "closed_now" }, gateway: { status: 201 },
    event: { id: 9, action, outcome: "delivered", seq: 2, digest: "d".repeat(64), file_id: "c".repeat(32), assignment_id: 1,
      valid_until: null, requested_by: "op", reason: "x", created_at: "2026-11-26T02:00:00Z", details: {} } };
}

function albanian(): Scenario {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
  return data;
}

describe("Trading Control Center", () => {
  it("is the first link of PAPER & DEMO (the portfolios), before the trading terminal (F9)", () => {
    const monitor = NAV_GROUPS.find((g) => g.group === "PAPER & DEMO")!;
    const paths = monitor.items.map((i) => i.to);
    expect(paths).toEqual(["/control", "/trading", "/charts/intraday", "/terminals"]); // CH-2: the trading charts sit next to the terminal
  });

  it("shows the status bar, the separated modes and the selected portfolio", async () => {
    mockApi(scenarios.loaded, ea());
    renderApp("/control");
    const bar = await screen.findByRole("region", { name: "Trading status" });
    expect(within(bar).getByText(/Sim-Demo · \*+361 · Raw Trading Ltd/)).toBeInTheDocument();
    expect(within(bar).getByText("BROKER WRITES LOCKED")).toBeInTheDocument();
    expect(within(bar).getByText("signing ready")).toBeInTheDocument();
    const modes = within(bar).getByLabelText("Trading modes");
    for (const label of ["AI FUSION PAPER", "EXPERIMENTAL STRATEGY PAPER", "QUALIFIED STRATEGY PAPER", "DEMO · LOCKED", "REAL · UNAVAILABLE"]) {
      expect(within(modes).getByText(label)).toBeInTheDocument();
    }
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).getAllByText("RUNNING").length).toBeGreaterThan(0);
    expect(within(panel).getByText("not qualification")).toBeInTheDocument();
    expect(within(panel).getByText(/volume_below_minimum/)).toBeInTheDocument();
    expect(await within(panel).findByText("2,670.00")).toBeInTheDocument(); // the open virtual position's TP
    expect(await screen.findByText("+150.00")).toBeInTheDocument(); // a closed virtual trade
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("emergency stop needs a confirmation with a reason but no code, and says positions close now", async () => {
    const { calls } = mockApi(scenarios.loaded, { ...ea(), "ea/portfolios/exp-c07-06/control": outcome("emergency_stop") });
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    await userEvent.click(within(panel).getByRole("button", { name: /Emergency stop/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("No new entries and every virtual position is closed now")).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Password")).not.toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: "Emergency stop" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Reason"), "spread spike");
    await userEvent.click(confirm);
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/ea/portfolios/exp-c07-06/control"))).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/control"))!;
    expect(post.body).toEqual({ action: "emergency_stop", reason: "spread spike" });
  });

  it("start asks for the reason, then the password and code (reauth)", async () => {
    const { calls } = mockApi(scenarios.loaded, { ...ea(), "ea/portfolios/exp-c07-06/control": { ...outcome("start"), effects: { new_entries: "allowed", positions: "managed" } } });
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    await userEvent.click(within(panel).getByRole("button", { name: /^Start$/ }));
    let dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Reason"), "new session");
    await userEvent.click(within(dialog).getByRole("button", { name: "Start" }));
    dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Password"), "pw");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Start" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/control"))).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/control"))!;
    expect(post.body).toEqual({ action: "start", reason: "new session", password: "pw", code: "123456" });
  });

  it("a qualified portfolio without an eligible version cannot be started", async () => {
    mockApi(scenarios.loaded, ea());
    renderApp("/control");
    await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    await userEvent.click(screen.getByText("qual-1"));
    const panel = await screen.findByRole("region", { name: "Portfolio qual-1" });
    expect(within(panel).getByText(/No version is eligible for qualified PAPER/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: /^Start$/ })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: /Emergency stop/ })).toBeDisabled();
    expect(within(panel).getByText("No EA telemetry for this portfolio yet")).toBeInTheDocument();
  });

  it("shows no telemetry and no portfolio honestly", async () => {
    const data = ea();
    (data.ea as { portfolios: unknown[] }).portfolios = [];
    mockApi(scenarios.empty, data);
    renderApp("/control");
    expect((await screen.findAllByText("No EA portfolio yet")).length).toBeGreaterThan(0);
  });

  it("is fully Albanian in sq, with no order wording", async () => {
    mockApi(albanian(), ea());
    renderApp("/control");
    const bar = await screen.findByRole("region", { name: "Gjendja e tregtimit" });
    expect(within(bar).getByText("SHKRIMET TE BROKERI TË BLLOKUARA")).toBeInTheDocument();
    expect(within(bar).getByText("PAPER EKSPERIMENTAL I STRATEGJISË")).toBeInTheDocument();
    expect(within(bar).getByText("REAL · E PADISPONUESHME")).toBeInTheDocument();
    const panel = await screen.findByRole("region", { name: "Portofoli exp-c07-06" });
    expect(within(panel).getByRole("button", { name: /Ndalim emergjence/ })).toBeInTheDocument();
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN_SQ);
  });
});

describe("broker link state labels", () => {
  it("calls the stale link 'no fresh quotes', not 'old'", () => {
    expect(statusStyle("stale").label).toBe("No fresh quotes");
    expect(translate("sq", statusStyle("stale").label)).toBe("Pa kuota të freskëta");
  });
});

describe("UI-1 inert states and manifest expiry (A7-08, A7-10)", () => {
  function withBridge(writable: boolean, refusal: string | null): Scenario {
    const data = ea() as Record<string, any>;
    data.ea.gateway.ea_bridge.writable = writable;
    if (data.ea.gateway.ea_bridge.bridge) {
      data.ea.gateway.ea_bridge.bridge.writes = writable ? "available" : "refused";
      data.ea.gateway.ea_bridge.bridge.refusal = refusal;
    }
    return data as Scenario;
  }
  function withExpiry(iso: string | null): Scenario {
    const data = ea() as Record<string, any>;
    const p = data["ea/portfolios/exp-c07-06"];
    if (p.control.manifest) p.control.manifest.valid_until = iso;
    p.assignment.valid_until = iso;
    return data as Scenario;
  }

  it("an inert bridge disables start and resume with the server's reason; stop stays available", async () => {
    mockApi(scenarios.loaded, withBridge(false, "ea_key_unavailable"));
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    const start = within(panel).getByRole("button", { name: /^Start$/ });
    expect(start).toBeDisabled();
    expect(start).toHaveAttribute("title", "INERT: ea_key_unavailable");
    expect(within(panel).getByRole("button", { name: /^Resume$/ })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: /^Stop$/ })).toBeEnabled();
    expect(within(panel).getByText("INERT")).toBeInTheDocument();
  });

  it("a gateway refusal marks start INERT even when the API side is writable (QA finding 1)", async () => {
    const data = withBridge(true, null) as Record<string, any>;
    data.ea.gateway.ea_bridge.bridge.writes = "refused";
    data.ea.gateway.ea_bridge.bridge.refusal = "ea_files_dir_missing";
    mockApi(scenarios.loaded, data as Scenario);
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).getByRole("button", { name: /^Start$/ })).toHaveAttribute("title", "INERT: ea_files_dir_missing");
    expect(within(panel).getByRole("button", { name: /^Stop$/ })).toBeEnabled();
  });

  it("names missing API write access when the gateway has not answered (QA finding 5)", async () => {
    const data = withBridge(false, null) as Record<string, any>;
    data.ea.gateway.ea_bridge.bridge = null;
    mockApi(scenarios.loaded, data as Scenario);
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).getByRole("button", { name: /^Start$/ })).toHaveAttribute("title", "INERT: The EA bridge has no write access");
  });

  it("treats an unparseable expiry as unknown, never NaN (QA finding 2)", async () => {
    mockApi(scenarios.loaded, withExpiry("not-a-date"));
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).queryByText(/NaN/)).toBeNull();
  });

  it("labels the assignment expiry as such when no manifest was delivered (QA finding 3)", async () => {
    const data = withExpiry(new Date(Date.now() + 10 * 3_600_000).toISOString()) as Record<string, any>;
    data["ea/portfolios/exp-c07-06"].control.manifest = null;
    mockApi(scenarios.loaded, data as Scenario);
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).getByText(/^Assignment expires in (9 h 5\d|10 h 0) min$/)).toBeInTheDocument();
  });

  it("shows the manifest countdown below four hours", async () => {
    mockApi(scenarios.loaded, withExpiry(new Date(Date.now() + 2 * 3_600_000).toISOString()));
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).getByText(/^Manifest expires in (1 h 5\d|2 h 0) min$/)).toBeInTheDocument();
  });

  it("shows an expired manifest", async () => {
    mockApi(scenarios.loaded, withExpiry("2026-01-01T00:00:00Z"));
    renderApp("/control");
    const panel = await screen.findByRole("region", { name: "Portfolio exp-c07-06" });
    expect(within(panel).getByText("Manifest expired")).toBeInTheDocument();
  });
});
