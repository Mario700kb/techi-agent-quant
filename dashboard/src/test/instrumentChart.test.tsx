// The price line of a chart: only a fresh quote is the current price; an old one is shown as old.
import { render, screen } from "@testing-library/react";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveTickView, MarketSource } from "../api/types";
import { InstrumentChart, LiveBadge } from "../components/market";

const T0 = Date.UTC(2026, 10, 20, 0, 0);
const M15 = 15 * 60_000;
const barViews = Array.from({ length: 30 }, (_, i) => ({
  time: new Date(T0 + i * M15).toISOString(), open: 1000, high: 1002, low: 998, close: 1001, tick_volume: 10,
}));
let tick: LiveTickView | undefined;
let barsSource: MarketSource | null = null;
let quoteSource: MarketSource | undefined;
const refetchBars = vi.fn();

vi.mock("../api/hooks", () => ({
  useBars: () => ({ isPending: false, isError: false, data: { instrument: "TEST", available: true, bars: barViews, detail: null, forming: null, source: barsSource }, refetch: refetchBars }),
  useLiveTick: () => tick,
  useLiveSource: () => quoteSource,
  useSignalPaper: () => ({ data: { open: [] } }),
  useSignals: () => ({ data: { items: [] } }),
}));

const quote = (over: Partial<LiveTickView>): LiveTickView => ({
  instrument: "TEST", broker_symbol: "TEST", bid: 1003, ask: 1003.2, time: new Date(T0).toISOString(), age_seconds: 0.5, available: true, detail: null, ...over,
});

describe("instrument chart price line", () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    refetchBars.mockClear();
    barsSource = null;
    quoteSource = undefined;
  });
  const svg = () => screen.getByRole("img", { name: /TEST M15 candlestick chart/ });

  it("draws a fresh quote as the live line", () => {
    tick = quote({ freshness: "fresh" });
    render(<InstrumentChart instrument="TEST" height={300} />);
    expect(svg().querySelector('[data-line="live"]')).not.toBeNull();
    expect(svg().querySelector('[data-line="stale"]')).toBeNull();
  });

  it("draws an old quote as an old price with its age, never as live", () => {
    tick = quote({ freshness: "market_closed", age_seconds: 3 * 3600 });
    render(<InstrumentChart instrument="TEST" height={300} />);
    expect(svg().querySelector('[data-line="live"]')).toBeNull();
    expect(svg().querySelector('[data-line="stale"] line')).toHaveAttribute("stroke-dasharray");
    expect(svg().textContent).toContain("last tick 3 h ago");
  });

  it("draws no live price for a quote of another account than the bars, and reads the bars again once", () => {
    const own = { terminal_id: "primary", broker_server: "S", account_type: "standard", account_login_masked: "*****361" };
    barsSource = own;
    tick = quote({ freshness: "fresh" });
    quoteSource = { ...own, account_login_masked: "*****999" };
    const { rerender } = render(<InstrumentChart instrument="TEST" height={300} />);
    expect(svg().querySelector('[data-line="live"]')).toBeNull();
    expect(svg().querySelector('[data-line="stale"]')).toBeNull();
    expect(screen.getByText("Quote from another account")).toBeInTheDocument();
    expect(refetchBars).toHaveBeenCalledTimes(1);
    rerender(<InstrumentChart instrument="TEST" height={300} />);
    expect(refetchBars).toHaveBeenCalledTimes(1); // once, not at every render
    barsSource = quoteSource; // the bars are read again: the same account
    rerender(<InstrumentChart instrument="TEST" height={300} />);
    expect(screen.queryByText("Quote from another account")).toBeNull();
    expect(svg().querySelector('[data-line="live"]')).not.toBeNull();
  });

  it("after an account switch the forming candle starts again from the new account's quote", () => {
    const M1 = 60_000;
    const at = T0 + 29 * M15 + M1 + 5_000; // right after the last completed bar: an M1 bar may start from the tick
    const A = { terminal_id: "primary", broker_server: "S", account_type: "standard", account_login_masked: "*****361" };
    barsSource = A;
    tick = quote({ freshness: "fresh", bid: 1003, time: new Date(at).toISOString() });
    const { rerender } = render(<InstrumentChart instrument="TEST" timeframe="M1" height={300} />);
    tick = quote({ freshness: "fresh", bid: 1002, time: new Date(at).toISOString() });
    rerender(<InstrumentChart instrument="TEST" timeframe="M1" height={300} />);
    // the values of a bar stand under the pointer
    const point = () => act(() => { screen.getByRole("img", { name: /TEST M1 candlestick chart/ }).dispatchEvent(Object.assign(new MouseEvent("pointermove", { clientX: 670, clientY: 40, bubbles: true }), { pointerType: "mouse" })); });
    const header = () => screen.getByRole("img", { name: /TEST M1 candlestick chart/ }).closest("div.min-w-0")!;
    point();
    expect(header()).toHaveTextContent(/O\s*1,003\.00/);
    barsSource = { ...A, account_login_masked: "*****111" }; // bars and quotes now from the new account
    tick = quote({ freshness: "fresh", bid: 1050, time: new Date(at).toISOString() });
    rerender(<InstrumentChart instrument="TEST" timeframe="M1" height={300} />);
    point();
    expect(header()).toHaveTextContent(/O\s*1,050\.00/);
    expect(header()).toHaveTextContent(/L\s*1,050\.00/);
  });

  it("an older API without a source keeps drawing the live price; a part that is unknown never counts as a difference", () => {
    tick = quote({ freshness: "fresh" });
    barsSource = { terminal_id: "primary", broker_server: "S", account_type: "standard", account_login_masked: "*****361" };
    const { unmount } = render(<InstrumentChart instrument="TEST" height={300} />); // no quote source at all
    expect(svg().querySelector('[data-line="live"]')).not.toBeNull();
    unmount();
    quoteSource = { terminal_id: "primary", broker_server: "S", account_type: null, account_login_masked: null };
    render(<InstrumentChart instrument="TEST" height={300} />);
    expect(svg().querySelector('[data-line="live"]')).not.toBeNull();
    expect(refetchBars).not.toHaveBeenCalled();
  });

  it("trusts the server verdict over a small age, and falls back to the age rule when there is none", () => {
    tick = quote({ freshness: "stale", age_seconds: 1 });
    const { unmount } = render(<InstrumentChart instrument="TEST" height={300} />);
    expect(svg().querySelector('[data-line="live"]')).toBeNull();
    unmount();
    tick = quote({ age_seconds: 5000 }); // an older payload without the field
    render(<InstrumentChart instrument="TEST" height={300} />);
    expect(svg().querySelector('[data-line="live"]')).toBeNull();
    expect(svg().querySelector('[data-line="stale"]')).not.toBeNull();
  });
});

