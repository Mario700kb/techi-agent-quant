import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

function clone(scenario: Scenario): Scenario {
  return JSON.parse(JSON.stringify(scenario)) as Scenario;
}

/** Every non-GET request the dashboard may ever make -- none of them can reach a broker. */
// Writes the UI may send; none can reach a broker. gateway/diagnostics is POST since M3 (it
// records an event); auth/logout ends the operator's own session (M5); config/ai-accounts
// manages AI-provider keys with password + TOTP on every write (ADR-0018).
const ALLOWED_WRITES = /^\/api\/v1\/(settings\/(preferences|analysis)|ingest|agents\/probe|gateway\/diagnostics|auth\/logout|analysis\/requests(\/[^/]+\/(confirm|discard))?|config\/ai-accounts(\/[^/]+(\/(key|test|key\/delete|delete))?)?|config\/paid-analysis|config\/analysis-schedule|config\/mt5-accounts(\/[^/]+(\/(password|activate|deactivate|delete))?)?|config\/ai-models(\/[^/]+(\/test)?)?|config\/ai-profiles\/[^/]+(\/activate)?|config\/ai-prompts\/[^/]+|config\/versions\/[^/]+\/[^/]+\/([0-9]+\/(activate|discard)|rollback))$/;

describe("top bar", () => {
  it("labels the API link, never 'LIVE'", async () => {
    mockApi(scenarios.loaded);
    renderApp("/");
    expect(await screen.findByText("API CONNECTED")).toBeInTheDocument();
    expect(screen.queryByText("LIVE")).not.toBeInTheDocument();
  });

  it("shows API OFFLINE when the API fails", async () => {
    mockApi(scenarios.empty, { health: new Response("down", { status: 503 }) });
    renderApp("/");
    expect(await screen.findByText("API OFFLINE")).toBeInTheDocument();
  });
});

