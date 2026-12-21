// The overview shows the second engine beside Intraday PAPER, each with its own account and terminal. Synthetic data only.
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const config = { max_holding_seconds: 900 };
const position = {
  id: "p1", experiment_id: "exp-1", strategy: "breakout", side: "BUY", status: "open", slot: 0, volume: 0.1, risk_money: 25, reward_risk: 1.2, reserved_at: null, opened_at: "2026-12-21T09:00:01+00:00",
  expires_at: null, closed_at: null, entry_price: 2001, stop_loss: 1996, take_profit: 2009, exit_price: null, close_reason: null, entry_quote_age: 1, max_gap_seconds: 2, observations: 20, held_seconds: 41,
  net: 7.5, evidence: null, notes: [], modelled_costs: null,
};
const view = (extra: object = {}) => ({
  data_origin: "paper", notice: "synthetic", server_allowed: true, status: "running", status_reason: null, status_at: null, closing_all: false, problem: null, blockers: [], last_tick_at: null, eligible: true, gates: [],
  quote: { bid: 2000.1, ask: 2000.3, spread: 0.2, age_seconds: 1, freshness: "fresh", usable: true, max_age_seconds: 5, source: { terminal_id: "primary", account_login_masked: "*****361" } },
  account: { initial_balance: 10000, balance: 10100, equity: 10107.5, unproven_gain: 0, margin_used: 0 },
  risk: { positions: 1, max_positions: 5, open_risk: 25, reserved_risk: 0, aggregate_limit: 126, day: "2026-12-21", day_baseline: 10100, day_loss: 40.5, day_limit: 303, day_remaining: 262.5, breaker_at: null },
  today: { opened: 4, closed: 3, net: -12.34 }, active: [position], recent: [],
  results: [{ experiment_id: "exp-1", evidence: "reliable", reason: "target", n: 2, net: 9, commission: 1 }, { experiment_id: "exp-1", evidence: "inconclusive", reason: "stop", n: 5, net: -3, commission: 1 },
    { experiment_id: "exp-0", evidence: "reliable", reason: "target", n: 70, net: 1, commission: 1 }],
  refusals_24h: {}, last_duplicate_at: null, decisions: [], config: { values: config, sha256: "b", bounds: {}, version: 1, stored: true },
  experiment: { id: "exp-1", activated_at: null, config, config_sha256: "b", protocol_sha256: "a", trading_days: 1 }, protocol: { key: "k", sha256: "a", body: {} }, reauth_expires_at: null, ...extra,
});
const source = { terminal_id: "ea-scalping", broker_server: "Sim-Demo", account_type: "raw_spread", account_login_masked: "*****870" };
const now = new Date().toISOString();
const quotes = { state: "connected", origin: "demo", observed_at: now, source, ticks: [{ instrument: "XAUUSD", broker_symbol: "XAUUSD", available: true, bid: 2345.6, ask: 2345.72, time: now, age_seconds: 1, freshness: "fresh", detail: null }] };
const terminal = {
  terminal_id: "ea-scalping", role: "ea_scalping", label: "Scalping", installed: true, binding: { terminal_id: "ea-scalping", account_id: "a", server: "Sim-Demo", login_masked: "*****870", account_kind: "demo" },
  identity: { status: "verified", detail: "synthetic" }, health: { connection: "connected", checked_at: now, last_ok_at: now, latency_ms: 2 }, exposure: null,
  positions: { available: true, observed_at: now, stale: false, positions: [], balance: 5432.1, equity: 5433.2 },
};
const tile = (label: string, scope: HTMLElement) => within(scope).getByText(label).closest("section")!;
const panel = () => screen.findByRole("region", { name: "Scalping Experimental PAPER" });

it("shows the scalping account in a panel of its own, named by the terminal that prices it", async () => {
  mockApi(scenarios.loaded, { scalping: view(), "market/ticks:ea-scalping": quotes, "terminals/ea-scalping": terminal });
  renderApp("/");
  const scalping = await panel();
  expect(await within(scalping).findByText(/price source Terminal 361/)).toBeInTheDocument();
  expect(tile("Equity", scalping)).toHaveTextContent("10,107.50");
  expect(tile("Open positions", scalping)).toHaveTextContent("1");
  expect(tile("Daily loss used", scalping)).toHaveTextContent("0.40");
  const intraday = screen.getByRole("region", { name: "Intraday PAPER" });
  expect(intraday).not.toHaveTextContent("10,107.50"); // never the other ledger's figure
  expect(screen.getByText("Intraday · Scalping · never summed")).toBeInTheDocument();
});

it("keeps the known numbers of a running engine when an open position has no price", async () => {
  mockApi(scenarios.loaded, { scalping: view({ account: { initial_balance: 10000, balance: 10100, equity: null, unproven_gain: null, margin_used: 5 }, quote: { ...view().quote, bid: null, ask: null, usable: false, freshness: "unavailable" } }) });
  renderApp("/");
  const scalping = await panel();
  await waitFor(() => expect(tile("Open positions", scalping)).toHaveTextContent("1"));
  expect(within(scalping).queryByText("never activated")).toBeNull();
  expect(tile("Equity", scalping)).toHaveTextContent("—");
  expect(tile("Daily loss used", scalping)).toHaveTextContent("0.40");
});

it("shows dashes, never zeros or the other terminal's numbers, when scalping was never activated or cannot be read", async () => {
  const never = view({ status: "off", experiment: null, active: [], results: [], today: { opened: 0, closed: 0, net: 0 }, account: { initial_balance: 10000, balance: null, equity: null, unproven_gain: null, margin_used: null },
    risk: { ...view().risk, positions: 0, open_risk: 0, aggregate_limit: null, day_baseline: null, day_loss: null, day_limit: null, day_remaining: null } });
  mockApi(scenarios.loaded, { scalping: never });
  const { unmount } = renderApp("/");
  const scalping = await panel();
  expect(await within(scalping).findByText("never activated")).toBeInTheDocument();
  for (const label of ["Equity", "P&L today", "Open positions", "Daily loss used"]) expect(tile(label, scalping)).toHaveTextContent("—");
  unmount();
  mockApi(scenarios.loaded, {}); // no /scalping
  renderApp("/");
  expect(await screen.findByText("The scalping account could not be read.", {}, { timeout: 5000 })).toBeInTheDocument();
});
