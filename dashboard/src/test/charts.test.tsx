// Trading charts (CH-2): two independent views, each on its own terminal and portfolio. Synthetic prices near 1000; the API is mocked.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChartPosition, TradeChartView } from "../api/charts";
import { CandleChart, MAX_DRAWN_TRADES, type Candle, type ChartTrade } from "../components/CandleChart";
import { CHART_VIEWS } from "../components/tradeCharts";
import { ChartsPage } from "../pages/Charts";
import { mockApi, renderApp, scenarios } from "./render";

beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const T0 = Date.UTC(2026, 11, 18, 8, 0);
const iso = (ms: number) => new Date(ms).toISOString();
const SRC_PRIMARY = { terminal_id: "primary", broker_server: "Synthetic-Demo", account_type: "standard", account_login_masked: "*****361" };
const SRC_SCALP = { terminal_id: "ea-scalping", broker_server: "Synthetic-Raw", account_type: "raw_spread", account_login_masked: "*****870" };

const barsView = (source: object, minutes: number, base = 1000) => ({
  instrument: "XAUUSD", broker_symbol: "XAUUSD", timeframe: "M15", state: "connected", origin: "demo", available: true, detail: null, forming: null, source,
  bars: Array.from({ length: 80 }, (_, i) => {
    const o = base + Math.sin(i / 5) * 3;
    return { time: iso(T0 + i * minutes * 60_000), open: o, high: o + 1.5, low: o - 1.5, close: o + 0.4, tick_volume: 100 + i };
  }),
});
const tickView = (source: object, over: object = {}) => ({
  state: "connected", origin: "demo", observed_at: iso(Date.now()), source,
  ticks: [{ instrument: "XAUUSD", broker_symbol: "XAUUSD", bid: 1001.2, ask: 1001.4, time: iso(Date.now() - 1000), age_seconds: 1, available: true, detail: null, freshness: "fresh", ...over }],
});

const position = (id: string, minute: number, over: Partial<ChartPosition> = {}, source: ChartPosition["source"] = SRC_PRIMARY): ChartPosition => ({
  id, experiment_id: source === SRC_SCALP ? "exp-1" : null, strategy: "synthetic", side: "BUY", status: "closed", volume: 0.1, opened_at: iso(T0 + minute * 60_000), closed_at: iso(T0 + (minute + 40) * 60_000), expires_at: null,
  held_seconds: 2400, entry_price: 1001, exit_price: 1003, stop_loss: 999.5, take_profit: 1003, close_reason: "take_profit", net: 20, net_r: 1.3, evidence: "recorded", notes: [], source, ...over,
});
const account = { initial_balance: 10000, balance: 10050, equity: 10060, realized: 50, closed: 3, experiment_id: null, results: [], drawdown: { current: 10, current_share: 0.001, max: 40, max_share: 0.004 } };
const view = (portfolio: "intraday" | "scalping", over: Partial<TradeChartView> = {}): TradeChartView => ({
  portfolio, data_origin: "paper", instrument: "XAUUSD", as_of: iso(Date.now()), notice: "Synthetic PAPER results, not broker results.", status: "running", status_reason: null, currency: "USD",
  source: portfolio === "intraday" ? SRC_PRIMARY : SRC_SCALP, positions: [], signals: [], blockers: [],
  account: portfolio === "intraday" ? account : { ...account, realized: null, experiment_id: "exp-1", results: [{ evidence: "reliable", closed: 1, net: 5 }] }, // Scalping: the results of the experiment by class
  ...over,
});

const INTRADAY = view("intraday", {
  positions: [
    position("open1", 600, { status: "open", closed_at: null, exit_price: null, close_reason: null, net: 3, net_r: null, evidence: null, held_seconds: 900, stop_loss: 1002, take_profit: 1008, entry_price: 1004 }),
    position("win1", 100),
    position("loss1", 300, { side: "SELL", entry_price: 1005, exit_price: 1006, stop_loss: 1006, take_profit: 1000, close_reason: "stop_loss", net: -10, net_r: -1, evidence: "inconclusive", notes: ["quote_source_changed"] }),
    position("unk1", 500, { evidence: "unknown", net: null, net_r: null, close_reason: "expired", exit_price: 1002 }),
    position("old1", -3 * 24 * 60, { net: 7 }),
  ],
});
const SCALPING = view("scalping", {
  blockers: ["quote_too_old"],
  signals: [{ at: iso(T0 + 200 * 60_000), side: "BUY", strategy: "breakout", accepted: true, code: null, source: SRC_SCALP }, { at: iso(T0 + 210 * 60_000), side: "SELL", strategy: "breakout", accepted: false, code: "spread_too_wide", source: SRC_SCALP }],
  positions: [
    position("s-open", 70, { status: "open", closed_at: null, exit_price: null, close_reason: null, net: 1, evidence: null, entry_price: 1002, stop_loss: 1001, take_profit: 1004, held_seconds: 30 }, SRC_SCALP),
    position("s-res", 75, { status: "reserved", opened_at: null, closed_at: null, entry_price: null, exit_price: null, stop_loss: null, take_profit: null, net: null, net_r: null, evidence: null, held_seconds: null }, SRC_SCALP),
    position("s-rel", 10, { evidence: "reliable", closed_at: iso(T0 + 12 * 60_000), exit_price: 1002.5, net: 5 }, SRC_SCALP),
    position("s-inc", 20, { evidence: "inconclusive", closed_at: iso(T0 + 21 * 60_000), exit_price: 1000, net: -4, close_reason: "gap_unresolved", notes: ["unobserved_gap"] }, SRC_SCALP),
    position("s-adm", 30, { evidence: "administrative", closed_at: iso(T0 + 33 * 60_000), exit_price: 1001, net: 0, close_reason: "daily_breaker" }, SRC_SCALP),
  ],
});

function setup(over: Record<string, unknown> = {}) {
  return mockApi(scenarios.loaded, {
    "charts/intraday": INTRADAY, "charts/scalping": SCALPING, signals: { items: [], limit: 100, offset: 0, total: 0 },
    "market/bars:primary": barsView(SRC_PRIMARY, 15), "market/ticks:primary": tickView(SRC_PRIMARY),
    "market/bars:ea-scalping": barsView(SRC_SCALP, 1), "market/ticks:ea-scalping": tickView(SRC_SCALP), ...over,
  });
}
const chart = async () => screen.findByRole("group", { name: /XAUUSD .* candlestick chart/ });
/** The page's own requests. The header of every page reads the age of the scalping quote ONCE a minute (Layout ScalpingPill); that one read is left out. */
const urls = (calls: Array<{ url: string }>) => {
  const all = calls.map((c) => c.url);
  const header = all.findIndex((u) => u.includes("/market/ticks?terminal=ea-scalping"));
  return all.filter((_, i) => i !== header);
};

