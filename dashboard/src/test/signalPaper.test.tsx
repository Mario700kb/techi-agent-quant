import { screen, within } from "@testing-library/react";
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
    renderApp("/trading");
    const card = (await screen.findByText("Signal paper trading")).closest("section")!;
    await within(card).findByText("Win rate");
    expect(card.textContent).toContain("Take profit at 1.1042");
    expect(within(card).getByText("100%")).toBeInTheDocument();
    expect(within(card).getAllByText("PAPER").length).toBeGreaterThan(0);
  });

  it("explains when there is nothing yet", async () => {
    mockApi(scenarios.empty);
    renderApp("/trading");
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
    renderApp("/trading");
    expect((await screen.findAllByText("INCONSISTENT")).length).toBeGreaterThan(0);
    expect(await screen.findByText(/left out of every statistic/)).toHaveTextContent("SELL 0.69 XAUUSD");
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
    renderApp("/trading");
    const card = (await screen.findByText("Signal paper trading")).closest("section")!;
    await within(card).findByText("Win rate");
    expect(card.textContent).toContain("slippage 0.25");
    expect(card.textContent).toContain("99.60 (1.00%)");
  });
});
