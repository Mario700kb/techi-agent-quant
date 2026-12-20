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
  it("never makes an unavailable quote available, and invents nothing without an answer", () => {
    const old = kept({ available: false, freshness: "unavailable" });
    expect(withLivePrice(old, price())).toBe(old);
    expect(withLivePrice(undefined, price())).toBeUndefined();
  });
});