describe("two independent views", () => {
  it("each view requests only its own terminal and portfolio", async () => {
    const intraday = setup();
    renderApp("/charts/intraday");
    await chart();
    const own = urls(intraday.calls);
    expect(own).toContain("/api/v1/charts/intraday");
    expect(own.some((u) => u.includes("/charts/scalping") || u.includes("ea-scalping"))).toBe(false);
    for (const u of own.filter((x) => x.includes("/market/"))) expect(u).toContain("terminal=primary");
    expect(own.some((u) => /\/market\/XAUUSD\/bars\?.*terminal=primary/.test(u))).toBe(true);
    expect(own.some((u) => u.startsWith("/api/v1/market/ticks?terminal=primary"))).toBe(true);
    expect(own.some((u) => u.startsWith("/api/v1/signals"))).toBe(true); // the AI signals draw the Intraday markers
    document.body.innerHTML = "";
    vi.unstubAllGlobals();

    const scalping = setup();
    renderApp("/charts/scalping");
    await chart();
    const other = urls(scalping.calls);
    expect(other).toContain("/api/v1/charts/scalping");
    expect(other.some((u) => u.includes("/charts/intraday") || u.includes("terminal=primary"))).toBe(false);
    for (const u of other.filter((x) => x.includes("/market/"))) expect(u).toContain("terminal=ea-scalping");
    expect(other.some((u) => u.startsWith("/api/v1/signals") || u.includes("signal-paper") || u.includes("paper/signals"))).toBe(false);
  });

  it("the default tab is Intraday, with its timeframes and Scalping with its own", async () => {
    setup();
    renderApp("/charts");
    expect(await screen.findByRole("heading", { name: "Intraday PAPER" })).toBeInTheDocument();
    const group = screen.getByRole("group", { name: "Timeframe" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(CHART_VIEWS.intraday.timeframes);
    expect(within(group).getByRole("button", { name: "M15" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("tab", { name: "Scalping Experimental PAPER" }));
    const scalp = await screen.findByRole("heading", { name: "Scalping Experimental PAPER" });
    expect(scalp).toBeInTheDocument();
    const own = screen.getByRole("group", { name: "Timeframe" });
    expect(within(own).getAllByRole("button").map((b) => b.textContent)).toEqual(["M1", "M5", "M15"]);
    expect(within(own).getByRole("button", { name: "M1" })).toHaveAttribute("aria-pressed", "true");
  });

  it("switching tabs keeps each tab's timeframe", async () => {
    const { calls } = setup();
    renderApp("/charts/intraday");
    await chart();
    await userEvent.click(within(screen.getByRole("group", { name: "Timeframe" })).getByRole("button", { name: "H1" }));
    await waitFor(() => expect(urls(calls).some((u) => /timeframe=H1.*terminal=primary/.test(u))).toBe(true));
    await userEvent.click(screen.getByRole("tab", { name: "Scalping Experimental PAPER" }));
    await screen.findByRole("heading", { name: "Scalping Experimental PAPER" });
    await userEvent.click(within(screen.getByRole("group", { name: "Timeframe" })).getByRole("button", { name: "M5" }));
    await waitFor(() => expect(urls(calls).some((u) => /timeframe=M5.*terminal=ea-scalping/.test(u))).toBe(true));
    await userEvent.click(screen.getByRole("tab", { name: "Intraday PAPER" }));
    await screen.findByRole("heading", { name: "Intraday PAPER" });
    expect(within(screen.getByRole("group", { name: "Timeframe" })).getByRole("button", { name: "H1" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("tab", { name: "Scalping Experimental PAPER" }));
    await screen.findByRole("heading", { name: "Scalping Experimental PAPER" });
    expect(within(screen.getByRole("group", { name: "Timeframe" })).getByRole("button", { name: "M5" })).toHaveAttribute("aria-pressed", "true");
    expect(window.localStorage.getItem("techi.charts.intraday.timeframe")).toBe("H1");
    expect(window.localStorage.getItem("techi.charts.scalping.timeframe")).toBe("M5");
  });
});

describe("overlays", () => {
  it("draws the exits of the closed positions inside the bars and the levels of the open and the selected one", async () => {
    setup();
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelectorAll("[data-trade-exit]").length).toBe(3)); // win1, loss1, unk1; old1 is before the first bar
    expect(svg.querySelectorAll("[data-trade-entry]").length).toBe(3);
    expect(svg.querySelectorAll("[data-trade-line]").length).toBe(3);
    expect(svg.querySelector('[data-trade-exit="old1"]')).toBeNull();
    expect(svg.querySelectorAll('line[data-level="SL"]')).toHaveLength(1); // the open position
    const row = screen.getByRole("row", { name: /Stop loss/ });
    await userEvent.click(row);
    expect(svg.querySelectorAll('line[data-level="SL"]')).toHaveLength(2); // + the selected closed position's stop
    expect(svg.querySelectorAll('line[data-level="TP"]')).toHaveLength(2);
    expect(svg.querySelector('[data-trade="loss1"]')).toHaveAttribute("data-selected", "true");
    const panel = screen.getByRole("heading", { name: "Selected position" }).closest("section")!;
    expect(within(panel).getByText("Stop loss")).toBeInTheDocument(); // the reason for the exit
    expect(within(panel).getByText("Inconclusive")).toBeInTheDocument(); // the evidence
    expect(within(panel).getByText("The quote source changed")).toBeInTheDocument();
    expect(svg.querySelector('[data-trade="loss1"] title')).toHaveTextContent(/Stop loss.*Inconclusive/); // on hover
    await userEvent.click(row); // a second click clears it
    expect(svg.querySelectorAll('line[data-level="SL"]')).toHaveLength(1);
  });

  it("inconclusive, administrative and unknown exits look different from a reliable one (shape and line, not colour)", async () => {
    setup();
    renderApp("/charts/scalping");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelectorAll("[data-trade-exit]").length).toBe(3));
    const look = (id: string) => {
      const exit = svg.querySelector(`[data-trade-exit="${id}"]`)!;
      return { dash: svg.querySelector(`[data-trade-line="${id}"]`)!.getAttribute("stroke-dasharray"), shape: exit.firstElementChild!.tagName, fill: exit.getAttribute("fill") };
    };
    const reliable = look("s-rel");
    const inconclusive = look("s-inc");
    const administrative = look("s-adm");
    expect(reliable.dash).toBeNull();
    expect(inconclusive.dash).not.toBeNull();
    expect(administrative.dash).not.toBeNull();
    expect(new Set([reliable.dash, inconclusive.dash, administrative.dash]).size).toBe(3);
    expect(reliable).toMatchObject({ shape: "circle", fill: expect.not.stringContaining("surface") });
    expect(inconclusive).toMatchObject({ shape: "circle", fill: "var(--color-surface)" }); // hollow
    expect(administrative.shape).toBe("rect");
    expect(svg.querySelector('[data-trade="s-rel"]')).toHaveAttribute("data-evidence", "reliable");
    expect(svg.querySelector('[data-trade="s-inc"]')).toHaveAttribute("data-evidence", "inconclusive");
    // the scalping signals: an accepted one is filled, a refused one hollow and marked
    expect(await screen.findByText("Signal SELL ✕")).toBeInTheDocument();
    expect(screen.getByText("Signal BUY")).toBeInTheDocument();
    // the table says the same in words
    const table = screen.getByRole("heading", { name: "Closed positions" }).closest("section")!;
    for (const word of ["Reliable", "Inconclusive", "Administrative"]) expect(within(table).getByText(word)).toBeInTheDocument();
    expect(screen.getByText(/not evidence of performance/)).toBeInTheDocument();
  });

  it("selects with the keyboard and says when a position is older than the loaded bars", async () => {
    setup();
    renderApp("/charts/intraday");
    const svg = await chart();
    const old = screen.getAllByRole("row").find((r) => within(r).queryByText("+20.00 USD") === null && /\+7\.00 USD/.test(r.textContent ?? ""))!;
    expect(old).toHaveAttribute("tabindex", "0");
    fireEvent.keyDown(old, { key: "Enter" });
    expect(old).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("Older than the loaded bars")).toBeInTheDocument();
    expect(svg.querySelectorAll('line[data-level="SL"]')).toHaveLength(1); // nothing is drawn at a wrong place
  });
});

describe("what is unknown, stale or missing", () => {
  it("a fresh quote is the live price; a stale one is drawn muted and warned about", async () => {
    setup();
    const first = renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelector('[data-line="live"]')).not.toBeNull());
    expect(screen.queryByText("Stale or missing quote")).toBeNull();
    expect(screen.getByText("LIVE PRICE")).toBeInTheDocument();
    first.unmount();

    setup({ "market/ticks:primary": tickView(SRC_PRIMARY, { freshness: "stale", age_seconds: 400, time: iso(Date.now() - 400_000) }) });
    renderApp("/charts/intraday");
    const stale = await chart();
    await waitFor(() => expect(stale.querySelector('[data-line="stale"]')).not.toBeNull());
    expect(stale.querySelector('[data-line="live"]')).toBeNull();
    expect(await screen.findByText("Stale or missing quote")).toBeInTheDocument();
    expect(screen.queryByText("LIVE PRICE")).toBeNull();
  });

  it("shows a dash for every unknown number, never zero", async () => {
    const empty = { initial_balance: null, balance: null, equity: null, realized: null, closed: null, experiment_id: null, results: [], drawdown: { current: null, current_share: null, max: null, max_share: null } };
    setup({ "charts/intraday": view("intraday", { account: empty, positions: [position("n1", 100, { net: null, net_r: null, entry_price: null, stop_loss: null, take_profit: null, held_seconds: null, evidence: null, exit_price: null }),
      position("n2", 600, { status: "open", closed_at: null, exit_price: null, net: null, net_r: null, take_profit: null, stop_loss: null, evidence: null, held_seconds: null })] }) });
    renderApp("/charts/intraday");
    const summary = (await screen.findByRole("heading", { name: "Summary" })).closest("section")!;
    for (const label of ["Balance", "Equity", "Realized result", "Drawdown now", "Maximum drawdown", "Closed positions"]) {
      expect(within(summary).getByText(label).nextElementSibling).toHaveTextContent(/^—$/);
    }
    const active = screen.getByRole("heading", { name: "Active positions" }).closest("section")!;
    const cells = within(within(active).getAllByRole("row")[1]!).getAllByRole("cell").map((c) => c.textContent);
    expect(cells.filter((c) => c === "—").length).toBeGreaterThanOrEqual(4); // entry, stop, target, duration, unrealized: no zeros
    expect(summary.textContent).not.toMatch(/\b0\.00\b/);
  });

  it("a terminal that is not configured shows its reason and draws no bars, and never another terminal's", async () => {
    const reason = "the terminal ea-scalping is not configured";
    const { calls } = setup({
      "market/bars:ea-scalping": { instrument: "XAUUSD", broker_symbol: null, timeframe: "M1", state: "not_configured", origin: "unavailable", available: false, detail: reason, bars: [] },
      "market/ticks:ea-scalping": { state: "not_configured", origin: "unavailable", observed_at: iso(Date.now()), ticks: [] },
    });
    renderApp("/charts/scalping");
    expect(await screen.findByText(/the terminal ea-scalping is not configured/, { selector: "div" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /candlestick chart/ })).toBeNull();
    expect(await screen.findByText("Stale or missing quote")).toBeInTheDocument();
    expect(urls(calls).some((u) => u.includes("terminal=primary"))).toBe(false);
  });

  it("warns about the engine's blockers, an unknown source and a position priced by another source", async () => {
    const other = { ...SRC_PRIMARY, broker_server: "Other-Demo" };
    setup({
      "charts/scalping": view("scalping", { ...SCALPING, source: { terminal_id: "ea-scalping", broker_server: null, account_type: null, account_login_masked: null }, positions: [position("s-x", 10, {}, other)] }),
    });
    renderApp("/charts/scalping");
    expect(await screen.findByText("Source unknown")).toBeInTheDocument();
    expect(screen.getByText("The quote is older than its limit")).toBeInTheDocument(); // the blocker, in words
    expect(screen.getByText("Positions not drawn on these candles")).toBeInTheDocument(); // was "Another source": the position of the other terminal is never drawn here
    expect(screen.getByText(/Synthetic PAPER results, not broker results\./)).toBeInTheDocument(); // the server's notice
  });

  it("a halted engine shows its status and reason in the summary", async () => {
    setup({ "charts/scalping": view("scalping", { status: "halted", status_reason: "daily loss breaker tripped" }) });
    renderApp("/charts/scalping");
    const summary = (await screen.findByRole("heading", { name: "Summary" })).closest("section")!;
    expect(within(summary).getByText("Halted")).toBeInTheDocument();
    expect(within(summary).getByText("daily loss breaker tripped")).toBeInTheDocument();
    expect(within(summary).getByText("Synthetic-Raw · ea-scalping · *****870 · Raw Spread")).toBeInTheDocument();
  });
});

