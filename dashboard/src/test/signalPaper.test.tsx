import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const trade = (over: Record<string, unknown>) => ({
  id: "t1", run_id: "r1", instrument: "EURUSD", side: "BUY", volume: 0.5, entry_price: 1.1001, stop_loss: 1.0981,
  take_profit: 1.1041, risk_money: 100, confidence: 0.7, opened_at: "2026-11-18T15:00:00Z", expires_at: "2026-11-18T16:00:00Z",
  status: "closed", exit_price: 1.1042, closed_at: "2026-11-18T15:30:00Z", close_reason: "take_profit", profit: 205, last_price: 1.1042,
  ...over,
});

describe("signal paper trading", () => {
  it("shows PAPER results from approved AI signals on the Trading page", async () => {
    mockApi(scenarios.loaded, {
      "paper/signals": {
        data_origin: "paper", initial_balance: 10000, balance: 10205, realized_pnl: 205, closed_trades: 1, win_rate: 1,
        by_reason: { take_profit: 1, stop_loss: 0, expired: 0, opposite_signal: 0 },
        open: [trade({ id: "t2", status: "open", exit_price: null, closed_at: null, close_reason: null, profit: 12.5 })],
        recent_closed: [trade({})], notice: "PAPER positions from approved real AI signals.",
      },
    });
    renderApp("/trading/intraday?tab=performance");
    const card = (await screen.findByText("Signal paper trading")).closest("section")!;
    await within(card).findByText("Win rate");
    expect(card.textContent).toContain("Take profit at 1.1042");
    expect(within(card).getByText("100%")).toBeInTheDocument();
    expect(within(card).getAllByText("PAPER").length).toBeGreaterThan(0);
  });

  it("explains when there is nothing yet", async () => {
    mockApi(scenarios.empty);
    renderApp("/trading/intraday?tab=performance");
    expect(await screen.findByText("No signal paper positions yet")).toBeInTheDocument();
  });
});

describe("tick value check", () => {
  it("flags a tick value that contradicts the contract and lists excluded positions", async () => {
    const specs = (scenarios.loaded["market/specs"] as Record<string, unknown>[]).map((s) => ({
      ...s, tick_size: 0.01, tick_value_contract: 1.0, tick_value_consistent: false,
    }));
    mockApi(scenarios.loaded, {
      "market/specs": specs,
      "paper/signals": {
        data_origin: "paper", initial_balance: 10000, balance: 10000, realized_pnl: 0, closed_trades: 0, win_rate: null,
        by_reason: {}, open: [], recent_closed: [],
        excluded: [trade({ side: "SELL", volume: 0.69, instrument: "XAUUSD", close_reason: "sizing_error", profit: 0 })],
        notice: "PAPER",
      },
    });
    renderApp("/trading/intraday?tab=performance");
    expect(await screen.findByText(/left out of every statistic/)).toHaveTextContent("SELL 0.69 XAUUSD");
    await userEvent.click(screen.getByRole("tab", { name: "Broker DEMO" }));
    expect((await screen.findAllByText("INCONSISTENT")).length).toBeGreaterThan(0);
  });
});

describe("run page", () => {
  it("says why no paper position was opened", async () => {
    const detail = structuredClone(scenarios.loaded["analysis-runs/:id"] as Record<string, any>);
    detail.provenance = {
      mode: "research", simulated: false, agents_kind: "real_providers", confidence_basis: "model_self_reported",
      consensus_basis: "independent_providers", confirmed_at: null, cost_acknowledged: true, retries: 0, calls: [],
      market_data: null, config: {}, code: null, execution: { authorized: false, broker_writes_locked: true, note: "" },
      paper_trade: { opened: false, reason: "no fresh live quote" },
    };
    mockApi(scenarios.loaded, { "analysis-runs/:id": detail });
    renderApp(`/runs/${detail.run.id}`);
    expect(await screen.findByText(/not opened: no fresh live quote/)).toBeInTheDocument();
  });
});

