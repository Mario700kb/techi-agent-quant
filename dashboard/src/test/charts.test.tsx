// Trading charts (CH-2): two independent views, each on its own terminal and portfolio. Synthetic prices near 1000; the API is mocked.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChartPosition, TradeChartView } from "../api/charts";
import { CandleChart, MAX_DRAWN_TRADES, type Candle, type ChartTrade } from "../components/CandleChart";
import { CHART_VIEWS } from "../components/tradeCharts";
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

const barsView = (source: object, minutes: number) => ({
  instrument: "XAUUSD", broker_symbol: "XAUUSD", timeframe: "M15", state: "connected", origin: "demo", available: true, detail: null, forming: null, source,
  bars: Array.from({ length: 80 }, (_, i) => {
    const o = 1000 + Math.sin(i / 5) * 3;
    return { time: iso(T0 + i * minutes * 60_000), open: o, high: o + 1.5, low: o - 1.5, close: o + 0.4, tick_volume: 100 + i };
  }),
});
const tickView = (source: object, over: object = {}) => ({
  state: "connected", origin: "demo", observed_at: iso(Date.now()), source,
  ticks: [{ instrument: "XAUUSD", broker_symbol: "XAUUSD", bid: 1001.2, ask: 1001.4, time: iso(Date.now() - 1000), age_seconds: 1, available: true, detail: null, freshness: "fresh", ...over }],
});

const position = (id: string, minute: number, over: Partial<ChartPosition> = {}, source = SRC_PRIMARY): ChartPosition => ({
  id, strategy: "synthetic", side: "BUY", status: "closed", volume: 0.1, opened_at: iso(T0 + minute * 60_000), closed_at: iso(T0 + (minute + 40) * 60_000), expires_at: null,
  held_seconds: 2400, entry_price: 1001, exit_price: 1003, stop_loss: 999.5, take_profit: 1003, close_reason: "take_profit", net: 20, net_r: 1.3, evidence: "recorded", notes: [], source, ...over,
});
const account = { initial_balance: 10000, balance: 10050, equity: 10060, realized: 50, closed: 3, drawdown: { current: 10, current_share: 0.001, max: 40, max_share: 0.004 } };
const view = (portfolio: "intraday" | "scalping", over: Partial<TradeChartView> = {}): TradeChartView => ({
  portfolio, data_origin: "paper", instrument: "XAUUSD", as_of: iso(Date.now()), notice: "Synthetic PAPER results, not broker results.", status: "running", status_reason: null, currency: "USD",
  source: portfolio === "intraday" ? SRC_PRIMARY : SRC_SCALP, positions: [], signals: [], blockers: [], account, ...over,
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
  signals: [{ at: iso(T0 + 200 * 60_000), side: "BUY", strategy: "breakout", accepted: true, code: null }, { at: iso(T0 + 210 * 60_000), side: "SELL", strategy: "breakout", accepted: false, code: "spread_too_wide" }],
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
const chart = async () => screen.findByRole("img", { name: /XAUUSD .* candlestick chart/ });
const urls = (calls: Array<{ url: string }>) => calls.map((c) => c.url);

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
    const empty = { initial_balance: null, balance: null, equity: null, realized: null, closed: null, drawdown: { current: null, current_share: null, max: null, max_share: null } };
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
    expect(screen.queryByRole("img", { name: /candlestick chart/ })).toBeNull();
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
    expect(screen.getByText("Another source")).toBeInTheDocument();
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