describe("a dense run", () => {
  const candles: Candle[] = Array.from({ length: 120 }, (_, i) => ({ t: T0 + i * 60_000, o: 1000, h: 1002, l: 998, c: 1001, v: 1 }));
  const trade = (i: number): ChartTrade => ({ id: `d${i}`, side: "BUY", tIn: T0 + i * 60_000, tOut: T0 + (i + 1) * 60_000, entry: 1000, exit: 1001, result: "win", evidence: "reliable", text: `d${i}` });
  const draw = (selected: string | null) => render(
    <CandleChart candles={candles} digits={2} tfMinutes={1} height={300} label="dense chart" initialCount={120} selectedTradeId={selected}
      trades={Array.from({ length: 100 }, (_, i) => trade(i))}
      levels={[{ t: T0 + 10 * 60_000, tEnd: T0 + 20 * 60_000, side: "BUY", entry: 1000, sl: 998.5, tp: 1003, label: "x" }]} />,
  );

  it("draws only the newest closed positions, and the selected one always", () => {
    const { container, unmount } = draw(null);
    expect(container.querySelectorAll("[data-trade-exit]")).toHaveLength(MAX_DRAWN_TRADES);
    expect(container.querySelector('[data-trade-exit="d99"]')).not.toBeNull();
    expect(container.querySelector('[data-trade-exit="d0"]')).toBeNull();
    unmount();
    const picked = draw("d0");
    expect(picked.container.querySelectorAll("[data-trade-exit]")).toHaveLength(MAX_DRAWN_TRADES + 1);
    expect(picked.container.querySelector('[data-trade="d0"]')).toHaveAttribute("data-selected", "true");
  });

  it("ends the levels of a closed position at its exit instead of the right edge", () => {
    const { container } = draw(null);
    const sl = container.querySelector('line[data-level="SL"]')!;
    expect(Number(sl.getAttribute("x2"))).toBeLessThan(720 - 100); // plot width 800 - axis 80; it stops at the 20th candle
  });
});

describe("the price axis and the view", () => {
  const bars: Candle[] = Array.from({ length: 80 }, (_, i) => ({ t: T0 + i * 15 * 60_000, o: 1000, h: 1002, l: 998, c: 1001, v: 1 }));
  const draw = (props: Partial<React.ComponentProps<typeof CandleChart>> = {}) => render(<CandleChart candles={bars} digits={2} tfMinutes={15} height={300} label="axis chart" initialCount={80} {...props} />);
  const wick = (container: HTMLElement) => {
    const line = container.querySelector("g[data-t] line")!;
    return Math.abs(Number(line.getAttribute("y2")) - Number(line.getAttribute("y1")));
  };
  const visible = (container: HTMLElement) => [...container.querySelectorAll("g[data-t]")].map((g) => Number(g.getAttribute("data-t")));
  const far = { id: "old", side: "BUY" as const, entry: 900, sl: 890, tp: 910, label: "old" };

  it("a level that ended before the loaded bars does not stretch the axis; one that touches them does", () => {
    const plain = wick(draw().container);
    document.body.innerHTML = "";
    const ended = draw({ levels: [{ ...far, t: T0 - 3 * 24 * 3_600_000, tEnd: T0 - 2 * 24 * 3_600_000 }] });
    expect(ended.container.querySelector('line[data-level="SL"]')).toBeNull(); // not drawn ...
    expect(wick(ended.container)).toBeCloseTo(plain, 5); // ... so it does not move the candles either
    document.body.innerHTML = "";
    const open = draw({ levels: [{ ...far, t: T0 + 10 * 15 * 60_000 }] });
    expect(open.container.querySelector('line[data-level="SL"]')).not.toBeNull();
    expect(wick(open.container)).toBeLessThan(plain / 5);
  });

  it("a selected position older than the bars leaves the view where it is (also after another selection)", () => {
    const chart = (focusT?: number) => <CandleChart candles={bars} digits={2} tfMinutes={15} height={300} label="view chart" initialCount={30} focusT={focusT} />;
    const { container, rerender } = render(chart());
    const newest = visible(container);
    expect(newest.at(-1)).toBe(bars.at(-1)!.t);
    rerender(chart(T0 + 20 * 15 * 60_000)); // a position inside the bars: the view goes to it
    const shown = visible(container);
    expect(shown.at(-1)).toBeLessThan(bars.at(-1)!.t);
    rerender(chart(undefined)); // another one, older than the bars (no focus): the view is not moved to the newest bars
    expect(visible(container)).toEqual(shown);
  });

  it("two levels with the same time and entry draw with their own keys", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const same = { t: T0 + 10 * 15 * 60_000, side: "BUY" as const, entry: 1000, tp: 1002, label: "same" };
    const { container } = draw({ levels: [{ ...same, id: "a", sl: 999 }, { ...same, id: "b", sl: 998.5 }] });
    expect(container.querySelectorAll('line[data-level="SL"]')).toHaveLength(2);
    expect(error.mock.calls.flat().join(" ")).not.toMatch(/same key/);
  });
});

