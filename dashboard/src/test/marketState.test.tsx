// OD-66: the market of one terminal in words. Synthetic states only.
import { render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import type { MarketStatusView } from "../api/types";
import { MARKET_REASON, MarketState } from "../components/marketState";
import { SQ } from "../lib/i18n-sq";

const base: MarketStatusView = {
  state: "open", reason: null, detail: null, terminal_id: "ea-scalping", checked_at: "2026-12-31T12:00:00Z", holiday: false, published: null, closes_at: "2026-12-31T22:00:00Z", reopens_at: null,
  basis: "schedule", entries_from: null, trade_allowed: true, trade_checked_at: "2026-12-31T12:00:00Z", quote_age_seconds: 0.4,
};
const show = (m: Partial<MarketStatusView>) => { const { container, unmount } = render(<MarketState m={{ ...base, ...m }} />); const text = container.textContent ?? ""; unmount(); return text; };

it("names each of the six states and never shows a time it was not given", () => {
  expect([show({}), show({ state: "closed" }), show({ state: "session_break" }), show({ state: "stream_unsettled" }), show({ state: "stale_quotes" }), show({ state: "unknown" })])
    .toEqual(["MARKET OPEN", "MARKET CLOSED", "SESSION BREAK", "STREAM UNSETTLED", "STALE QUOTES", "MARKET STATUS UNKNOWN"]);
});

it("says why and until when", () => {
  render(<MarketState m={{ ...base, state: "closed", reason: "holiday_closed", holiday: true, published: "closed", reopens_at: "2027-01-03T23:00:00Z", entries_from: "2027-01-04T00:00:00Z" }} />);
  expect(screen.getByText("Holiday: closed by the broker's published hours")).toBeInTheDocument();
  expect(document.querySelectorAll("time")).toHaveLength(2);
  expect(show({ holiday: true })).toContain("Holiday, the market trades");
  expect(show({ published: "early_close", holiday: true })).toContain("closes");
  expect(show({ state: "closed", reason: "holiday_no_quotes", reopens_at: "2027-01-03T23:00:00Z", basis: "expected" })).toContain("expected to open");
});

it("has a sentence in both languages for every reason the server gives", () => {
  const server = readFileSync("../packages/maq-api/src/maq_api/services/market_status.py", "utf8");
  const given = [...server.matchAll(/(?:CLOSED|UNKNOWN|STALE_QUOTES|STREAM_UNSETTLED|SESSION_BREAK), "([a-z_]+)"/g), ...server.matchAll(/return "([a-z_]+)"/g)].map((m) => m[1]!);
  expect(new Set(given).size).toBeGreaterThan(14);
  for (const reason of given) { expect(MARKET_REASON[reason], reason).toBeDefined(); expect(SQ[MARKET_REASON[reason]!], reason).toBeDefined(); }
});