describe("AI Agents V2", () => {
  it("shows every readiness dimension separately and never assumes one", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/agents");
    const card = (await screen.findByText("GPT / Codex", { selector: "div" })).closest("section")!;
    for (const label of ["Enabled", "Configured", "Activity", "Installed", "Signed in", "Reachable", "Model"]) {
      expect(within(card).getByText(label)).toBeInTheDocument();
    }
    // never probed: every probed dimension is "Not checked", never "Yes"
    expect(within(card).getAllByText("Not checked").length).toBe(4);
    await userEvent.click(screen.getByRole("button", { name: /Check connectivity/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/agents/probe")).toBe(true));
  });

  it("keeps paid analysis disabled until the server enables it, but allows the free simulation", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/agents");
    expect(await screen.findByText("Paid analysis is disabled")).toBeInTheDocument();
    const research = screen.getByRole("radio", { name: /Research/ });
    expect(research).toBeDisabled();
    const form = screen.getByRole("form", { name: "Analysis request" });
    await userEvent.click(within(form).getByRole("button", { name: "Run offline simulation" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/analysis/requests")).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/analysis/requests")!;
    expect(post.body).toMatchObject({ mode: "offline_simulation" });
    expect(calls.some((c) => c.url.includes("/confirm"))).toBe(false);
  });

  it("needs the one-time code and a cost acknowledgement for a paid run", async () => {
    const data = clone(scenarios.loaded);
    const config = data["analysis/config"] as any;
    config.paid_enabled = true;
    for (const mode of config.modes) {
      mode.available = true;
      mode.reason = null;
    }
    for (const agent of config.agents) if (agent.id !== "trading") Object.assign(agent, { selectable: true, reason: null });
    config.active_request = null;
    config.preferences.default_mode = "research";
    const { calls } = mockApi(data);
    renderApp("/agents");
    const form = await screen.findByRole("form", { name: "Analysis request" });
    await userEvent.click(within(form).getByRole("button", { name: /Request paid analysis/ }));
    const dialog = await screen.findByRole("dialog", { name: "Confirm a paid AI analysis" });
    expect(within(dialog).getByTestId("confirmation-code")).toHaveTextContent("K7Q2MX");
    expect(within(dialog).getByText(/may cost money/)).toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: "Confirm and run" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/Type the code/), "k7q2mx");
    expect(confirm).toBeDisabled(); // still needs the cost acknowledgement
    expect(calls.some((c) => c.url.includes("/confirm"))).toBe(false);
    await userEvent.click(within(dialog).getByRole("checkbox"));
    await userEvent.click(confirm);
    await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/analysis/requests/req-test/confirm")).toBe(true));
    const sent = calls.find((c) => c.url.endsWith("/confirm"))!;
    expect(sent.body).toEqual({ confirmation_code: "K7Q2MX", acknowledge_costs: true });
  });

  it("lists analysis history with its lifecycle", async () => {
    mockApi(scenarios.loaded);
    renderApp("/agents");
    const history = (await screen.findByText("Analysis history")).closest("section")!;
    expect(await within(history).findByText("SIMULATION")).toBeInTheDocument();
    const table = within(history).getByRole("region", { name: "Scrollable table" });
    expect(within(table).getByText("Completed")).toBeInTheDocument();
  });
});

describe("Overview V2", () => {
  it("labels every financial figure with its source", async () => {
    mockApi(scenarios.loaded);
    renderApp("/");
    const account = (await screen.findByText("MT5 Demo account")).closest("section")!;
    expect(within(account).getAllByText("DEMO").length).toBeGreaterThanOrEqual(3); // balance, equity, free margin
    const paper = screen.getByText("Paper trading").closest("section")!;
    expect(within(paper).getAllByText("PAPER").length).toBeGreaterThanOrEqual(3);
    expect(screen.getByText("Latest prices")).toBeInTheDocument();
    expect(screen.getByText("AI analysis activity")).toBeInTheDocument();
    expect(screen.getByText("Recent errors")).toBeInTheDocument();
    expect(screen.getAllByText(/FRESH/).length).toBeGreaterThan(0);
  });

  it("explains a rejected non-demo account instead of showing figures", async () => {
    const data = clone(scenarios.loaded);
    const overview = data.overview as any;
    overview.broker = { ...overview.broker, state: "rejected", account: null, detail: "REAL account rejected: Phase 2 monitors DEMO accounts only" };
    mockApi(data);
    renderApp("/");
    expect(await screen.findByText("Non-DEMO account rejected")).toBeInTheDocument();
  });
});

describe("Signals V2", () => {
  it("filters by timeframe and explains the fusion", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/signals");
    const form = await screen.findByRole("form", { name: "Signal filters" });
    await waitFor(() => expect(within(form).getAllByRole("option", { name: "M5" }).length).toBe(1));
    await userEvent.selectOptions(within(form).getByLabelText("Timeframe"), "M5");
    await waitFor(() => expect(calls.some((c) => c.url.includes("timeframe=M5"))).toBe(true));
    expect(screen.getAllByLabelText(/^Votes:/).length).toBeGreaterThan(0);
  });

  it("shows the voting breakdown and a plain-language explanation", async () => {
    mockApi(scenarios.loaded);
    renderApp("/signals/x");
    const text = (await screen.findByTestId("fusion-explanation")).textContent ?? "";
    expect(text).toMatch(/agent\(s\) answered/);
    expect(text).toMatch(/Fusion decided/);
  });
});

describe("Risk Center V2", () => {
  it("shows limit usage, and unknown as unknown", async () => {
    mockApi(scenarios.empty);
    renderApp("/risk");
    expect(await screen.findByText("Risk status")).toBeInTheDocument();
    const gauge = screen.getByRole("meter", { name: "Daily loss" });
    expect(gauge).not.toHaveAttribute("aria-valuenow");
    expect(screen.getByText(/daily-loss check fails closed/)).toBeInTheDocument();
    expect(screen.getByText("Rejection reasons")).toBeInTheDocument();
    expect(screen.getByText("Safety timeline")).toBeInTheDocument();
  });

  it("aggregates rejection reasons", async () => {
    const data = clone(scenarios.loaded);
    (data.risk as any).rejection_reasons = { daily_loss_limit_reached: 3, max_positions_reached: 1 };
    mockApi(data);
    renderApp("/risk");
    const list = await screen.findByLabelText("Rejection reasons");
    expect(within(list).getByText("Daily Loss Limit Reached")).toBeInTheDocument();
  });
});

