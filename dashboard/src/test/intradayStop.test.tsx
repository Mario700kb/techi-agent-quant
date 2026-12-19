// OD-47: Intraday PAPER's own stops. They never call a Scalping, crypto or global route. Synthetic data; the API is mocked.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { IntradayHalt, TradeChartView } from "../api/charts";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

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
const open = async (halt: IntradayHalt | null | undefined, position = false, path = "/charts/intraday") => {
  const data = { ...(JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario), "charts/intraday": view(halt, position) } as Scenario;
  const api = mockApi(data);
  renderApp(path);
  await screen.findByText("Intraday PAPER controls");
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
    expect(await screen.findByRole("button", { name: "Stop new entries" })).toBeDisabled();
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

  it("shows an unknown state as unknown", async () => {
    await open(undefined);
    expect(await screen.findByText("Stop state unknown")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Emergency stop" })).toBeNull();
  });

  it("names the global kill switch and offers no resume for it", async () => {
    await open({ halted: true, own: null, global: { mode: "halt_new", reason: "synthetic", engaged_at: at } });
    expect(await screen.findByText("The global kill switch is engaged")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  });
});
