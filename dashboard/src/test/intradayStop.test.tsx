// OD-47: Intraday PAPER's own stops. They never call a Scalping, crypto or global route. Synthetic data; the API is mocked.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { IntradayHalt, TradeChartView } from "../api/charts";
import { json, mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const at = "2026-12-20T10:00:00Z";
const view = (halt: IntradayHalt | null | undefined, open = false): TradeChartView => ({
  portfolio: "intraday", data_origin: "paper", instrument: "XAUUSD", as_of: at, notice: "Synthetic PAPER results, not broker results.", status: halt?.halted ? "halted" : "running", status_reason: null, currency: "USD", halt,
  source: { terminal_id: "primary", broker_server: "Synthetic-Demo", account_type: "standard", account_login_masked: "*****361" }, signals: [], blockers: [],
  positions: open ? [{ id: "p1", experiment_id: null, strategy: "synthetic", side: "BUY", status: "open", volume: 0.1, opened_at: at, closed_at: null, expires_at: null, held_seconds: 60, entry_price: 1000, exit_price: null, stop_loss: 990, take_profit: 1020,
    close_reason: null, net: 1, net_r: 0.1, evidence: null, notes: [], source: { terminal_id: "primary", broker_server: "Synthetic-Demo", account_type: null, account_login_masked: "*****361" } }] : [],
  account: { initial_balance: 10000, balance: 10000, equity: 10000, realized: 0, closed: 0, experiment_id: null, results: [], drawdown: { current: 0, current_share: 0, max: 0, max_share: 0 } },
});
const running: IntradayHalt = { halted: false, own: null, global: null };
const open = async (halt: IntradayHalt | null | undefined, position = false, path = "/trading/intraday") => {
  const data = { ...(JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario), "charts/intraday": view(halt, position) } as Scenario;
  const api = mockApi(data);
  renderApp(path);
  await screen.findByRole("region", { name: "Intraday PAPER" });
  return api;
};

describe("Intraday PAPER's own stops", () => {
  it.each([["Emergency stop", "flatten", /closed at the next fresh quote/], ["Stop new entries", "halt_new", /keeps its stop loss/]] as const)("%s asks once and stops Intraday only", async (name, mode, text) => {
    const { calls } = await open(running);
    await userEvent.click(await screen.findByRole("button", { name }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(text)).toBeInTheDocument();
    expect(calls.filter((c) => c.method !== "GET")).toHaveLength(0); // the question alone stops nothing
    await userEvent.click(within(dialog).getByRole("button", { name }));
    const writes = calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => [c.method, c.url])).toEqual([["PUT", "/api/v1/config/intraday-halt"]]);
    expect(writes[0]?.body).toMatchObject({ halted: true, mode });
  });

  it("offers the emergency stop after a plain stop, and a resume that asks for the password", async () => {
    const { calls } = await open({ halted: true, own: { mode: "halt_new", reason: "stopped from the dashboard", engaged_at: at }, global: null });
    await screen.findByRole("button", { name: "Stop new entries" });
    // the button exists before the stop state arrives: wait for the state itself (a slow runner showed the gap, CI 2026-12-21)
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop new entries" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Emergency stop" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(calls.filter((c) => c.method !== "GET")).toHaveLength(0);
  });

  it("says that positions are being closed, and never calls an unknown state running", async () => {
    await open({ halted: true, own: { mode: "flatten", reason: "stopped from the dashboard", engaged_at: at }, global: null }, true);
    expect(await screen.findByText("Closing all positions")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Emergency stop" })).toBeDisabled();
  });

  it("shows an unknown state as unknown and keeps both stops usable", async () => {
    await open(undefined);
    expect((await screen.findAllByText("Stop state unknown")).length).toBeGreaterThan(0);
    expect(within(screen.getByRole("region", { name: "Intraday PAPER" })).queryByText("Running")).toBeNull();
    expect(screen.getByRole("button", { name: "Emergency stop" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Stop new entries" })).toBeEnabled();
  });

  /** The mocked API with a switch: ``fail.read`` / ``fail.write`` make the next answers of that kind a 503. */
  const failing = async () => {
    const fail = { read: false, write: false };
    const scenario = { ...(JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario), "charts/intraday": view(running) } as Scenario;
    mockApi(scenario);
    const answer = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/charts/intraday") && fail.read) return json({ error: "synthetic" }, 503);
      if (url.includes("/config/intraday-halt")) return fail.write ? json({ error: "synthetic", message: "synthetic failure" }, 503)
        : json({ halted: true, own: { mode: "flatten", reason: "stopped from the dashboard", engaged_at: at }, global: null });
      return answer(input, init);
    }));
    renderApp("/trading/intraday");
    await screen.findByRole("region", { name: "Intraday PAPER" });
    return { fail, card: () => within(screen.getByRole("region", { name: "Intraday PAPER" })) };
  };

  it("shows the server's answer to the stop although the next read fails", async () => {
    const { fail, card } = await failing();
    expect(await card().findByRole("button", { name: "Emergency stop" })).toBeEnabled();
    expect(card().queryByText("Halted")).toBeNull();
    await userEvent.click(card().getByRole("button", { name: "Emergency stop" }));
    fail.read = true;
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Emergency stop" }));
    expect(await card().findByText("Halted")).toBeInTheDocument();
    expect(card().queryByText("Running")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("is never overwritten by a read that began before the stop", async () => {
    let held: ((r: Response) => void) | null = null;
    let hold = false;
    const stopped: IntradayHalt = { halted: true, own: { mode: "flatten", reason: "stopped from the dashboard", engaged_at: at }, global: null };
    let server = running;
    mockApi({ ...(JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario), "charts/intraday": view(running) } as Scenario);
    const rest = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/config/intraday-halt")) { server = stopped; return json(stopped); }
      if (url.includes("/charts/intraday")) {
        if (hold) { hold = false; return new Promise<Response>((resolve) => { held = resolve; }); }
        return json(view(server));
      }
      return rest(input, init);
    }));
    const { client } = renderApp("/trading/intraday");
    const card = () => within(screen.getByRole("region", { name: "Intraday PAPER" }));
    await screen.findByRole("region", { name: "Intraday PAPER" });
    expect(await card().findByRole("button", { name: "Emergency stop" })).toBeEnabled();
    expect(card().queryByText("Halted")).toBeNull();
    await userEvent.click(card().getByRole("button", { name: "Emergency stop" }));
    hold = true;
    void client.refetchQueries({ queryKey: ["charts", "intraday"] }); // the old read is on its way and still says "running"
    await waitFor(() => expect(held).not.toBeNull());
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Emergency stop" }));
    expect(await card().findByText("Halted")).toBeInTheDocument();
    await act(async () => { held!(json(view(running))); await new Promise((r) => setTimeout(r, 50)); });
    expect(card().getByText("Halted")).toBeInTheDocument();
    expect(card().queryByText("Running")).toBeNull();
  });

  it("confirms an accepted stop although the page was never read", async () => {
    mockApi({ ...(JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario) } as Scenario);
    const rest = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/charts/intraday")) return json({ error: "synthetic" }, 503);
      if (url.includes("/config/intraday-halt")) return json({ halted: true, own: { mode: "halt_new", reason: "stopped from the dashboard", engaged_at: at }, global: null });
      return rest(input, init);
    }));
    renderApp("/trading/intraday");
    const card = () => within(screen.getByRole("region", { name: "Intraday PAPER" }));
    await screen.findByRole("region", { name: "Intraday PAPER" });
    await userEvent.click(card().getByRole("button", { name: "Stop new entries" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Stop new entries" }));
    expect(await card().findByText("Halted")).toBeInTheDocument();
  });

  it("keeps the dialog open and says so when the stop itself fails", async () => {
    const { fail, card } = await failing();
    fail.write = true;
    await userEvent.click(card().getByRole("button", { name: "Emergency stop" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Emergency stop" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeInTheDocument();
    expect(card().queryByText("Halted")).toBeNull();
  });

  it("names the global kill switch and offers no resume for it", async () => {
    await open({ halted: true, own: null, global: { mode: "halt_new", reason: "synthetic", engaged_at: at } });
    expect(await screen.findByText("The global kill switch is engaged")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  });
});
