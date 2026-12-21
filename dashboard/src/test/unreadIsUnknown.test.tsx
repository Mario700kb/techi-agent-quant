// A read that failed must never look like "nothing there": no "none open", no 0.00, no "Running" (independent review, 2026-12-21).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { liveProfit, useLiveBook } from "../lib/liveBook";
import { quoteAge } from "../components/market";
import type { SignalPaperView } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

/** The loaded scenario, with every path that matches ``broken`` answered by a 503. */
function failing(broken: RegExp, over: Record<string, unknown> = {}) {
  mockApi(scenarios.loaded, over);
  const answer = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => (broken.test(String(input)) ? new Response('{"detail":"unavailable"}', { status: 503 }) : answer(input, init))));
}
beforeEach(() => vi.unstubAllGlobals());

describe("a failed read is unknown, never empty", () => {
  it("the Intraday ledger", async () => {
    failing(/\/paper\/signals|\/signal-paper/);
    renderApp("/trading/intraday");
    expect(await screen.findByText("The Intraday ledger could not be read.")).toBeInTheDocument();
    expect(screen.queryByText("No open Intraday position")).toBeNull();
    expect(screen.queryByText("None open")).toBeNull();
    expect(screen.getAllByText("Could not be read").length).toBeGreaterThan(0);
  });

  it("the open exposure on the risk page", async () => {
    failing(/\/paper\/signals|\/signal-paper/);
    renderApp("/risk");
    expect(await screen.findByText("Open exposure")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("Could not be read")).toBeInTheDocument());
    expect(screen.queryByText("Open risk is 0.00 USD in every book.")).toBeNull();
  });

  it("the state of the schedule: the engine is not called running", async () => {
    failing(/\/control-state/, { "charts/intraday": { portfolio: "intraday", instrument: "XAUUSD", status: "running", status_reason: null, positions: [], signals: [], blockers: [], source: { terminal_id: "primary", account_login_masked: null, broker_server: null, account_type: null }, halt: { halted: false, own: null, global: null } } });
    renderApp("/trading/intraday");
    const head = await screen.findByRole("region", { name: "Intraday PAPER" });
    await waitFor(() => expect(within(head).getByText("Schedule state unknown")).toBeInTheDocument());
    expect(within(head).queryByText("Running")).toBeNull();
  });

  it("the stop dialog counts every instrument of the ledger, not the chart's XAUUSD positions", async () => {
    const paper = structuredClone((scenarios.loaded as unknown as Record<string, SignalPaperView>)["signal-paper"] ?? (scenarios.loaded as unknown as Record<string, SignalPaperView>)["paper/signals"]!);
    const open = { id: "e1", instrument: "EURUSD", side: "BUY", volume: 0.1, entry_price: 1.1, stop_loss: 1.09, take_profit: 1.12, opened_at: "2026-12-21T10:00:00Z", profit: 3, last_price: 1.1003, risk_money: 100, sizing: null, expires_at: null } as unknown as SignalPaperView["open"][number];
    mockApi(scenarios.loaded, { "signal-paper": { ...paper, open: [open] }, "paper/signals": { ...paper, open: [open] } });
    renderApp("/trading/intraday");
    await screen.findByText("1 of 5 · full table below").catch(() => undefined);
    await userEvent.click(await screen.findByRole("button", { name: "Emergency stop" }));
    expect(await within(screen.getByRole("dialog")).findByText(/^1 closed at the next fresh quote/)).toBeInTheDocument();
  });
});

describe("values", () => {
  it("a position nobody can value makes open profit and equity unknown", () => {
    const paper = { balance: 10_000, initial_balance: 10_000, equity_curve: [], open: [{ id: "x", instrument: "XAUUSD", side: "BUY", profit: null, sizing: null }] } as unknown as SignalPaperView;
    expect(liveProfit(paper.open[0]!, undefined)).toBeNull();
    expect(useLiveBook(paper, undefined)).toMatchObject({ open: null, equity: null });
  });
  it("the age of a quote runs from the broker's time", () => {
    const tick = { instrument: "XAUUSD", broker_symbol: null, bid: 1, ask: 1, time: new Date(Date.now() - 600_000).toISOString(), age_seconds: 1, available: true, detail: null };
    expect(Math.round(quoteAge(tick)!)).toBe(600);
    expect(quoteAge(undefined)).toBeNull();
  });
});