describe("evidence and results", () => {
  it("a recorded exit has its own mark and legend text, never the reliable one", async () => {
    setup();
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelector('[data-trade="win1"]')).not.toBeNull());
    expect(svg.querySelector('[data-trade="win1"]')).toHaveAttribute("data-evidence", "recorded");
    expect(svg.querySelector('[data-trade="win1"]')).toHaveAttribute("aria-label", expect.stringContaining("Recorded"));
    expect(svg.querySelector('[data-trade-line="win1"]')!.getAttribute("stroke-dasharray")).not.toBeNull(); // not the solid line of a reliable exit
    expect(screen.getByText("Recorded exit")).toBeInTheDocument();
  });

  it("an unknown result is not drawn or coloured as a loss", async () => {
    setup();
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelector('[data-trade="unk1"]')).not.toBeNull());
    expect(svg.querySelector('[data-trade="unk1"]')).toHaveAttribute("data-result", "unknown");
    expect(svg.querySelector('[data-trade="loss1"]')).toHaveAttribute("data-result", "loss");
    expect(svg.querySelector('[data-trade-line="unk1"]')!.getAttribute("stroke")).toBe("var(--color-ink-3)");
    expect(svg.querySelector('[data-trade-line="loss1"]')!.getAttribute("stroke")).not.toBe("var(--color-ink-3)");
    const row = screen.getAllByRole("row").find((r) => /Unknown/.test(r.textContent ?? ""))!;
    expect(row.querySelector(".text-rose-400")).toBeNull();
    expect(row.querySelector(".text-emerald-400")).toBeNull();
    expect(within(row).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("the marks are one tab stop: arrows, Home and End move between them, Enter and Space select, and the chart stays a group for screen readers", async () => {
    setup();
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelector('[data-trade="loss1"]')).not.toBeNull());
    const marks = () => [...svg.querySelectorAll<SVGElement>("[data-trade]")];
    expect(marks().filter((m) => m.getAttribute("tabindex") === "0")).toHaveLength(1); // not one stop per mark
    expect(marks().length).toBe(3);
    const mark = (id: string) => svg.querySelector<SVGElement>(`[data-trade="${id}"]`)!;
    expect(mark("loss1")).toHaveAttribute("role", "button"); // a child of a group: reachable by a screen reader
    expect(mark("loss1").getAttribute("aria-label")).toMatch(/Stop loss.*Inconclusive/);
    // left to right in time: win1 (minute 100), loss1 (300), unk1 (500)
    const first = marks().find((m) => m.getAttribute("tabindex") === "0")!;
    first.focus();
    expect(document.activeElement).toBe(first);
    await userEvent.keyboard("{Home}");
    expect(document.activeElement).toBe(mark("win1"));
    await userEvent.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(mark("loss1"));
    expect(mark("loss1")).toHaveAttribute("tabindex", "0");
    expect(mark("win1")).toHaveAttribute("tabindex", "-1");
    await userEvent.keyboard("{End}");
    expect(document.activeElement).toBe(mark("unk1"));
    await userEvent.keyboard("{ArrowRight}"); // the end: it stays
    expect(document.activeElement).toBe(mark("unk1"));
    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(document.activeElement).toBe(mark("win1"));
    expect(fireEvent.keyDown(mark("win1"), { key: "ArrowRight", altKey: true })).toBe(true); // a browser shortcut is left alone
    await userEvent.keyboard("{ArrowRight}{Enter}"); // loss1 is selected like a click on its row
    expect(await screen.findByRole("heading", { name: "Selected position" })).toBeInTheDocument();
    expect(mark("loss1")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("row", { name: /Stop loss/ })).toHaveAttribute("aria-selected", "true");
    expect(fireEvent.keyDown(mark("loss1"), { key: " " })).toBe(false); // Space does not scroll the page
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Selected position" })).toBeNull()); // the second press clears it
  });

  it("without a selection callback the marks stay plain images and the chart an image", () => {
    const candles: Candle[] = Array.from({ length: 30 }, (_, i) => ({ t: T0 + i * 60_000, o: 1000, h: 1002, l: 998, c: 1001, v: 1 }));
    const trade: ChartTrade = { id: "x", side: "BUY", tIn: T0 + 5 * 60_000, tOut: T0 + 8 * 60_000, entry: 1000, exit: 1001, result: "win", evidence: "reliable", text: "BUY x" };
    render(<CandleChart candles={candles} digits={2} tfMinutes={1} height={300} label="plain chart" trades={[trade]} />);
    expect(screen.getByRole("img", { name: "plain chart" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "BUY x" })).toHaveAttribute("tabindex", "0");
  });
});

describe("the portfolio read and the experiment", () => {
  it("keeps showing the last equity and positions with a warning when a later read fails, and always shows when it was read", async () => {
    const { fetchMock } = setup();
    const base = fetchMock.getMockImplementation()!;
    let failing = false;
    fetchMock.mockImplementation(async (input, init) => (failing && String(input).includes("/charts/intraday") ? new Response("{}", { status: 500 }) : base(input, init)));
    const { client } = renderApp("/charts/intraday");
    const summary = (await screen.findByRole("heading", { name: "Summary" })).closest("section")!;
    expect(screen.queryByText("The chart data could not be refreshed")).toBeNull();
    expect(within(summary).getByText("Last read").nextElementSibling!.querySelector("time")).toHaveAttribute("datetime", INTRADAY.as_of);
    failing = true;
    await act(async () => { await client.refetchQueries({ queryKey: ["charts", "intraday"] }); });
    expect(await screen.findByText("The chart data could not be refreshed")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Summary" })).toBeInTheDocument(); // the last read is still there
    expect(screen.getByRole("heading", { name: "Closed positions" })).toBeInTheDocument();
  });

  it("shows the experiment's results class by class, never as one sum, and marks only the earlier experiments' rows", async () => {
    const results: TradeChartView["account"]["results"] = [{ evidence: "reliable", closed: 3, net: 12 }, { evidence: "inconclusive", closed: 2, net: -4 }, { evidence: "administrative", closed: 1, net: 0 }];
    setup({ "charts/scalping": view("scalping", { ...SCALPING, account: { ...account, realized: null, experiment_id: "exp-1", results }, positions: [...SCALPING.positions.filter((p) => p.id !== "s-rel"), { ...SCALPING.positions.find((p) => p.id === "s-rel")!, experiment_id: "exp-0" }] }) });
    renderApp("/charts/scalping");
    const summary = (await screen.findByRole("heading", { name: "Summary" })).closest("section")!;
    const stat = within(summary).getByText("Realized result of this experiment").nextElementSibling as HTMLElement;
    const lines = within(stat).getAllByRole("listitem").map((li) => li.textContent);
    expect(lines).toEqual(["+12.00 USD (3) Reliable", "−4.00 USD (2) Inconclusive", "0.00 USD (1) Administrative"].map((x) => expect.stringMatching(new RegExp(x.replace(/[+().]/g, "\\$&").replace("−", "[−-]")))));
    expect(summary.textContent).not.toMatch(/\+8\.00/); // 12 - 4: no sum
    expect(within(summary).queryByText("Realized result")).toBeNull();
    const labelled = screen.getAllByText("Earlier experiment");
    expect(labelled).toHaveLength(1);
    expect(labelled[0]!.closest("tr")).toHaveTextContent(/\+5\.00 USD/); // s-rel only
    expect(labelled[0]!.closest("td")!.className).not.toMatch(/hidden/); // in a column that a phone shows too
    const table = screen.getByRole("heading", { name: "Closed positions" }).closest("section")!;
    expect(within(table).getAllByRole("row").length).toBe(4); // header + 3 closed: the other two carry no label
  });
});

describe("a quote of another account", () => {
  const OTHER = { ...SRC_PRIMARY, account_login_masked: "*****999" };
  const barCalls = (calls: Array<{ url: string }>) => urls(calls).filter((u) => /\/market\/XAUUSD\/bars/.test(u));
  const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

  it("draws no live price under the old account's bars, says so, and reads the bars again once", async () => {
    const { calls } = setup({ "market/ticks:primary": tickView(OTHER) });
    renderApp("/charts/intraday");
    const svg = await chart();
    expect(await screen.findByText("Quote from another account")).toBeInTheDocument();
    await settle();
    expect(svg.querySelector('[data-line="live"]')).toBeNull();
    expect(svg.querySelector('[data-line="stale"]')).toBeNull();
    expect(screen.queryByText("LIVE PRICE")).toBeNull();
    expect(screen.queryByText("Stale or missing quote")).toBeNull();
    expect(barCalls(calls)).toHaveLength(2); // the first read and one more, not a loop
  });

  it("draws the live price again when the bars come from the same account as the quote", async () => {
    const { fetchMock } = setup({ "market/ticks:primary": tickView(OTHER) });
    const base = fetchMock.getMockImplementation()!;
    let reads = 0;
    fetchMock.mockImplementation(async (input, init) => {
      if (/\/market\/XAUUSD\/bars/.test(String(input)) && ++reads > 1) return new Response(JSON.stringify(barsView(OTHER, 15)), { status: 200 }); // the account switched
      return base(input, init);
    });
    renderApp("/charts/intraday");
    await chart();
    await waitFor(() => expect(screen.queryByText("Quote from another account")).toBeNull());
    await waitFor(async () => expect((await chart()).querySelector('[data-line="live"]')).not.toBeNull());
    expect(reads).toBe(2);
  });

  it("an older API without a source keeps drawing the live price as before", async () => {
    const { source: _source, ...old } = tickView(SRC_PRIMARY);
    setup({ "market/ticks:primary": old });
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelector('[data-line="live"]')).not.toBeNull());
    expect(screen.queryByText("Quote from another account")).toBeNull();
  });
});