describe("exit slippage", () => {
  it("shows the slippage beyond the stop", async () => {
    mockApi(scenarios.loaded, {
      "paper/signals": {
        data_origin: "paper", initial_balance: 10000, balance: 9879.65, realized_pnl: -120.35, closed_trades: 1, win_rate: 0,
        by_reason: { stop_loss: 1 }, open: [], excluded: [], notice: "PAPER",
        recent_closed: [trade({ instrument: "XAUUSD", side: "SELL", volume: 0.83, entry_price: 3738.99, stop_loss: 3740.19,
          exit_price: 3740.44, close_reason: "stop_loss", profit: -120.35,
          sizing: { contract_size: 100, tick_size: 0.01, tick_value_reported: 0.1, tick_value_used: 1, loss_at_stop: 99.6,
            risk_pct: 0.00996, account_currency: "USD", exit_slippage: 0.25 } })],
      },
    });
    renderApp("/trading/intraday?tab=performance");
    const card = (await screen.findByText("Signal paper trading")).closest("section")!;
    await within(card).findByText("Win rate");
    expect(card.textContent).toContain("slippage 0.25");
    expect(card.textContent).toContain("99.60 (1.00%)");
  });
});

describe("symbol diagnostics", () => {
  it("opens the read-only diagnostics with MT5's verdict", async () => {
    const specs = scenarios.loaded["market/specs"] as Record<string, unknown>[];
    const first = String(specs[0]!.instrument);
    const { calls } = mockApi(scenarios.loaded, {
      [`market/specs/${first}/diagnostics`]: {
        instrument: first, symbol: first, move: 1, bid: 1, ask: 1.0001, account_currency: "USD",
        fields: { trade_tick_value: 0.1, trade_tick_value_profit: 0.1, trade_tick_value_loss: 0.1, trade_tick_size: 0.01,
          trade_contract_size: 100, trade_calc_mode: 0, currency_profit: "USD" },
        calc: [{ side: "SELL", volume: 0.01, price_open: 1, price_close: 2, profit: -1, implied_tick_value: 1, error: null }],
        tick_value_contract: 1, tick_value_mt5_calc: 1, matches: { trade_tick_value: false, contract: true },
        verdict: "MT5's own calculation agrees with tick size x contract, not with the trade_tick_value field",
        note: "order_calc_profit only computes in the terminal; no order was sent",
      },
    });
    renderApp("/trading/intraday?tab=demo");
    const buttons = await screen.findAllByRole("button", { name: "Diagnose" });
    await userEvent.click(buttons[0]!);
    expect(await screen.findByText(/agrees with tick size x contract/)).toBeInTheDocument();
    expect(calls.every((c) => c.method === "GET")).toBe(true); // read-only
  });
});

describe("equity chart", () => {
  it("draws equity and the realized balance with close markers", async () => {
    const curve = [
      { ts: "2026-11-18T18:00:00Z", balance: 10000, equity: 10000 },
      { ts: "2026-11-18T18:05:00Z", balance: 10000, equity: 9950 },
      { ts: "2026-11-18T18:10:00Z", balance: 9879.65, equity: 9879.65 },
      { ts: "2026-11-18T18:15:00Z", balance: 9879.65, equity: 10068.2 },
    ];
    mockApi(scenarios.loaded, {
      "paper/signals": {
        data_origin: "paper", initial_balance: 10000, balance: 9879.65, realized_pnl: -120.35, closed_trades: 1, win_rate: 0,
        by_reason: { stop_loss: 1 }, open: [], recent_closed: [trade({ close_reason: "stop_loss", profit: -120.35 })], excluded: [],
        equity_curve: curve, equity_marks: [{ ts: "2026-11-18T18:10:00Z", profit: -120.35, reason: "stop_loss", instrument: "XAUUSD", side: "SELL" }],
        notice: "PAPER",
      },
    });
    renderApp("/");
    const chart = await screen.findByRole("img", { name: "Paper equity and realized balance" });
    expect(chart.querySelectorAll("circle").length).toBeGreaterThanOrEqual(1); // the close marker
    expect(screen.getByText("+68.20 (0.68 %)")).toBeInTheDocument();
  });
});
