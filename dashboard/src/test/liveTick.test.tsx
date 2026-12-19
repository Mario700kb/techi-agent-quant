// The hooks every chart uses: a kept tick must expire for MT5 and for crypto; and what a screen reader hears.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { TICK_TTL_MS, useCryptoTick, useLiveTick } from "../api/hooks";
import type { LiveTicksView } from "../api/types";
import { CandleChart, type Candle } from "../components/CandleChart";

const answer = { state: "connected", origin: "demo", observed_at: "", ticks: [{ instrument: "TEST", broker_symbol: "TEST", bid: 1000, ask: 1000.2, time: new Date().toISOString(), age_seconds: 1, available: true, detail: null, freshness: "fresh" }] } as unknown as LiveTicksView;
const wrapperFor = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
};

describe("a live tick", () => {
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
  it.each([["MT5", "ticks", useLiveTick], ["crypto", "cryptoTicks", useCryptoTick]] as const)("of %s expires when requests fail", async (_, call, hook) => {
    const ask = vi.spyOn(api, call).mockResolvedValueOnce(answer).mockRejectedValue(new Error("down"));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { result } = renderHook(() => hook("TEST"), { wrapper: wrapperFor() });
    await waitFor(() => expect(result.current?.freshness).toBe("fresh"));
    await act(() => vi.advanceTimersByTimeAsync(TICK_TTL_MS + 1000));
    expect(result.current?.freshness).toBe("stale");
    expect(ask.mock.calls.length).toBeGreaterThan(1);
  });
});

describe("the candle chart", () => {
  const T0 = Date.UTC(2026, 10, 20);
  const bars = (from: number, n = 60): Candle[] => Array.from({ length: n }, (_, i) => ({ t: T0 + (from + i) * 900_000, o: 1000, h: 1002, l: 998, c: 1001, v: 1 }));
  beforeEach(() => { vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800); });
  afterEach(() => vi.restoreAllMocks());
  const chart = (from: number) => <CandleChart candles={bars(from)} digits={2} tfMinutes={15} height={300} initialCount={30} seriesKey="TEST:M15" label="TEST chart" staleQuote={{ price: 1000, text: "last tick 3 h ago" }} />;

  it("tells a screen reader that the price is old", () => {
    render(chart(0));
    expect(screen.getByRole("img", { name: /TEST chart.*last tick 3 h ago/ })).toBeInTheDocument();
  });

  it("keeps the dragged view when the window rolls during the drag", () => {
    const { container, rerender } = render(chart(0));
    const svg = screen.getByRole("img", { name: /TEST chart/ });
    const last = () => Number([...container.querySelectorAll("[data-t]")].at(-1)!.getAttribute("data-t"));
    const move = (type: "pointerDown" | "pointerMove", x: number) => act(() => void fireEvent[type](svg, { clientX: x, clientY: 50, pointerId: 1, pointerType: "mouse", buttons: 1 }));
    move("pointerDown", 400);
    move("pointerMove", 600);
    const held = last();
    rerender(chart(1)); // one new bar: the oldest candle leaves the window
    move("pointerMove", 600);
    expect(last()).toBe(held);
  });
});
