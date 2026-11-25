// v03.4.7 (SF-MTF): the market-research cards read timeframe-aware keys and say when the bars are DERIVED
// from the M5 export (not broker-verified). Real-shaped data: the recorded M5 fixture, and the same
// fixture relabelled as a derived H1 snapshot.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { MarketResearchSnapshot } from "../api/types";
import { MarketResearch } from "../components/factory/MarketResearch";
import marketResearch from "./fixtures/marketResearch.json";

afterEach(cleanup);

const M5 = marketResearch as unknown as MarketResearchSnapshot;

function derivedH1(): MarketResearchSnapshot {
  const s = JSON.parse(JSON.stringify(M5)) as MarketResearchSnapshot & { source: Record<string, unknown> };
  s.format = "techi-market-research/2";
  s.source.timeframe = "H1";
  s.source.aggregation = { method: "techi-aggregate/1", broker_verified: false, label: "derived_from_m5_not_broker_verified" };
  const sections = s.sections as Record<string, Record<string, unknown>>;
  sections.volatility = { ...sections.volatility, abs_return_autocorrelation: { lag_1_bar: 0.2101, lag_24_bars: 0.1402 },
    autocorrelation_definition: "time-based" };
  const buckets = (sections.sessions ?? {}).by_bucket as Record<string, Record<string, unknown>>;
  for (const v of Object.values(buckets)) {
    v.h1_return_stdev_bps = 28.7;
    delete v.m5_return_stdev_bps;
  }
  return s;
}

describe("Market research on derived timeframes (v03.4.7)", () => {
  it("keeps the M5 snapshot as it was: no derived badge, the M5 keys", () => {
    render(<MarketResearch items={[M5]} />);
    expect(screen.queryByText(/NOT BROKER-VERIFIED/)).toBeNull();
    expect(screen.getByText("M5 σ bps")).toBeInTheDocument();
    // the same text as before the change (lags ordered 1 / 12 / 288)
    expect(screen.getByText(`lag 1: ${(0.2885).toFixed(3)} · lag 12: 0.193 · lag 288: 0.133`)).toBeInTheDocument();
  });

  it("labels a derived snapshot and reads its timeframe's keys", () => {
    render(<MarketResearch items={[derivedH1()]} />);
    const badge = screen.getByText("DERIVED H1 · NOT BROKER-VERIFIED");
    expect(badge).toBeInTheDocument();
    expect(badge.closest("[title]")?.getAttribute("title")).toBe("bars derived from the M5 export by techi-aggregate/1");
    expect(screen.getByText("H1 σ bps")).toBeInTheDocument();
    expect(screen.queryByText("M5 σ bps")).toBeNull();
    expect(screen.getAllByText("28.70").length).toBeGreaterThan(0);
    expect(screen.getByText("lag 1: 0.210 · lag 24: 0.140")).toBeInTheDocument();
    expect(screen.getByText("lags in bars of the snapshot timeframe, time-based")).toBeInTheDocument();
  });
});
