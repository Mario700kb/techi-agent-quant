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
  it("is in the navigation under Monitor, right after the trading terminal", () => {
    const monitor = NAV_GROUPS.find((g) => g.group === "Monitor")!;
    const paths = monitor.items.map((i) => i.to);
    expect(paths.indexOf("/control")).toBe(paths.indexOf("/trading") + 1);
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
