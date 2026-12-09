import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PaperDemoLedgerView, LedgerRow } from "../api/types";
import eaFixture from "./fixtures/ea.json";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

const FORBIDDEN = /\b(buy|sell|order|execute|place|trade now|close position|flatten|go live|enable trading|unlock)\b/i;

function ea(): Scenario {
  return JSON.parse(JSON.stringify(eaFixture)) as Scenario;
}

function row(over: Partial<LedgerRow>): LedgerRow {
  return {
    id: "ea_trades/1", source: "ea_trades", mode: "ea_experimental_paper", basis: "simulated", strategy_version: "b".repeat(64),
    terminal: null, portfolio: "exp-1", symbol: "XAUUSD", side: "BUY", volume: 0.05, opened_at: "2026-12-09T02:00:00Z",
    closed_at: "2026-12-09T02:30:00Z", status: "closed", deal_entry: null, net: 12.5, gross: 13, currency: "USD", ...over,
  };
}

function ledger(over: Partial<PaperDemoLedgerView> = {}): PaperDemoLedgerView {
  const msg = (code: string, params: Record<string, string> = {}) => ({ code, params });
  return {
    format: "techi-paper-demo-ledger/1",
    filters: { mode: null, strategy_version: null, terminal: null },
    limit: 50,
    modes: ["exploratory_paper", "ea_experimental_paper", "ea_qualified_paper", "ai_signal_paper", "demo"],
    rows: [
      row({}),
      row({ id: "signal_paper_trades/x", source: "signal_paper_trades", mode: "ai_signal_paper", strategy_version: null, portfolio: null,
        side: "SELL", net: null, gross: null, currency: null, status: "open", closed_at: null }),
      row({ id: "execution_deals/7", source: "execution_deals", mode: "demo", basis: "broker", terminal: "ea-demo-2", status: "deal",
        deal_entry: "out", net: 24.95, gross: 25.4, currency: null }),
    ],
    next_cursor: "Y3Vyc29yLTE",
    totals: {
      exploratory_paper: { mode: "exploratory_paper", basis: "simulated", rows: 0, open: 0, closed: 0, unknown: 0, amounts: [] },
      ea_experimental_paper: { mode: "ea_experimental_paper", basis: "simulated", rows: 1, open: 0, closed: 1, unknown: 0, amounts: [{ currency: "USD", net: 12.5, gross: 13 }] },
      ea_qualified_paper: { mode: "ea_qualified_paper", basis: "simulated", rows: 0, open: 0, closed: 0, unknown: 0, amounts: [] },
      ai_signal_paper: { mode: "ai_signal_paper", basis: "simulated", rows: 1, open: 1, closed: 0, unknown: 0, amounts: [] },
      demo: { mode: "demo", basis: "broker", rows: 1, open: 0, closed: 1, unknown: 0, amounts: [{ currency: null, net: 24.95, gross: 25.4 }] },
    },
    excluded_sources: [
      { source: "paper_orders, paper_fills, paper_equity_points", decision: "D8",
        label: "legacy PAPER mirror (paper_orders, paper_fills, paper_equity_points): excluded until decision D8",
        label_msg: msg("ledger.excluded_legacy_paper", { tables: "paper_orders, paper_fills, paper_equity_points" }) },
      { source: "signal_paper_trades:binance_spot", decision: "D8", label: "crypto PAPER ledger binance_spot: excluded until decision D8",
        label_msg: msg("ledger.excluded_crypto_paper", { engine: "binance_spot" }) },
    ],
    notice: "Totals are per mode only: simulated PAPER results and broker-executed DEMO results are never added together.",
    notice_msg: msg("ledger.notice"),
    ...over,
  };
}

async function card() {
  const heading = await screen.findByRole("heading", { name: "PAPER & DEMO ledger" });
  return heading.closest("section") as HTMLElement;
}