describe("the query cache keeps the terminals apart", () => {
  it("at the same timeframe each tab shows its own terminal's bars and quotes, never the other's cached ones", async () => {
    const { fetchMock } = setup({
      "market/bars:ea-scalping": barsView(SRC_SCALP, 15, 2000), "market/ticks:primary": tickView(SRC_PRIMARY, { bid: 1001.2 }),
    });
    const base = fetchMock.getMockImplementation()!;
    const held: Array<() => void> = [];
    fetchMock.mockImplementation((input, init) => (String(input).includes("/market/ticks?terminal=ea-scalping") ? new Promise<Response>((resolve) => held.push(() => resolve(new Response("{}", { status: 500 })))) : base(input, init))); // its quotes arrive late
    renderApp("/charts/intraday");
    const intraday = await chart();
    await waitFor(() => expect(intraday.querySelector('[data-line="live"] text')).toHaveTextContent("1,001.20"));
    expect(intraday.closest("div.min-w-0")).toHaveTextContent(/C\s*1,00\d\.\d\d/);

    await userEvent.click(screen.getByRole("tab", { name: "Scalping Experimental PAPER" }));
    await screen.findByRole("heading", { name: "Scalping Experimental PAPER" });
    await userEvent.click(within(screen.getByRole("group", { name: "Timeframe" })).getByRole("button", { name: "M15" })); // the same timeframe as Intraday's
    const scalping = await chart();
    await waitFor(() => expect(scalping.closest("div.min-w-0")).toHaveTextContent(/C\s*2,00\d\.\d\d/));
    expect(scalping.closest("div.min-w-0")).not.toHaveTextContent(/C\s*1,00\d\.\d\d/);
    expect(scalping.querySelector('[data-line="live"]')).toBeNull(); // Intraday's cached quote is not this terminal's
    expect(screen.queryByText("Quote from another account")).toBeNull();
    expect(screen.queryByText("LIVE PRICE")).toBeNull();

    await userEvent.click(screen.getByRole("tab", { name: "Intraday PAPER" }));
    await screen.findByRole("heading", { name: "Intraday PAPER" });
    const back = await chart();
    expect(back.closest("div.min-w-0")).toHaveTextContent(/C\s*1,00\d\.\d\d/);
    expect(back.closest("div.min-w-0")).not.toHaveTextContent(/C\s*2,00\d\.\d\d/);
    held.forEach((release) => release()); // the late answers end with the test
  });
});

