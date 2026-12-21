import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

const PAGES = ["/", "/agents", "/agents/gpt", "/signals", "/risk", "/trading/intraday", "/trading/crypto", "/mt5", "/health", "/settings"];
// Words that would indicate an order-placing or execution control.
const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;

function clone(scenario: Scenario): Scenario {
  return JSON.parse(JSON.stringify(scenario)) as Scenario;
}

describe.each(["empty", "loaded"] as const)("every page renders (%s)", (name) => {
  it.each(PAGES)("%s", async (path) => {
    mockApi(scenarios[name]);
    renderApp(path);
    expect((await screen.findAllByText("Writes locked")).length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.queryAllByText(/Loading…/).length).toBe(0), { timeout: 3000 });
    expect(screen.queryByText("Could not load this data")).not.toBeInTheDocument();
    for (const button of screen.queryAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    }
  });
});

describe("Overview", () => {
  it("shows unavailable data as unavailable, never as zero balances", async () => {
    mockApi(scenarios.empty);
    renderApp("/");
    const intraday = await screen.findByRole("region", { name: "Intraday PAPER" });
    expect((await within(intraday).findAllByText("Not enough recorded points yet.")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0); // the terminals
    expect(within(screen.getByRole("region", { name: "Scalping Experimental PAPER" })).getAllByText("—").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/0\.00 USD/);
  });

  it("holds the two PAPER engines apart, their closes and what waits for the operator", async () => {
    mockApi(scenarios.loaded);
    renderApp("/");
    expect(await screen.findByRole("region", { name: "Intraday PAPER" })).toHaveTextContent("PAPER · Intraday ledger");
    expect(screen.getByRole("region", { name: "Scalping Experimental PAPER" })).toHaveTextContent("PAPER · Scalping virtual account");
    for (const title of ["Latest trading activity", "Market data and terminals", "Operator actions", "Research pipeline"]) expect(screen.getByRole("heading", { name: title })).toBeInTheDocument();
  });

  it.each(["/", "/research", "/settings"])("warns loudly about an engaged kill switch and a non-demo account on %s", async (path) => {
    const data = clone(scenarios.loaded);
    const broker = data.broker as Record<string, any>;
    broker.account = { ...(broker.account ?? (data.overview as Record<string, any>).broker.account), kind: "real" };
    data["control-state"] = { ...(data["control-state"] as object), kill_switch_engaged: true };
    mockApi(data);
    renderApp(path);
    expect(await screen.findByText("Global kill switch engaged")).toBeInTheDocument();
    expect(await screen.findByText("The connected account is REAL")).toBeInTheDocument();
  });

  it("shows an error state when the API fails", async () => {
    mockApi(scenarios.empty, { overview: new Response("boom", { status: 500 }) });
    renderApp("/");
    expect(await screen.findByText("Could not load this data")).toBeInTheDocument();
  });
});

describe("AI Agents", () => {
  it("lists configured agents with their provider state", async () => {
    mockApi(scenarios.loaded);
    renderApp("/agents");
    expect((await screen.findAllByText("GPT / Codex")).length).toBeGreaterThan(0);
    expect(screen.queryByText("DeepSeek (trading department)")).toBeNull();
    expect(screen.getAllByText("NVIDIA").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Missing").length).toBeGreaterThan(0); // the Configured dimension
    expect(screen.getByText("Recent analysis runs")).toBeInTheDocument();
  });

  it("shows an agent's outputs and never claims unrecorded costs", async () => {
    mockApi(scenarios.loaded);
    renderApp("/agents/gpt");
    expect(await screen.findByText("Recent outputs and provider errors")).toBeInTheDocument();
    expect(screen.getAllByText("not recorded").length).toBeGreaterThan(0);
  });

  it("opens an analysis result", async () => {
    mockApi(scenarios.loaded);
    renderApp("/runs/any");
    expect(await screen.findByText("Agent results")).toBeInTheDocument();
    expect(screen.getByText("Fusion decision")).toBeInTheDocument();
    expect(screen.getByLabelText("Signal lifecycle")).toBeInTheDocument();
  });
});

describe("Signals & Fusion", () => {
  it("renders history with risk outcomes", async () => {
    mockApi(scenarios.loaded);
    renderApp("/signals?view=history");
    expect(await screen.findByRole("heading", { name: "Signal history", level: 2 })).toBeInTheDocument();
    expect((await screen.findAllByText("Rejected")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Pre-approved").length).toBeGreaterThan(0);
  });

  it("sends filters to the API", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/signals?view=history");
    await screen.findByRole("heading", { name: "Signal history", level: 2 });
    const form = screen.getByRole("form", { name: "Signal filters" });
    await userEvent.selectOptions(within(form).getByLabelText("Outcome"), "BUY");
    await userEvent.selectOptions(within(form).getByLabelText("Risk"), "rejected");
    await waitFor(() => expect(calls.some((c) => c.url.includes("outcome=BUY") && c.url.includes("risk=rejected"))).toBe(true));
  });

  it("shows a signal's lifecycle and agent reasons", async () => {
    mockApi(scenarios.loaded);
    renderApp("/signals/some-id");
    expect(await screen.findByText("Reasons and warnings")).toBeInTheDocument();
    expect(screen.getByTestId("fusion-explanation")).toHaveTextContent(/Nothing was sent to a broker: broker writes are locked/);
  });
});

describe("Trading Monitor", () => {
  it("labels demo quotes and freshness", async () => {
    mockApi(scenarios.loaded);
    renderApp("/trading/intraday?tab=demo");
    expect(await screen.findByText("Instruments")).toBeInTheDocument();
    expect((await screen.findAllByText("FRESH")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("DEMO").length).toBeGreaterThan(0);
    expect(screen.getAllByText("UNAVAILABLE").length).toBeGreaterThan(0); // instruments the terminal lacks
  });

  it("marks stale quotes", async () => {
    const data = clone(scenarios.loaded);
    for (const quote of (data.market as any).instruments) if (quote.bid !== null) quote.freshness = "stale";
    mockApi(data);
    renderApp("/trading/intraday?tab=demo");
    expect((await screen.findAllByText("STALE")).length).toBeGreaterThan(0);
  });

  it("never shows an unknown portfolio as empty", async () => {
    mockApi(scenarios.empty);
    renderApp("/trading/intraday?tab=demo");
    expect(await screen.findByText("Positions unknown")).toBeInTheDocument();
    expect(screen.getByText("No account data")).toBeInTheDocument();
    expect(screen.queryByText("No open positions")).not.toBeInTheDocument();
  });
});

describe("MT5", () => {
  it("shows the DEMO account, the terminal build and no order control", async () => {
    const data = clone(scenarios.loaded);
    const overview = data.overview as Record<string, any>;
    const broker = (data.broker ?? overview.broker) as Record<string, any>;
    broker.terminal_connected = true;
    broker.terminal_build = 6323;
    broker.terminal_company = "MetaQuotes Ltd.";
    mockApi(data);
    renderApp("/mt5");
    expect(await screen.findByText("Terminal & gateway")).toBeInTheDocument();
    expect(screen.getByText("6323")).toBeInTheDocument();
    expect(screen.getByText("connected to the trade server")).toBeInTheDocument();
    expect(screen.getByText("Open P/L")).toBeInTheDocument();
    expect(screen.getAllByText("DEMO").length).toBeGreaterThan(0);
    for (const button of screen.queryAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    }
  });

  it("shows a missing account as unavailable, never as zero", async () => {
    mockApi(scenarios.empty);
    renderApp("/mt5");
    expect(await screen.findByText("No account data")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/0\.00 USD/);
  });
});

describe("Risk Center", () => {
  it("shows execution as disabled with its rules and the hard limits", async () => {
    mockApi(scenarios.loaded);
    renderApp("/risk");
    expect(await screen.findByText("Execution authorization")).toBeInTheDocument();
    expect(screen.getAllByText("DISABLED").length).toBeGreaterThan(0);
    expect(screen.getByText(/only DEMO accounts/)).toBeInTheDocument();
    expect(screen.getByText("Hard limits (code)")).toBeInTheDocument();
    for (const button of screen.queryAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(/enable|unlock/i);
    }
  });
});

describe("System Health", () => {
  it("shows components, providers and the engine log", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/health");
    expect(await screen.findByText("Services")).toBeInTheDocument();
    expect(await screen.findByText("AI provider configuration")).toBeInTheDocument();
    expect(await screen.findByText("No engine event log yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Re-read engine output/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/ingest")).toBe(true));
  });
});

describe("Settings", () => {
  it("saves only display preferences", async () => {
    const { calls } = mockApi(scenarios.empty);
    renderApp("/settings");
    const form = await screen.findByRole("form", { name: "Display preferences" });
    await userEvent.selectOptions(within(form).getByLabelText("Theme"), "light");
    const instruments = within(form).getByLabelText(/Monitored instruments/);
    await userEvent.clear(instruments);
    await userEvent.type(instruments, "XAUUSD, EURUSD");
    await userEvent.click(within(form).getByRole("button", { name: "Save preferences" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.url).toBe("/api/v1/settings/preferences");
    expect(put.body).toMatchObject({ theme: "light", instruments: ["XAUUSD", "EURUSD"] });
    expect(Object.keys(put.body as object).sort()).toEqual(["instruments", "language", "price_colors", "refresh_seconds", "theme", "timezone"]);
    // The only writes the UI ever makes:
    expect(calls.filter((c) => c.method !== "GET").every((c) => c.url === "/api/v1/settings/preferences")).toBe(true);
  });
});