describe("a quote is live only while answers arrive", () => {
  afterEach(() => vi.useRealTimers());
  it("expires a fresh tick when the API stops answering", async () => {
    const { useExpiring, TICK_TTL_MS } = await vi.importActual<typeof import("../api/hooks")>("../api/hooks");
    vi.useFakeTimers();
    const answeredAt = Date.now();
    const { result } = renderHook(() => useExpiring(quote({ freshness: "fresh", age_seconds: 1 }), answeredAt));
    expect(result.current?.freshness).toBe("fresh");
    act(() => void vi.advanceTimersByTime(TICK_TTL_MS + 100));
    expect(result.current?.freshness).toBe("stale");
    act(() => void vi.advanceTimersByTime(60_000));
    expect(result.current!.age_seconds!).toBeGreaterThan(60); // the shown age goes on growing
  });

  it("the badge says LIVE only for a fresh quote of a few seconds", () => {
    const { rerender } = render(<LiveBadge tick={quote({ freshness: "fresh", age_seconds: 2 })} />);
    expect(screen.getByText("LIVE PRICE")).toBeInTheDocument();
    for (const over of [{ freshness: "fresh", age_seconds: 115 }, { freshness: "stale", age_seconds: 2 }] as const) {
      rerender(<LiveBadge tick={quote(over)} />);
      expect(screen.queryByText("LIVE PRICE")).toBeNull();
    }
    rerender(<LiveBadge tick={quote({ freshness: "unavailable", age_seconds: -7200 })} />);
    expect(screen.queryByText(/-/)).toBeNull();
  });
});