describe("keyboard and narrow screens", () => {
  it("the tabs move with the arrow keys, Home and End, and only the open one is in the tab order", async () => {
    setup();
    renderApp("/charts/intraday");
    await chart();
    const tab = (name: string) => screen.getByRole("tab", { name }); // the page is built anew for every path: ask again each time
    const intraday = "Intraday PAPER";
    const scalping = "Scalping Experimental PAPER";
    expect(tab(intraday)).toHaveAttribute("tabindex", "0");
    expect(tab(scalping)).toHaveAttribute("tabindex", "-1");
    tab(intraday).focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(await screen.findByRole("heading", { name: scalping })).toBeInTheDocument();
    expect(tab(scalping)).toHaveFocus();
    expect(tab(scalping)).toHaveAttribute("aria-selected", "true");
    expect(tab(scalping)).toHaveAttribute("tabindex", "0");
    expect(tab(intraday)).toHaveAttribute("tabindex", "-1");
    await userEvent.keyboard("{ArrowRight}"); // wraps
    expect(await screen.findByRole("heading", { name: intraday })).toBeInTheDocument();
    expect(tab(intraday)).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}");
    expect(await screen.findByRole("heading", { name: scalping })).toBeInTheDocument();
    await userEvent.keyboard("{Home}");
    expect(await screen.findByRole("heading", { name: intraday })).toBeInTheDocument();
    expect(tab(intraday)).toHaveFocus();
    await userEvent.keyboard("{End}");
    expect(await screen.findByRole("heading", { name: scalping })).toBeInTheDocument();
    expect(tab(scalping)).toHaveFocus();
    for (const key of ["ArrowLeft", "Home"]) {
      for (const mods of [{ altKey: true }, { ctrlKey: true }, { metaKey: true }, { shiftKey: true }]) {
        expect(fireEvent.keyDown(tab(scalping), { key, ...mods })).toBe(true); // not taken: Alt+Left is the browser's "back"
      }
    }
    expect(screen.getByRole("heading", { name: scalping })).toBeInTheDocument();
    for (const el of screen.getAllByRole("tab")) {
      const id = el.getAttribute("aria-controls");
      if (id) expect(document.getElementById(id)).not.toBeNull(); // never a pointer to nothing
    }
    expect(tab(scalping).getAttribute("aria-controls")).not.toBeNull();
  });

  it("a row reacts to Space as well as Enter, and Space does not scroll the page", async () => {
    setup();
    renderApp("/charts/intraday");
    await chart();
    const row = screen.getByRole("row", { name: /Stop loss/ });
    expect(fireEvent.keyDown(row, { key: " " })).toBe(false); // preventDefault was called
    expect(row).toHaveAttribute("aria-selected", "true");
    expect(fireEvent.keyDown(row, { key: " " })).toBe(false);
    expect(row).toHaveAttribute("aria-selected", "false");
    fireEvent.keyDown(row, { key: "Enter" });
    expect(row).toHaveAttribute("aria-selected", "true");
  });

  it("selecting a row on a narrow screen scrolls the chart into view; on a wide one it does not", async () => {
    const scroll = vi.fn();
    const width = window.innerWidth;
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { value: scroll, configurable: true });
    try {
      Object.defineProperty(window, "innerWidth", { value: 500, configurable: true, writable: true });
      setup();
      renderApp("/charts/intraday");
      await chart();
      await userEvent.click(screen.getByRole("row", { name: /Stop loss/ }));
      expect(scroll).toHaveBeenCalledTimes(1);
      await userEvent.click(screen.getByRole("row", { name: /Stop loss/ })); // clearing the selection does not scroll
      expect(scroll).toHaveBeenCalledTimes(1);
      window.innerWidth = 1280;
      await userEvent.click(screen.getByRole("row", { name: /Stop loss/ }));
      expect(scroll).toHaveBeenCalledTimes(1);
    } finally {
      Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
      delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("without scrollIntoView (jsdom) selecting a row on a narrow screen still works", async () => {
    const width = window.innerWidth;
    try {
      Object.defineProperty(window, "innerWidth", { value: 500, configurable: true, writable: true });
      setup();
      renderApp("/charts/intraday");
      await chart();
      await userEvent.click(screen.getByRole("row", { name: /Stop loss/ }));
      expect(screen.getByRole("heading", { name: "Selected position" })).toBeInTheDocument();
    } finally {
      Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
    }
  });

  it("the views are rebuilt when the tab changes: a selection does not follow (also without the page boundary that is keyed by path)", async () => {
    setup();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false, staleTime: Infinity } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/charts/intraday"]}>
          <Routes><Route path="/charts/:portfolio" element={<ChartsPage />} /></Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await chart();
    await userEvent.click(screen.getByRole("row", { name: /Stop loss/ }));
    expect(await screen.findByRole("heading", { name: "Selected position" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Scalping Experimental PAPER" }));
    await screen.findByRole("heading", { name: "Scalping Experimental PAPER" });
    await userEvent.click(screen.getByRole("tab", { name: "Intraday PAPER" }));
    await screen.findByRole("heading", { name: "Intraday PAPER" });
    await chart();
    expect(screen.queryByRole("heading", { name: "Selected position" })).toBeNull();
    expect(screen.getByRole("row", { name: /Stop loss/ })).toHaveAttribute("aria-selected", "false");
  });
});

describe("a focus that is not a time, and the live candle across an account switch", () => {
  it("a NaN focus is no focus and does not loop", () => {
    const candles: Candle[] = Array.from({ length: 80 }, (_, i) => ({ t: T0 + i * 15 * 60_000, o: 1000, h: 1002, l: 998, c: 1001, v: 1 }));
    const chart = (focusT?: number) => <CandleChart candles={candles} digits={2} tfMinutes={15} height={300} label="nan chart" initialCount={30} focusT={focusT} />;
    const { container, rerender } = render(chart(Number.NaN));
    const newest = [...container.querySelectorAll("g[data-t]")].map((g) => g.getAttribute("data-t"));
    expect(newest.at(-1)).toBe(String(candles.at(-1)!.t)); // the newest bars, as without a focus
    rerender(chart(T0 + 20 * 15 * 60_000));
    rerender(chart(Number.NaN)); // from a real focus to NaN: the view stays, no "Too many re-renders"
    rerender(chart(Number.POSITIVE_INFINITY));
    expect(container.querySelectorAll("g[data-t]").length).toBe(30);
  });

  it("after an account switch the forming candle starts again from the new account's quote", async () => {
    const minute = Math.floor(Date.now() / 60_000) * 60_000;
    const m1 = (source: object, base: number) => ({
      ...barsView(source, 1, base), timeframe: "M1",
      bars: Array.from({ length: 80 }, (_, i) => ({ time: iso(minute - (80 - i) * 60_000), open: base, high: base + 1, low: base - 1, close: base + 0.2, tick_volume: 10 })),
    });
    const quote = (source: object, bid: number) => tickView(source, { bid, ask: bid + 0.2, time: iso(minute + 2_000), age_seconds: 1 });
    const NEW = { ...SRC_SCALP, account_login_masked: "*****111" };
    const { fetchMock } = setup({ "market/bars:ea-scalping": m1(SRC_SCALP, 1000), "market/ticks:ea-scalping": quote(SRC_SCALP, 1000) });
    const base = fetchMock.getMockImplementation()!;
    let switched = false;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (switched && /\/market\/XAUUSD\/bars/.test(url)) return new Response(JSON.stringify(m1(NEW, 1050)), { status: 200 });
      if (switched && url.includes("/market/ticks?terminal=ea-scalping")) return new Response(JSON.stringify(quote(NEW, 1050)), { status: 200 });
      return base(input, init);
    });
    const { client } = renderApp("/charts/scalping");
    const svg = await chart();
    const header = () => svg.closest("div.min-w-0")!;
    await waitFor(() => expect(header()).toHaveTextContent(/O\s*1,000\.00/)); // the candle started from the first quote
    switched = true; // account switch: bars AND quotes now come from the new account
    await act(async () => { await client.refetchQueries({ queryKey: ["bars"] }); await client.refetchQueries({ queryKey: ["live-ticks"] }); });
    await waitFor(() => expect(header()).toHaveTextContent(/C\s*1,050\.00/));
    expect(header()).toHaveTextContent(/O\s*1,050\.00/); // not O 1,000 with a +5 % move
    expect(header()).toHaveTextContent(/L\s*1,050\.00/);
  });
});

// ---- v03.27.0-rc2: a position is drawn only on the candles of the terminal (and account) that priced it ----
const SRC_ELSEWHERE = { ...SRC_SCALP, account_login_masked: "*****999" }; // another account on the same terminal
const NO_SOURCE = { terminal_id: null, broker_server: null, account_type: null, account_login_masked: null };
const signal = (minute: number, terminal_id: string | null, login: string | null = null) => ({ at: iso(T0 + minute * 60_000), side: "BUY" as const, strategy: "breakout", accepted: true, code: null, source: { ...NO_SOURCE, terminal_id, account_login_masked: login } });
/** Similar prices on purpose: only the recorded terminal may decide where a position is drawn. */
const both = (extra: ChartPosition[] = []) => [
  position("p1-a", 10, {}, SRC_PRIMARY), position("p1-b", 20, {}, SRC_PRIMARY),
  position("p2-a", 12, {}, SRC_SCALP), position("p2-b", 22, {}, SRC_SCALP), ...extra,
];
const protocol = (terminal: "primary" | "ea-scalping", over: Partial<TradeChartView> = {}) =>
  view("scalping", { source: terminal === "primary" ? SRC_PRIMARY : SRC_SCALP, positions: both(), ...over });
const bothTerminals = (over: Record<string, unknown> = {}) => setup({ "market/bars:primary": barsView(SRC_PRIMARY, 1), "market/ticks:primary": tickView(SRC_PRIMARY), ...over });
const drawn = (svg: Element) => [...svg.querySelectorAll("[data-trade]")].map((g) => g.getAttribute("data-trade")).sort();
const caption = () => screen.getByTitle("Market data source").textContent;
const marketTerminals = (calls: Array<{ url: string }>) => new Set(urls(calls).filter((u) => u.includes("/market/")).map((u) => /terminal=([\w-]+)/.exec(u)?.[1]));

describe("chart source binding", () => {
  it("protocol 2: the positions of ea-scalping are drawn on its candles only, the other terminal is not even requested", async () => {
    const { calls } = bothTerminals({ "charts/scalping": protocol("ea-scalping") });
    renderApp("/charts/scalping");
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["p2-a", "p2-b"]));
    expect(caption()).toContain("Synthetic-Raw");
    expect(marketTerminals(calls)).toEqual(new Set(["ea-scalping"]));
    expect(screen.getByText("Positions not drawn on these candles")).toBeInTheDocument();
    expect(screen.getByText(/^2 position\(s\) were priced by another terminal or account/)).toBeInTheDocument();
    expect(screen.getAllByRole("row").filter((r) => /p1|synthetic/.test(r.textContent ?? "")).length).toBe(4); // nothing is hidden from the table
    const group = screen.getByRole("group", { name: "Chart terminal" });
    expect(within(group).getByRole("button", { name: "MT5 *****870 · Raw Spread" })).toHaveAttribute("aria-pressed", "true");
    expect(within(group).getByRole("button", { name: "MT5 *****361 · Standard" })).toHaveAttribute("aria-pressed", "false");
  });

  it("protocol 1: the positions of primary are drawn on its candles only, and the choice shows the other terminal with its own positions", async () => {
    const { calls } = bothTerminals({ "charts/scalping": protocol("primary", { signals: [signal(15, "primary"), signal(16, "ea-scalping"), signal(17, null)] }) });
    renderApp("/charts/scalping");
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["p1-a", "p1-b"]));
    expect(caption()).toContain("Synthetic-Demo");
    expect(marketTerminals(calls)).toEqual(new Set(["primary"])); // no request for the other terminal before it is needed
    expect(svg.querySelectorAll("path[data-marker-t]")).toHaveLength(1); // only the signal of the shown terminal; the unknown one is never drawn
    await userEvent.click(screen.getByRole("button", { name: "MT5 *****870 · Raw Spread" }));
    await waitFor(() => expect(caption()).toContain("Synthetic-Raw"));
    expect(drawn(await chart())).toEqual(["p2-a", "p2-b"]);
    expect(marketTerminals(calls)).toEqual(new Set(["primary", "ea-scalping"]));
    expect(screen.getByRole("button", { name: "MT5 *****870 · Raw Spread" })).toHaveAttribute("aria-pressed", "true");
    expect((await chart()).querySelectorAll("path[data-marker-t]")).toHaveLength(1); // the signal of ea-scalping
  });

  it("no market request is made before the first answer of the scalping view", async () => {
    const { calls } = bothTerminals({ "charts/scalping": protocol("primary") });
    const inner = globalThis.fetch;
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => (String(input).includes("/charts/scalping") ? gate.then(() => inner(input, init)) : inner(input, init)));
    renderApp("/charts/scalping");
    await screen.findByRole("heading", { name: "Scalping Experimental PAPER" });
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(urls(calls).filter((u) => u.includes("/market/"))).toEqual([]);
    expect(screen.getByText(/Loading bars/)).toBeInTheDocument();
    release();
    await chart();
    expect(marketTerminals(calls)).toEqual(new Set(["primary"]));
  });

  it("selecting a position of the other terminal switches the candles first, then focuses it; a second click clears it", async () => {
    const { calls } = bothTerminals({ "charts/scalping": protocol("primary") });
    renderApp("/charts/scalping");
    await chart();
    const rows = () => screen.getAllByRole("row");
    const other = rows().find((r) => r.getAttribute("aria-selected") !== null && within(r).queryByText("MT5 *****870 · Raw Spread") && /20|^/.test(r.textContent ?? ""))!;
    await userEvent.click(other);
    await waitFor(() => expect(caption()).toContain("Synthetic-Raw"));
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["p2-a", "p2-b"]));
    expect(marketTerminals(calls)).toEqual(new Set(["primary", "ea-scalping"]));
    expect(svg.querySelectorAll('line[data-level="SL"]')).toHaveLength(1); // the selected one: its levels are drawn
    expect(svg.querySelector("[data-trade][data-selected]")).not.toBeNull();
    expect(screen.getByRole("heading", { name: "Selected position" })).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("row").find((r) => r.getAttribute("aria-selected") === "true")!);
    expect(screen.queryByRole("heading", { name: "Selected position" })).toBeNull();
    expect(caption()).toContain("Synthetic-Raw"); // clearing does not switch back
  });

  it("every position says in the table which terminal priced it (Scalping only)", async () => {
    bothTerminals({ "charts/scalping": protocol("primary", { positions: both([position("p-x", 30, {}, NO_SOURCE)]) }) });
    renderApp("/charts/scalping");
    const table = (await screen.findByRole("heading", { name: "Closed positions" })).closest("section")!;
    expect(within(table).getAllByText("MT5 *****361 · Standard")).toHaveLength(2);
    expect(within(table).getAllByText("MT5 *****870 · Raw Spread")).toHaveLength(2);
    expect(within(table).getAllByText("Terminal not recorded")).toHaveLength(1);
    document.body.innerHTML = "";
    setup();
    renderApp("/charts/intraday");
    const intraday = (await screen.findByRole("heading", { name: "Closed positions" })).closest("section")!;
    expect(within(intraday).queryByText("MT5 *****361 · Standard")).toBeNull();
  });

  it("a position without a recorded terminal is never drawn, never switches the candles and is warned about", async () => {
    const { calls } = bothTerminals({ "charts/scalping": protocol("primary", { positions: [position("p1-a", 10, {}, SRC_PRIMARY), position("nx", 20, {}, NO_SOURCE)] }) });
    renderApp("/charts/scalping");
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["p1-a"]));
    expect(screen.getByText("Positions without a recorded source")).toBeInTheDocument();
    expect(screen.getByText(/^1 position\(s\) have no recorded terminal/)).toBeInTheDocument();
    expect(screen.queryByText("Positions not drawn on these candles")).toBeNull();
    const before = urls(calls).length;
    await userEvent.click(screen.getAllByRole("row").find((r) => within(r).queryByText("Terminal not recorded"))!);
    expect(screen.getByRole("heading", { name: "Selected position" })).toBeInTheDocument();
    expect(caption()).toContain("Synthetic-Demo");
    expect(svg.querySelectorAll('line[data-level="SL"]')).toHaveLength(0);
    expect(marketTerminals(calls)).toEqual(new Set(["primary"]));
    expect(urls(calls).slice(before).some((u) => u.includes("ea-scalping"))).toBe(false);
    expect(screen.queryByRole("group", { name: "Chart terminal" })).toBeNull(); // nothing to choose: one terminal
  });

  it("the Intraday view draws no position of another terminal or without a source either", async () => {
    setup({ "charts/intraday": view("intraday", { positions: [position("i-ok", 100), position("i-other", 120, {}, SRC_SCALP), position("i-none", 140, {}, NO_SOURCE)] }) });
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["i-ok"]));
    expect(screen.getByText("Positions not drawn on these candles")).toBeInTheDocument();
    expect(screen.getByText("Positions without a recorded source")).toBeInTheDocument();
    expect(screen.getAllByRole("row").filter((r) => /Take profit/.test(r.textContent ?? ""))).toHaveLength(3); // all listed
    expect(screen.queryByRole("group", { name: "Chart terminal" })).toBeNull(); // Intraday has one terminal
  });

  it("another account on the same terminal is another source: its positions are not drawn on these candles", async () => {
    bothTerminals({ "charts/scalping": protocol("ea-scalping", { positions: [position("mine", 10, {}, SRC_SCALP), position("theirs", 20, {}, SRC_ELSEWHERE)] }) });
    renderApp("/charts/scalping");
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["mine"]));
    expect(screen.getByText(/^1 position\(s\) were priced by another terminal or account/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Chart terminal" })).toBeNull(); // same terminal: nothing to switch to
  });

  it.each([
    ["not configured", { instrument: "XAUUSD", broker_symbol: null, timeframe: "M1", state: "not_configured", origin: "unavailable", available: false, detail: "primary is not configured", bars: [] }],
    ["fewer than 2 bars", { ...barsView(SRC_PRIMARY, 1), bars: barsView(SRC_PRIMARY, 1).bars.slice(0, 1) }],
  ])("unavailable candle history (%s): the positions of that terminal are not drawn on another terminal's candles", async (_name, history) => {
    const { calls } = bothTerminals({ "charts/scalping": protocol("primary"), "market/bars:primary": history });
    renderApp("/charts/scalping");
    expect(await screen.findByText("Original market data unavailable")).toBeInTheDocument();
    expect(screen.getByText(/^The candle history of MT5 \*{5}361 · Standard is unavailable: the original market data source of 2 position/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /candlestick chart/ })).toBeNull();
    expect(marketTerminals(calls)).toEqual(new Set(["primary"]));
    await userEvent.click(screen.getByRole("button", { name: "MT5 *****870 · Raw Spread" })); // a deliberate choice shows the other terminal's own positions
    expect(drawn(await chart())).toEqual(["p2-a", "p2-b"]);
  });

  it("the way back to the running experiment's terminal never disappears", async () => {
    bothTerminals({ "charts/scalping": protocol("ea-scalping", { positions: [position("p1-a", 10, {}, SRC_PRIMARY)] }) }); // protocol 2 has no position yet
    renderApp("/charts/scalping");
    await chart();
    await userEvent.click(screen.getByRole("button", { name: "MT5 *****361 · Standard" }));
    await waitFor(() => expect(caption()).toContain("Synthetic-Demo"));
    await userEvent.click(screen.getByRole("button", { name: "MT5 *****870 · Raw Spread" }));
    await waitFor(() => expect(caption()).toContain("Synthetic-Raw"));
    expect(drawn(await chart())).toEqual([]);
  });

  it("a position recorded under another login is listed under that login, not under the terminal's usual account", async () => {
    bothTerminals({ "charts/scalping": protocol("ea-scalping", { positions: [position("theirs", 20, {}, SRC_ELSEWHERE)] }) });
    renderApp("/charts/scalping");
    const table = (await screen.findByRole("heading", { name: "Closed positions" })).closest("section")!;
    expect(within(table).getByText("MT5 *****999 · ea-scalping")).toBeInTheDocument();
    expect(within(table).queryByText("MT5 *****870 · Raw Spread")).toBeNull();
  });

  it("without a recorded broker server, or on candles that name no source, nothing is drawn and the page says why", async () => {
    setup({ "charts/intraday": view("intraday", { positions: [position("i-ok", 100), position("i-old", 140, {}, { ...SRC_PRIMARY, broker_server: null } as unknown as typeof SRC_PRIMARY)] }) });
    renderApp("/charts/intraday");
    const svg = await chart();
    await waitFor(() => expect(drawn(svg)).toEqual(["i-ok"]));
    expect(screen.getByText(/^1 position\(s\) have no recorded terminal or broker server/)).toBeInTheDocument();
    document.body.innerHTML = "";
    setup({ "charts/intraday": view("intraday", { positions: [position("i-ok", 100)] }), "market/bars:primary": { ...barsView(SRC_PRIMARY, 15), source: null } });
    renderApp("/charts/intraday");
    expect(drawn(await chart())).toEqual([]);
    expect(await screen.findByText("Source unknown")).toBeInTheDocument();
    expect(screen.queryByText("Positions not drawn on these candles")).toBeNull(); // it is the candles' source that is missing
  });

  it("after an account switch the earlier account's signals are not drawn either", async () => {
    bothTerminals({ "charts/scalping": protocol("ea-scalping", { positions: [], signals: [signal(15, "ea-scalping", "*****870"), signal(30, "ea-scalping", "*****999"), signal(45, "ea-scalping")] }) });
    renderApp("/charts/scalping");
    const svg = await chart();
    await waitFor(() => expect(svg.querySelectorAll("path[data-marker-t]")).toHaveLength(2)); // its own, and one whose login was never stored
  });

  it("a failed first read shows no quote warning, and a position that cannot be drawn is not called old", async () => {
    bothTerminals({ "charts/scalping": () => new Response("{}", { status: 503 }) });
    renderApp("/charts/scalping");
    expect(await screen.findByText("The terminal of this view is not known yet.", undefined, { timeout: 8000 })).toBeInTheDocument();
    expect(screen.queryByText("Stale or missing quote")).toBeNull();
    document.body.innerHTML = "";
    bothTerminals({ "charts/scalping": protocol("primary", { positions: [position("nx", -600, {}, NO_SOURCE)] }) });
    renderApp("/charts/scalping");
    await chart();
    await userEvent.click(screen.getAllByRole("row").find((r) => within(r).queryByText("Terminal not recorded"))!);
    expect(screen.getByRole("heading", { name: "Selected position" })).toBeInTheDocument();
    expect(screen.queryByText("Older than the loaded bars")).toBeNull();
  }, 15_000);

  it("an older API without terminal_id on the positions draws none of them and says so", async () => {
    const legacy = position("old", 10, {}, { ...SRC_SCALP, terminal_id: undefined } as unknown as typeof SRC_SCALP);
    bothTerminals({ "charts/scalping": protocol("ea-scalping", { positions: [legacy] }) });
    renderApp("/charts/scalping");
    await chart();
    expect(await screen.findByText("Positions without a recorded source")).toBeInTheDocument();
  });
});

