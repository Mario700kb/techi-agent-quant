// MT-4: a live price only ever enters the kept answer of its own terminal and account, and never goes back in time. Synthetic.
import { describe, expect, it } from "vitest";
import { withLivePrice, type LivePrice } from "../api/hooks";
import type { LiveTicksView } from "../api/types";

const source = { terminal_id: "ea-scalping", broker_server: "Synthetic-Demo", account_type: "raw_spread", account_login_masked: "*****870" };
const at = (ms: number) => new Date(Date.UTC(2031, 2, 5, 10, 0, 0, ms)).toISOString();
const kept = (over: object = {}): LiveTicksView => ({ state: "connected", origin: "demo", observed_at: at(0), source,
  ticks: [{ instrument: "XAUUSD", broker_symbol: "XAUUSD", bid: 1000, ask: 1000.1, time: at(100), age_seconds: 0.1, available: true, detail: null, freshness: "fresh", ...over }] }) as LiveTicksView;
const price = (over: Partial<LivePrice> = {}): LivePrice => ({ terminal: "ea-scalping", instrument: "XAUUSD", bid: 1001, ask: 1001.1, time: at(300), age_seconds: 0.05, source, ...over });

describe("withLivePrice", () => {
  it("takes a later price of the same source", () => {
    expect(withLivePrice(kept(), price())?.ticks[0]).toMatchObject({ bid: 1001, ask: 1001.1, time: at(300), freshness: "fresh" });
  });
  it.each([
    ["an earlier one", price({ time: at(50) })], ["the same moment", price({ time: at(100) })], ["another instrument", price({ instrument: "EURUSD" })],
    ["another terminal", price({ terminal: "primary" })], ["another account", price({ source: { ...source, account_login_masked: "*****361" } })],
  ])("leaves the answer alone for %s", (_, p) => {
    const old = kept();
    expect(withLivePrice(old, p)).toBe(old);
  });
  it.each(["stale", "market_closed", "unavailable"])("never freshens a %s answer: the next read decides whether the market is open", (freshness) => {
    const old = kept({ freshness });
    expect(withLivePrice(old, price())).toBe(old);
  });
  it("still takes a price from an older server that names no freshness", () => {
    expect(withLivePrice(kept({ freshness: undefined }), price())?.ticks[0]?.bid).toBe(1001);
  });
  it("never makes an unavailable quote available, and invents nothing without an answer", () => {
    const old = kept({ available: false, freshness: "unavailable" });
    expect(withLivePrice(old, price())).toBe(old);
    expect(withLivePrice(undefined, price())).toBeUndefined();
  });
});

describe("the price listener", () => {
  it("writes only a price that was taken, so that the base read keeps its own time", async () => {
    const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
    const { renderHook } = await import("@testing-library/react");
    const { createElement } = await import("react");
    const { vi } = await import("vitest");
    const { useLiveUpdates } = await import("../api/hooks");
    const heard: Record<string, (e: { data: string }) => void> = {};
    vi.stubGlobal("EventSource", class { onerror = null; addEventListener(type: string, fn: (e: { data: string }) => void) { heard[type] = fn; } close() { /* nothing is open */ } });
    const client = new QueryClient(), key = ["live-ticks", "ea-scalping"];
    client.setQueryData(key, kept(), { updatedAt: 1 });
    renderHook(() => useLiveUpdates(), { wrapper: ({ children }) => createElement(QueryClientProvider, { client }, children) });
    heard.price!({ data: JSON.stringify(price({ source: { ...source, account_login_masked: "*****361" } })) });
    expect(client.getQueryState(key)?.dataUpdatedAt).toBe(1);
    heard.price!({ data: JSON.stringify(price()) });
    expect(client.getQueryState(key)?.dataUpdatedAt).toBeGreaterThan(1);
    expect(client.getQueryData<LiveTicksView>(key)?.ticks[0]?.bid).toBe(1001);
    vi.unstubAllGlobals();
  });
});