describe("PAPER & DEMO ledger (F10)", () => {
  it("lists every mode with its label and shows totals per mode only, never a combined figure", async () => {
    mockApi(scenarios.loaded, { ...ea(), "paper-demo/ledger": ledger() });
    renderApp("/control");
    const section = await card();
    const totals = await within(section).findByRole("list", { name: "Totals per mode" });
    for (const label of ["EXPLORATORY PAPER", "EXPERIMENTAL STRATEGY PAPER", "QUALIFIED STRATEGY PAPER", "AI FUSION PAPER", "DEMO · BROKER"]) {
      expect(within(totals).getByRole("listitem", { name: label })).toBeInTheDocument();
    }
    const demo = within(totals).getByRole("listitem", { name: "DEMO · BROKER" });
    expect(within(demo).getByText("BROKER-EXECUTED")).toBeInTheDocument();
    expect(within(demo).getByText("+24.95")).toBeInTheDocument();
    const experimental = within(totals).getByRole("listitem", { name: "EXPERIMENTAL STRATEGY PAPER" });
    expect(within(experimental).getByText("SIMULATED")).toBeInTheDocument();
    expect(within(experimental).getByText("+12.50")).toBeInTheDocument();
    expect(within(section).queryByText("+37.45")).not.toBeInTheDocument(); // 12.50 + 24.95 never appears
    expect(within(section).getByText("execution_deals")).toBeInTheDocument();
    expect(within(section).getByText(/never added together/)).toBeInTheDocument();
    const excluded = within(section).getByRole("list", { name: "Sources not included" });
    expect(within(excluded).getAllByText(/excluded until decision D8/)).toHaveLength(2);
    expect(within(excluded).getAllByRole("listitem")).toHaveLength(2);
    for (const button of within(section).queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("an unrecorded value stays empty, never zero", async () => {
    mockApi(scenarios.loaded, { ...ea(), "paper-demo/ledger": ledger() });
    renderApp("/control");
    const section = await card();
    const table = await within(section).findByRole("table");
    const open = within(table).getAllByRole("row").find((r) => within(r).queryByText("AI FUSION PAPER"))!;
    expect(within(open).getByText("open")).toBeInTheDocument();
    expect(within(open).queryByText("0.00")).not.toBeInTheDocument();
  });

  it("the mode filter asks the server for that mode and starts from the newest rows", async () => {
    const { calls } = mockApi(scenarios.loaded, { ...ea(), "paper-demo/ledger": ledger() });
    renderApp("/control");
    const section = await card();
    await within(section).findByRole("table");
    await userEvent.click(within(section).getByRole("button", { name: "Older" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/paper-demo/ledger") && c.url.includes("cursor=Y3Vyc29yLTE"))).toBe(true));
    await userEvent.selectOptions(within(section).getByLabelText("Ledger mode"), "demo");
    await waitFor(() => expect(calls.some((c) => c.url.includes("/paper-demo/ledger") && c.url.includes("mode=demo"))).toBe(true));
    const filtered = calls.filter((c) => c.url.includes("mode=demo"));
    expect(filtered.every((c) => c.method === "GET" && !c.url.includes("cursor="))).toBe(true);
  });

  it("closed rows without a recorded result are counted, and their net stays empty", async () => {
    const view = ledger();
    view.totals.ai_signal_paper = { mode: "ai_signal_paper", basis: "simulated", rows: 2, open: 0, closed: 2, unknown: 2, amounts: [{ currency: null, net: null, gross: null }] };
    mockApi(scenarios.loaded, { ...ea(), "paper-demo/ledger": view });
    renderApp("/control");
    const section = await card();
    const totals = await within(section).findByRole("list", { name: "Totals per mode" });
    const ai = within(totals).getByRole("listitem", { name: "AI FUSION PAPER" });
    expect(within(ai).getByText("2 closed without a recorded result")).toBeInTheDocument();
    expect(within(ai).queryByText("0.00")).not.toBeInTheDocument();
  });

  it("an empty ledger says so and offers no older page", async () => {
    const empty = ledger({ rows: [], next_cursor: null, totals: {}, excluded_sources: [] });
    mockApi(scenarios.empty, { ...ea(), "paper-demo/ledger": empty });
    renderApp("/control");
    const section = await card();
    expect(await within(section).findByText("No PAPER or DEMO row yet")).toBeInTheDocument();
    expect(within(section).getByRole("button", { name: "Older" })).toBeDisabled();
  });
});