describe("mouse on the marks of the chart", () => {
  const candles: Candle[] = Array.from({ length: 60 }, (_, i) => ({ t: T0 + i * 60_000, o: 1000, h: 1002, l: 998, c: 1001, v: 1 }));
  const trade = (id: string, at: number): ChartTrade => ({ id, side: "BUY", tIn: T0 + at * 60_000, tOut: T0 + (at + 3) * 60_000, entry: 1000, exit: 1001, result: "win", evidence: "reliable", text: `BUY ${id}` });
  const draw = (onSelectTrade?: (id: string) => void) => {
    const out = render(<CandleChart candles={candles} digits={2} tfMinutes={1} height={300} label="mouse chart" initialCount={60} trades={[trade("a", 10), trade("b", 30)]} onSelectTrade={onSelectTrade} />);
    return { ...out, svg: out.container.querySelector("svg[aria-label='mouse chart']")!, mark: (id: string) => out.container.querySelector<SVGElement>(`[data-trade="${id}"]`)! };
  };
  const pointer = (type: "pointerDown" | "pointerMove" | "pointerUp", el: Element, x: number, kind = "mouse") => act(() => void fireEvent[type](el, { clientX: x, clientY: 50, pointerId: 1, pointerType: kind, buttons: 1 }));

  it("a label of the chart never takes the click of the mark under it", () => {
    const { svg } = draw(vi.fn()); // jsdom draws nothing: the real browser test taps the marks, this keeps the rule on the chart
    expect(svg.getAttribute("class")).toContain("[&_text]:pointer-events-none");
  });

  it("a click selects once, a tap selects once, a screen reader's click selects once", async () => {
    const pick = vi.fn();
    const { mark } = draw(pick);
    await userEvent.click(mark("a")); // pointer down, up and click, as a mouse
    expect(pick.mock.calls).toEqual([["a"]]);
    pick.mockClear();
    pointer("pointerDown", mark("b"), 300, "touch");
    pointer("pointerUp", mark("b"), 300, "touch");
    fireEvent.click(mark("b"), { detail: 1 });
    expect(pick.mock.calls).toEqual([["b"]]);
    pick.mockClear();
    fireEvent.click(mark("a")); // synthetic: no pointer events at all
    expect(pick.mock.calls).toEqual([["a"]]);
  });

  it("a drag of the chart that starts or ends on a mark selects nothing", () => {
    const pick = vi.fn();
    const { svg, mark } = draw(pick);
    pointer("pointerDown", mark("a"), 200); // starts on a mark
    pointer("pointerMove", svg, 320);
    pointer("pointerUp", svg, 320);
    fireEvent.click(mark("a"), { detail: 1 });
    pointer("pointerDown", svg, 100); // ends on a mark
    pointer("pointerMove", svg, 220);
    pointer("pointerUp", mark("b"), 220);
    fireEvent.click(mark("b"), { detail: 1 });
    expect(pick).not.toHaveBeenCalled();
  });

  it("an upward or downward drag selects nothing, and the next real click right after it does", () => {
    const pick = vi.fn();
    const { mark } = draw(pick);
    const at = (type: "pointerDown" | "pointerMove" | "pointerUp", y: number) => act(() => void fireEvent[type](mark("a"), { clientX: 200, clientY: y, pointerId: 1, pointerType: "touch", buttons: 1 }));
    at("pointerDown", 50); at("pointerMove", 90); at("pointerUp", 90);
    fireEvent.click(mark("a"), { detail: 1 });
    expect(pick).not.toHaveBeenCalled();
    at("pointerDown", 50); at("pointerUp", 50); // at once: a press of its own
    fireEvent.click(mark("a"), { detail: 1 });
    expect(pick.mock.calls).toEqual([["a"]]);
  });

  it("a double click selects once instead of clearing again", async () => {
    const pick = vi.fn();
    await userEvent.dblClick(draw(pick).mark("a"));
    expect(pick.mock.calls).toEqual([["a"]]);
  });

  it("signals and price lines never take the click of a mark under them", () => {
    const { container } = render(<CandleChart candles={candles} digits={2} tfMinutes={1} height={300} label="covered" initialCount={60} livePrice={1001} trades={[trade("a", 10)]} markT={T0 + 10 * 60_000}
      markers={[{ t: T0 + 13 * 60_000, action: "BUY", approved: true, name: "Signal", status: "accepted" }]} onSelectTrade={vi.fn()} />);
    const above = [container.querySelector("path[data-marker-t]")!, container.querySelector('[data-line="live"] line')!, [...container.querySelectorAll("text")].find((x) => x.textContent === "this signal")!];
    for (const el of above) expect(el.closest('g[pointer-events="none"]')).not.toBeNull();
  });

  it("the keyboard is unchanged and a click that follows Enter or Space does not select twice", () => {
    const pick = vi.fn();
    const { mark } = draw(pick);
    expect(fireEvent.keyDown(mark("a"), { key: "Enter" })).toBe(false);
    fireEvent.click(mark("a")); // a click a browser or reader adds after the key
    expect(fireEvent.keyDown(mark("a"), { key: " " })).toBe(false);
    expect(pick.mock.calls).toEqual([["a"], ["a"]]);
    expect(mark("b")).toHaveAttribute("tabindex", "0"); // the newest mark holds the one tab stop
    expect(mark("a")).toHaveAttribute("tabindex", "-1");
  });

  it("the thin marks have a wider invisible target and a pointer cursor, only when they can be selected", () => {
    const withPick = draw(vi.fn());
    const hit = withPick.container.querySelector('[data-trade-hit="a"]')!;
    expect(hit.getAttribute("pointer-events")).toBe("all");
    expect(Number(hit.querySelector("line")!.getAttribute("stroke-width"))).toBeGreaterThanOrEqual(12);
    expect(withPick.mark("a").getAttribute("class")).toContain("cursor-pointer");
    withPick.unmount();
    const plain = draw();
    expect(plain.container.querySelector("[data-trade-hit]")).toBeNull();
    expect(plain.mark("a").getAttribute("class")).not.toContain("cursor-pointer");
    fireEvent.click(plain.mark("a"));
  });
});
