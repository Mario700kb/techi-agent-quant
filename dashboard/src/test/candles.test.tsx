import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CandleChart, candleColors, toCandles, type Candle } from "../components/CandleChart";
import type { LiveTickView } from "../api/types";
import { useLiveCandles } from "../components/market";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

function series(n: number, start = Date.UTC(2026, 10, 20, 0, 0)): Candle[] {
  return Array.from({ length: n }, (_, i) => {
    const o = 1.08 + i * 0.0001;
    const c = o + (i % 2 ? 0.0002 : -0.0001);
    return { t: start + i * 15 * 60_000, o, h: Math.max(o, c) + 0.0001, l: Math.min(o, c) - 0.0001, c, v: 100 + i };
  });
}

describe("candles", () => {
  it("converts API bars and follows the colour preference", () => {
    const [candle] = toCandles([{ time: "2026-11-20T10:00:00Z", open: 1, high: 2, low: 0.5, close: 1.5, tick_volume: 7 }]);
    expect(candle).toEqual({ t: Date.parse("2026-11-20T10:00:00Z"), o: 1, h: 2, l: 0.5, c: 1.5, v: 7 });
    expect(candleColors("green_up").up).toBe("var(--ok)");
    expect(candleColors("red_up").up).toBe("var(--bad)");
    expect(candleColors("colorblind")).toEqual({ up: "#38bdf8", down: "#f97316" });
  });

  describe("chart", () => {
    beforeEach(() => {
      vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    });
    afterEach(() => vi.restoreAllMocks());

    it("draws candles, the AI markers and the PAPER levels", () => {
      const candles = series(60);
      const entryT = candles[50]!.t;
      render(
        <CandleChart candles={candles} digits={5} tfMinutes={15} height={300} label="EURUSD M15 test chart"
          markers={[{ t: candles[40]!.t, action: "BUY", approved: true }, { t: candles[45]!.t, action: "SELL", approved: false }]}
          levels={[{ t: entryT, side: "BUY", entry: 1.0845, sl: 1.083, tp: 1.087, label: "PAPER" }]} />,
      );
      const svg = screen.getByRole("img", { name: "EURUSD M15 test chart" });
      expect(svg.querySelectorAll("rect").length).toBeGreaterThan(60); // bodies + volume
      expect(screen.getByText("AI BUY")).toBeInTheDocument();
      expect(screen.getByText("AI SELL ✕")).toBeInTheDocument(); // rejected by risk: hollow and marked
      expect(screen.getByText("TP 1.08700")).toBeInTheDocument();
      expect(screen.getByText("SL 1.08300")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Zoom in" })).toBeInTheDocument();
    });

    it("colours each volume bar like its candle (up / down)", () => {
      render(<CandleChart candles={series(60)} digits={5} tfMinutes={15} height={300} label="volume colours" />);
      const svg = screen.getByRole("img", { name: "volume colours" });
      const bars = [...svg.querySelectorAll("rect[data-volume]")];
      expect(bars.length).toBeGreaterThan(0);
      const candleFills = new Set([...svg.querySelectorAll("g[data-t] > rect")].map((r) => r.getAttribute("fill")));
      const fills = new Set(bars.map((b) => b.getAttribute("fill")));
      expect(fills.has("var(--line)")).toBe(false);
      expect(fills.size).toBe(2); // up and down, the candles' own colours
      for (const fill of fills) expect(candleFills).toContain(fill);
    });
  });

  it("explains missing bars instead of drawing an empty chart", async () => {
    mockApi(scenarios.empty);
    renderApp("/trading/intraday");
    expect((await screen.findAllByText(/^(No M15 bars for|Bars unavailable)/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/MAQ_GATEWAY_URL/).length).toBeGreaterThan(0);
  });

  it("asks the API for bars of the shown instrument and timeframe (read-only GET)", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/trading");
    await screen.findByText("Trading terminal", { selector: "h1" });
    await vi.waitFor(() => expect(calls.some((c) => /\/market\/[A-Z]+\/bars\?timeframe=M15/.test(c.url))).toBe(true));
    expect(calls.filter((c) => c.url.includes("/bars")).every((c) => c.method === "GET")).toBe(true);
  });
});

describe("live candles", () => {
  const M15 = 15 * 60_000;
  const t0 = Date.UTC(2026, 10, 20, 10, 0);
  const completed: Candle[] = [
    { t: t0, o: 1.08, h: 1.081, l: 1.079, c: 1.0805, v: 10 },
    { t: t0 + M15, o: 1.0805, h: 1.082, l: 1.08, c: 1.0815, v: 12 },
  ];
  const forming: Candle = { t: t0 + 2 * M15, o: 1.0815, h: 1.0818, l: 1.0812, c: 1.0816, v: 5 };
  const tick = (iso: number, bid: number, age = 0.4): LiveTickView => ({
    instrument: "EURUSD", broker_symbol: "EURUSD", bid, ask: bid + 0.0001, time: new Date(iso).toISOString(), age_seconds: age, available: true, detail: null,
  });

  it("moves the forming candle with each tick and keeps its high and low", () => {
    const { result, rerender } = renderHook(({ t }) => useLiveCandles("EURUSD", "M15", completed, forming, t), { initialProps: { t: tick(t0 + 2 * M15 + 60_000, 1.0825) } });
    let last = result.current.candles.at(-1)!;
    expect(result.current.candles).toHaveLength(3);
    expect(last).toMatchObject({ t: forming.t, o: 1.0815, h: 1.0825, l: 1.0812, c: 1.0825 });
    rerender({ t: tick(t0 + 2 * M15 + 120_000, 1.081) });
    last = result.current.candles.at(-1)!;
    expect(last).toMatchObject({ h: 1.0825, l: 1.081, c: 1.081 });
    expect(result.current.live).toBe(true);
  });

  it("does not invent a candle for a period the server gave no bar for (open = first bid seen here)", () => {
    const next = tick(t0 + 3 * M15 + 5_000, 1.083);
    const { result } = renderHook(() => useLiveCandles("EURUSD", "M15", completed, forming, next));
    expect(result.current.candles).toEqual([...completed, forming]); // only the price line moves
    const D1 = 1440 * 60_000;
    const days: Candle[] = [{ t: Date.UTC(2026, 10, 18), o: 1000, h: 1010, l: 990, c: 1005, v: 1 }, { t: Date.UTC(2026, 10, 18) + D1, o: 1005, h: 1020, l: 1000, c: 1010, v: 1 }];
    const d1 = renderHook(() => useLiveCandles("EURUSD", "D1", days, null, tick(days[1]!.t + D1 + 3_600_000, 1012)));
    expect(d1.result.current.candles).toEqual(days);
  });

  it("starts the collected candle again when the bars' source changes (another account); no source behaves as before", () => {
    const M1 = 60_000;
    const bars: Candle[] = [{ t: t0, o: 1000, h: 1001, l: 999, c: 1000.5, v: 3 }];
    const A = { terminal_id: "ea-scalping", broker_server: "S", account_type: "raw_spread", account_login_masked: "*****870" };
    const B = { ...A, account_login_masked: "*****111" };
    const { result, rerender } = renderHook(({ src, bid }) => useLiveCandles("EURUSD", "M1", bars, null, tick(t0 + M1 + 5_000, bid), src), { initialProps: { src: A, bid: 1000 } });
    rerender({ src: A, bid: 999 });
    expect(result.current.candles.at(-1)).toMatchObject({ o: 1000, l: 999, c: 999 });
    rerender({ src: B, bid: 1050 });
    expect(result.current.candles.at(-1)).toMatchObject({ o: 1050, h: 1050, l: 1050, c: 1050 });
    const plain = renderHook(({ bid }) => useLiveCandles("EURUSD", "M1", bars, null, tick(t0 + M1 + 5_000, bid)), { initialProps: { bid: 1000 } });
    plain.rerender({ bid: 1050 });
    expect(plain.result.current.candles.at(-1)).toMatchObject({ o: 1000, h: 1050, c: 1050 }); // without a source: one candle, as before
  });

  it("starts an M1 bar from the tick only right after a completed bar", () => {
    const M1 = 60_000;
    const bars: Candle[] = [{ t: t0, o: 1000, h: 1001, l: 999, c: 1000.5, v: 3 }, { t: t0 + M1, o: 1000.5, h: 1002, l: 1000, c: 1001, v: 4 }];
    const right = renderHook(() => useLiveCandles("EURUSD", "M1", bars, null, tick(t0 + 2 * M1 + 5_000, 1003)));
    expect(right.result.current.candles.at(-1)).toMatchObject({ t: t0 + 2 * M1, o: 1003, h: 1003, l: 1003, c: 1003 });
    const later = renderHook(() => useLiveCandles("EURUSD", "M1", bars, null, tick(t0 + 5 * M1, 1003)));
    expect(later.result.current.candles).toEqual(bars); // a bar is missing in between: nothing is invented
  });

  it("does not move the live candle with a tick the server calls stale", () => {
    const stale = { ...tick(t0 + 2 * M15 + 60_000, 1.0825), freshness: "stale" as const };
    const { result } = renderHook(() => useLiveCandles("EURUSD", "M15", completed, forming, stale));
    expect(result.current.candles.at(-1)).toEqual(forming);
    expect(result.current.live).toBe(false);
  });

  it("ignores an old tick (market closed): nothing is invented", () => {
    const { result } = renderHook(() => useLiveCandles("EURUSD", "M15", completed, null, tick(t0 + 5 * M15, 1.09, 3600)));
    expect(result.current.candles).toEqual(completed);
    expect(result.current.live).toBe(false);
  });
});

describe("chart view and placement", () => {
  const T0 = Date.UTC(2026, 10, 20, 0, 0);
  const M15 = 15 * 60_000;
  const bars = (n: number, from = 0): Candle[] =>
    Array.from({ length: n }, (_, i) => {
      const o = 1000 + ((from + i) % 7);
      return { t: T0 + (from + i) * M15, o, h: o + 2, l: o - 2, c: o + 1, v: 10 };
    });
  const drawn = (svg: Element) => [...svg.querySelectorAll("g[data-t]")].map((g) => Number(g.getAttribute("data-t")));
  const chart = (candles: Candle[], extra: Partial<React.ComponentProps<typeof CandleChart>> = {}) => (
    <CandleChart candles={candles} digits={2} tfMinutes={15} height={300} label="TEST chart" seriesKey="TEST:M15" initialCount={40} {...extra} />
  );
  const svgOf = () => screen.getByRole("img", { name: "TEST chart" });

  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
  });
  afterEach(() => vi.restoreAllMocks());

  it("keeps the operator's zoom when the rolling window moves by a bar", () => {
    const { rerender } = render(chart(bars(80)));
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    const before = drawn(svgOf());
    expect(before.length).toBeLessThan(40);
    rerender(chart(bars(80, 1))); // first candle changed: a new bar arrived
    const after = drawn(svgOf());
    expect(after).toHaveLength(before.length);
    expect(after.at(-1)).toBe(T0 + 80 * M15); // at the right edge it follows the newest bar
  });

  it("keeps a scrolled-back view anchored in time and resets only when the series key changes", () => {
    const { rerender } = render(chart(bars(80)));
    const svg = svgOf();
    fireEvent.pointerDown(svg, { clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(svg, { clientX: 300, pointerId: 1 }); // drag right: back in time
    fireEvent.pointerUp(svg, { pointerId: 1 });
    const before = drawn(svgOf());
    expect(before.at(-1)).toBeLessThan(T0 + 79 * M15);
    rerender(chart(bars(80, 1)));
    expect(drawn(svgOf())).toEqual(before);
    rerender(chart(bars(80, 1), { seriesKey: "OTHER:M15" }));
    expect(drawn(svgOf()).at(-1)).toBe(T0 + 80 * M15);
  });

  it("zooms with the mouse wheel from the first visible render", () => {
    render(chart(bars(80)));
    const svg = svgOf();
    const before = drawn(svg).length;
    const event = new WheelEvent("wheel", { deltaY: -100, bubbles: true, cancelable: true });
    act(() => { svg.dispatchEvent(event); });
    expect(event.defaultPrevented).toBe(true); // a non-passive listener is bound
    expect(drawn(svgOf()).length).toBeLessThan(before);
  });

  it("draws the levels of an open position over the whole chart, and its entry at the next candle after a gap", () => {
    const all = bars(40);
    const gapped = [...all.slice(0, 20), ...all.slice(26)]; // 6 bars missing (e.g. a weekend)
    render(chart(gapped, { initialCount: 34, levels: [{ t: T0 + 22 * M15, side: "BUY", entry: 1003, sl: 1000, tp: 1006, label: "PAPER" }],
      markers: [{ t: T0 + 22 * M15, action: "BUY", approved: true }] }));
    expect(Number(svgOf().querySelector('line[data-level="Entry"]')!.getAttribute("x1"))).toBe(0);
    expect(Number(svgOf().querySelector("path[data-marker-t]")!.getAttribute("data-marker-t"))).toBe(T0 + 26 * M15); // the first candle after the gap
  });

  it("places a marker that lies in a gap on the next candle and drops one before the first candle", () => {
    const all = bars(40);
    const gapped = [...all.slice(0, 20), ...all.slice(26)];
    render(chart(gapped, { initialCount: 34, markers: [{ t: T0 + 22 * M15, action: "BUY", approved: true }, { t: T0 - M15, action: "SELL", approved: true }] }));
    const marks = [...svgOf().querySelectorAll("path[data-marker-t]")];
    expect(marks.map((m) => Number(m.getAttribute("data-marker-t")))).toEqual([T0 + 26 * M15]);
  });

  it("shows every marker of one candle, with a count above three, and lists them all in the hover row", () => {
    const candles = bars(40);
    const at = candles[39]!.t;
    const two = [1, 2].map((k) => ({ t: at, action: "BUY" as const, approved: true, detail: `signal-${k}` }));
    const { rerender } = render(chart(candles, { markers: two }));
    expect(svgOf().querySelectorAll("path[data-marker-t]")).toHaveLength(2);
    act(() => { svgOf().dispatchEvent(Object.assign(new MouseEvent("pointermove", { clientX: 670, clientY: 40, bubbles: true }), { pointerType: "mouse" })); });
    expect(screen.getByText(/signal-1/)).toBeInTheDocument();
    expect(screen.getByText(/signal-2/)).toBeInTheDocument();
    rerender(chart(candles, { markers: Array.from({ length: 5 }, () => ({ t: at, action: "BUY" as const, approved: true })) }));
    expect(svgOf().querySelectorAll("path[data-marker-t]")).toHaveLength(3);
    expect(screen.getByText("×5")).toBeInTheDocument();
  });

  it("names the market source, or says it is unknown", () => {
    const { rerender } = render(chart(bars(40), { source: { terminal_id: "primary", broker_server: "ICMarketsSC-Demo", account_type: "Standard", account_login_masked: "*****361" } }));
    expect(screen.getByText("ICMarketsSC-Demo · primary · *****361 · Standard")).toBeInTheDocument();
    rerender(chart(bars(40), { source: { terminal_id: "raw", broker_server: null, account_type: null, account_login_masked: null } }));
    expect(screen.getByText("raw")).toBeInTheDocument();
    rerender(chart(bars(40)));
    expect(screen.getByText("source unknown")).toBeInTheDocument();
    rerender(chart(bars(40), { compact: true }));
    expect(screen.queryByText("source unknown")).toBeNull();
    expect(document.querySelector('[title="source unknown"]')).not.toBeNull();
  });
});