describe("Trading Monitor V2", () => {
  it("shows broker symbols, specifications and the read-only status", async () => {
    mockApi(scenarios.loaded);
    renderApp("/trading");
    expect(await screen.findByText("Symbol specifications")).toBeInTheDocument();
    expect((await screen.findAllByText("READ-ONLY")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Broker symbol").length).toBeGreaterThan(0);
  });

  it("explains a rejected account", async () => {
    const data = clone(scenarios.loaded);
    data.broker = { ...(data.broker as any), state: "rejected", account: null, rejected_account_kind: "real" };
    mockApi(data);
    renderApp("/trading");
    expect(await screen.findByText("REAL account rejected")).toBeInTheDocument();
  });
});

describe("System Health V2", () => {
  it("maps the connection and runs gateway diagnostics on request", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/health");
    const map = (await screen.findByText("Connection map")).closest("section")!;
    expect(within(map).getByText("MT5 gateway")).toBeInTheDocument();
    // The topology comes from /runtime, not a fixed Mac/Windows diagram.
    expect(await within(map).findByText(/Everything on one machine/)).toBeInTheDocument();
    expect(within(map).queryByText(/\bMac\b/)).toBeNull();
    expect(calls.some((c) => c.url === "/api/v1/gateway/diagnostics")).toBe(false); // never automatic
    await userEvent.click(screen.getByRole("button", { name: "Run diagnostics" }));
    expect(await screen.findByLabelText("Gateway diagnostic steps")).toBeInTheDocument();
    expect(screen.getByText("ALL CHECKS PASSED")).toBeInTheDocument();
    expect(screen.getByText("Data sync")).toBeInTheDocument();
  });
});

describe("Settings V2", () => {
  it("saves AI analysis preferences", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/settings");
    const form = await screen.findByRole("form", { name: "AI analysis preferences" });
    await userEvent.type(within(form).getByLabelText("Estimated cost per call for Claude"), "0.02");
    await userEvent.click(within(form).getByRole("button", { name: "Save analysis preferences" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === "/api/v1/settings/analysis")).toBe(true));
    const put = calls.find((c) => c.url === "/api/v1/settings/analysis")!;
    expect((put.body as any).cost_per_call_usd).toEqual({ claude: 0.02 });
  });
});

describe("safety: no UI action can reach a broker", () => {
  it.each(["/", "/agents", "/signals", "/risk", "/trading", "/health", "/settings", "/settings/ai-providers", "/settings/mt5-accounts", "/settings/ai-models", "/settings/ai-profiles", "/settings/config-history"])("clicking every button on %s", async (path) => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp(path);
    await screen.findAllByText("TRADING EXECUTION: DISABLED");
    await waitFor(() => expect(screen.queryAllByText(/Loading…/).length).toBe(0), { timeout: 3000 });
    for (const button of screen.queryAllByRole("button")) {
      if ((button as HTMLButtonElement).disabled || /navigation|Close/i.test(button.getAttribute("aria-label") ?? "")) continue;
      await userEvent.click(button).catch(() => undefined);
    }
    const writes = calls.filter((c) => c.method !== "GET");
    for (const write of writes) {
      expect(write.url.split("?")[0]).toMatch(ALLOWED_WRITES);
      expect(write.url).not.toMatch(/order|trade|position|execut|flatten|kill/i);
    }
    expect(calls.some((c) => c.url.includes("/confirm"))).toBe(false); // no paid run without typing the code
  });
});
