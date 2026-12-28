// Strategy Factory SF-1: versions, open decisions and the spread profile (research only).
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FactoryCostProfile, FactoryStrategies, FactoryVersionDetail } from "../api/types";
import { conditionText } from "../lib/conditions";
import { exactPercent } from "../pages/Factory";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const ID = "f0ea1f8ad3f2c166b16c1e0f400337d872ddf51fca2a6500a0df9eb4e1798667";
const FILE = "SF-XAU-M5-MOM-001.v0.1.yaml";
const SUMMARY = {
  version_id: ID, strategy_id: "SF-XAU-M5-MOM-001", version: "0.1", status: "RESEARCH", engine: "agent_quant_mt5",
  instrument: "XAUUSD", timeframe: "M5", type: "momentum_trend_continuation", backtest_ready: false,
  blockers: ["C-01 unresolved: EMA computation", "C-02 unresolved: RSI computation"], open_conventions: 2,
};
const DETAIL: FactoryVersionDetail = {
  ...SUMMARY, registered_at: "2026-11-23T09:00:00Z", registered_by: "op-1", source_file: FILE,
  spec: {
    strategy_id: "SF-XAU-M5-MOM-001", version: "0.1", status: "RESEARCH", engine: "agent_quant_mt5", instrument: "XAUUSD",
    timeframe: "M5", type: "momentum_trend_continuation", description: "Momentum / trend continuation on XAUUSD M5",
    indicators: {}, optimisation: "none", costs: { spread: "required" },
    entries: [
      { side: "buy", all: [{ op: "gt", left: "ema20", right: "ema50" }, { op: "between", left: "rsi14", low: 55, high: 70, bounds: "inclusive" },
        { op: "gt", left: "close", right: "hh10" }, { op: "gt", left: "atr14", right: { factor: 0.8, of: "atr14_avg50" } }] },
      { side: "sell", all: [{ op: "lt", left: "ema20", right: "ema50" }, { op: "between", left: "rsi14", low: 30, high: 45, bounds: "inclusive" }] },
    ],
    exits: { atr: "atr14", stop_loss_atr: 1.5, take_profit_atr: 2, max_bars: 12, trailing: "none" },
    risk: { risk_per_trade: 0.0025, max_positions: 1, max_trades_per_day: 10, max_daily_loss: 0.02, cooldown_bars: 3 },
    execution: { closed_bars_only: true, entry: "next_executable_price", buy: { entry: "ask", exit: "bid" }, sell: { entry: "bid", exit: "ask" }, intrabar_conflict: "sl_first" },
    conventions: [
      { id: "C-01", topic: "EMA computation", question: "How are EMA20 and EMA50 computed?", options: ["Recursive", "MT5 iMA"], proposal: "Recursive, SMA seed", affects: ["indicators.ema20"], status: "unresolved", decision: null },
      { id: "C-02", topic: "RSI computation", question: "Which RSI smoothing?", options: ["Wilder", "Cutler"], proposal: "Wilder", affects: ["indicators.rsi14"], status: "unresolved", decision: null },
    ],
  },
};
const UNREGISTERED: FactoryStrategies = { versions: [], bundled: [{ file: FILE, valid: true, registered: false, ...SUMMARY }] };
const REGISTERED: FactoryStrategies = { versions: [{ ...SUMMARY, registered_at: DETAIL.registered_at, registered_by: "op-1", source_file: FILE }], bundled: [{ file: FILE, valid: true, registered: true, ...SUMMARY }] };
const PROFILE: FactoryCostProfile = {
  instrument: "XAUUSD", source: "mt5-gateway", unit: "price (ask - bid)", window_start: "2026-11-20T20:59:59Z", window_end: "2026-11-23T08:00:00Z",
  rows_read: 5097, repeated_ticks: 4600, invalid: 0, samples: 497, days: 2, weekdays: [0, 4], representative: false,
  overall: { n: 497, median: 0.23, p75: 0.25, p95: 0.4, max: 8.97 },
  by_hour: { "20": { n: 400, median: 0.23, p75: 0.23, p95: 0.23, max: 0.3 }, "23": { n: 97, median: 0.3, p75: 0.5, p95: 1.75, max: 8.97 } },
  days_window: 28,
  server: "MetaQuotes-Demo", server_basis: "active account", provenance: "market_snapshots.broker_server",
  excluded: { unknown_provenance: 0, other_servers: 0 },
};

const FORBIDDEN = /\b(backtest now|run backtest|buy|sell|order|execute|trade now|go live|paper trade|enable trading)\b/i;

