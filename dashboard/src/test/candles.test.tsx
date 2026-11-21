import { render, renderHook, screen } from "@testing-library/react";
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
    expect(candleColors("green_up").up).toBe("#22ab76");
    expect(candleColors("red_up").up).toBe("#e5534b");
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
      expect(screen.getByText("TP · PAPER")).toBeInTheDocument();
      expect(screen.getByText("SL · PAPER")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Zoom in" })).toBeInTheDocument();
    });
  });

  it("explains missing bars instead of drawing an empty chart", async () => {
    mockApi(scenarios.empty);
    renderApp("/trading");
    expect((await screen.findAllByText(/No M15 bars for/)).length).toBeGreaterThan(0);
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

  it("opens a new candle when the tick falls into the next period", () => {
    const { result } = renderHook(() => useLiveCandles("EURUSD", "M15", completed, forming, tick(t0 + 3 * M15 + 5_000, 1.083)));
    expect(result.current.candles).toHaveLength(4); // forming kept, then the new one
    expect(result.current.candles.at(-1)).toMatchObject({ t: t0 + 3 * M15, o: 1.083, h: 1.083, l: 1.083, c: 1.083 });
  });

  it("ignores an old tick (market closed): nothing is invented", () => {
    const { result } = renderHook(() => useLiveCandles("EURUSD", "M15", completed, null, tick(t0 + 5 * M15, 1.09, 3600)));
    expect(result.current.candles).toEqual(completed);
    expect(result.current.live).toBe(false);
  });
});
