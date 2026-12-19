// The price line of a chart: only a fresh quote is the current price; an old one is shown as old.
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveTickView } from "../api/types";
import { InstrumentChart } from "../components/market";

const T0 = Date.UTC(2026, 10, 20, 0, 0);
const M15 = 15 * 60_000;
const barViews = Array.from({ length: 30 }, (_, i) => ({
  time: new Date(T0 + i * M15).toISOString(), open: 1000, high: 1002, low: 998, close: 1001, tick_volume: 10,
}));
let tick: LiveTickView | undefined;

vi.mock("../api/hooks", () => ({
  useBars: () => ({ isPending: false, isError: false, data: { instrument: "TEST", available: true, bars: barViews, detail: null, forming: null, source: null } }),
  useLiveTick: () => tick,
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
  afterEach(() => vi.restoreAllMocks());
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