describe("Strategy Factory", () => {
  it("registers a bundled version, then shows its rules and open decisions", async () => {
    const data = { "factory/strategies": UNREGISTERED, "factory/versions/:id": DETAIL, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] };
    const { calls } = mockApi(scenarios.loaded, data);
    renderApp("/factory?tab=strategies");
    expect(await screen.findByText("Strategy versions")).toBeInTheDocument();
    expect(await screen.findByText(FILE)).toBeInTheDocument();
    expect(screen.getAllByText("2 open decisions").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: "Register version" }));
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/v1/factory/versions");
    expect(post?.body).toEqual({ file: FILE });  // a bundled file only, never a specification
    expect(await screen.findByText("55 ≤ rsi14 ≤ 70")).toBeInTheDocument();
    expect(screen.getByText("atr14 > 0.8 × atr14_avg50")).toBeInTheDocument();
    expect(screen.getByText("close > hh10")).toBeInTheDocument();
    expect(screen.getByText("stop loss first")).toBeInTheDocument();
    expect(screen.getByText("0.25%")).toBeInTheDocument();  // risk per trade 0.0025 (review 2026-11-23: was "0%")
    expect(screen.getByText("2%")).toBeInTheDocument();  // max daily loss 0.02
    expect(screen.queryByText("0%")).toBeNull();
    expect(screen.getByText("EMA computation")).toBeInTheDocument();
    expect(screen.getAllByText(/\(proposal\)/).length).toBe(2);
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("opens a registered version from the table and marks recorded evidence", async () => {
    const detail = { ...DETAIL, spec: { ...DETAIL.spec, conventions: [{ ...DETAIL.spec.conventions[0]!, status: "resolved" as const, decision: "fixed", requires: ["MT5 comparison"] }] },
      satisfied: { "C-01": { trial: 3, kind: "evidence_indicators", verdict: "PASS", at: "2026-11-23T12:00:00Z" } } };
    mockApi(scenarios.loaded, { "factory/strategies": REGISTERED, "factory/versions/:id": detail, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies");
    await userEvent.click(await screen.findByText("SF-XAU-M5-MOM-001"));
    expect(await screen.findByText(ID)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Register version" })).toBeNull();
    expect(screen.getByText("evidence PASS (trial 3)")).toBeInTheDocument();
  });

  it("shows evidence per broker server and never merges two brokers (IC-2a)", async () => {
    const at = "2026-11-23T12:00:00Z";
    const conventions = [{ ...DETAIL.spec.conventions[0]!, status: "resolved" as const, decision: "fixed", requires: ["MT5 comparison"] }];
    const detail: FactoryVersionDetail = { ...DETAIL, spec: { ...DETAIL.spec, conventions }, satisfied: {}, server: null,
      by_server: {
        "MetaQuotes-Demo": { satisfied: { "C-01": { trial: 1, kind: "evidence_indicators", verdict: "PASS", at } }, open: ["C-16 needs evidence"], timezone: { status: "TIMEZONE_UNVERIFIED" }, backtest_ready: false, evidence_rows: 2 },
        "ICMarketsSC-Demo": { satisfied: { "C-01": { trial: 7, kind: "evidence_indicators", verdict: "PASS", at } }, open: [], timezone: { status: "TIMEZONE_VERIFIED", rule: "gmt2_gmt3_us_dst", trial: 9 }, backtest_ready: false, evidence_rows: 4 },
      } };
    mockApi(scenarios.loaded, { "factory/strategies": REGISTERED, "factory/versions/:id": detail, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies");
    await userEvent.click(await screen.findByText("SF-XAU-M5-MOM-001"));
    expect(await screen.findByText("Evidence per broker server")).toBeInTheDocument();
    expect(screen.getByText("gmt2_gmt3_us_dst")).toBeInTheDocument();
    expect(screen.getByText("evidence PASS (trial 7)")).toBeInTheDocument();  // first server alphabetically
    await userEvent.click(screen.getByRole("button", { name: "MetaQuotes-Demo" }));
    expect(await screen.findByText("evidence PASS (trial 1)")).toBeInTheDocument();
    expect(screen.queryByText("evidence PASS (trial 7)")).toBeNull();
  });

  it("shows the measured spread per hour and says when it is not representative", async () => {
    const { calls } = mockApi(scenarios.loaded, { "factory/strategies": UNREGISTERED, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=market-costs");
    expect(await screen.findByText("Not representative yet")).toBeInTheDocument();
    expect(screen.getByText("23:00")).toBeInTheDocument();
    expect(screen.getAllByText("1.750").length).toBeGreaterThan(0);
    expect(screen.getByText("2 / 5")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save this profile" }));
    expect(calls.find((c) => c.method === "POST" && c.url === "/api/v1/factory/cost-profiles")?.body).toEqual({ instrument: "XAUUSD" });
    await userEvent.selectOptions(screen.getByLabelText("Instrument"), "EURUSD");
    expect(calls.some((c) => c.url === "/api/v1/factory/cost-profile?instrument=EURUSD")).toBe(true);
  });

  it("is reachable from the navigation and speaks Albanian", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data, { "factory/strategies": UNREGISTERED, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies"); // C2: the former Factory tab redirects into Strategy Manager
    expect(await screen.findByText("Versionet e strategjive")).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { name: /Menaxheri i strategjive/ }).length).toBeGreaterThan(0);
    await userEvent.click(screen.getAllByRole("link", { name: "Kërkimi dhe mësimi" })[0]!); // V3.1: the area, then its tab
    await userEvent.click(screen.getAllByRole("link", { name: /Mjetet dhe arkivi/ })[0]!);
    await userEvent.click(await screen.findByRole("link", { name: /Kostot e tregut/ }));
    expect(await screen.findByText("Ende jo përfaqësues")).toBeInTheDocument();
  });
});

describe("Strategy Factory · a decided version", () => {
  it("says it is decided and lists the evidence still needed", async () => {
    const decided = { ...SUMMARY, version: "0.2", open_conventions: 0, evidence_needed: 6 };
    mockApi(scenarios.loaded, { "factory/strategies": { versions: [], bundled: [{ file: "SF-XAU-M5-MOM-001.v0.2.yaml", valid: true, registered: false, ...decided }] }, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies");
    expect(await screen.findByText("decided · 6 evidence item(s) needed")).toBeInTheDocument();
  });
});

describe("Strategy Factory · evidence of two broker servers (IC-2a audit)", () => {
  it("never says 0 evidence items are needed; it counts per server", async () => {
    const decided = { ...SUMMARY, version: "0.2", open_conventions: 0, evidence_needed: null, evidence_needed_by_server: { "MetaQuotes-Demo": 2, "ICMarketsSC-Demo": 3 }, ready_servers: [] };
    const listed: FactoryStrategies = { versions: [{ ...decided, registered_at: DETAIL.registered_at, registered_by: "op-1", source_file: FILE }], bundled: [] };
    mockApi(scenarios.loaded, { "factory/strategies": listed, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies");
    expect(await screen.findByText("decided · evidence needed per server: ICMarketsSC-Demo 3 · MetaQuotes-Demo 2")).toBeInTheDocument();
    expect(screen.queryByText(/0 evidence item/)).toBeNull();
  });

  it("names the server that is ready, and only that one", async () => {
    const ready = { ...SUMMARY, version: "0.2", open_conventions: 0, evidence_needed: null, evidence_needed_by_server: { "MetaQuotes-Demo": 2, "ICMarketsSC-Demo": 0 }, ready_servers: ["ICMarketsSC-Demo"] };
    const listed: FactoryStrategies = { versions: [{ ...ready, registered_at: DETAIL.registered_at, registered_by: "op-1", source_file: FILE }], bundled: [] };
    mockApi(scenarios.loaded, { "factory/strategies": listed, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies");
    expect(await screen.findByText("ready for a backtest on ICMarketsSC-Demo")).toBeInTheDocument();
  });
});

describe("exactPercent", () => {
  it("never rounds a fractional risk to 0 % and keeps whole percents short", () => {
    expect(exactPercent(0.0025)).toBe("0.25%");
    expect(exactPercent(0.001)).toBe("0.1%");
    expect(exactPercent(0.00125)).toBe("0.125%");
    expect(exactPercent(0.0001)).toBe("0.01%");
    expect(exactPercent(0.02)).toBe("2%");
    expect(exactPercent(0.5)).toBe("50%");
    expect(exactPercent(0)).toBe("0%");
    expect(exactPercent(null)).toBe("—");
    expect(exactPercent(0.000012345)).toBe("0.0012%");
  });
});

describe("conditionText", () => {
  it("writes each condition as it reads in the specification", () => {
    expect(conditionText({ op: "lt", left: "close", right: "ll10" })).toBe("close < ll10");
    expect(conditionText({ op: "between", left: "rsi14", low: 30, high: 45, bounds: "exclusive" })).toBe("30 < rsi14 < 45");
    expect(conditionText({ op: "ge", left: "rsi14", right: 50 })).toBe("rsi14 ≥ 50");
  });
});

describe("Strategy Factory · a version in a newer format (rollback compatibility)", () => {
  it("lists it as not readable instead of breaking the page", async () => {
    const unreadable = { ...SUMMARY, version_id: "f".repeat(64), version: "9.9", type: "unreadable", readable: false, backtest_ready: false,
      blockers: ["newer specification format: this build cannot read this version (use a newer build)"], open_conventions: 0, evidence_needed: null };
    const listed: FactoryStrategies = { versions: [{ ...unreadable, registered_at: DETAIL.registered_at, registered_by: "op-1", source_file: "future.yaml" }], bundled: [] };
    mockApi(scenarios.loaded, { "factory/strategies": listed, "factory/cost-profile": PROFILE, "factory/cost-profiles": [] });
    renderApp("/factory?tab=strategies");
    expect(await screen.findByText("newer format: not readable by this build")).toBeInTheDocument();
  });
});
