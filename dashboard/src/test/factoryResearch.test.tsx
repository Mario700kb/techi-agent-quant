// Strategy Factory research dashboard (v03.4): real-shaped data only; three separate statuses;
// the rejected v0.3.1 is never shown eligible; nothing is ranked unless it passes every gate.
import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ResearchOverview } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";
import marketResearch from "./fixtures/marketResearch.json";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const V031 = "8a083990295cad3528e71744ec15e4048df11207fba9a9fc8a30be1ad964236a";
const gateRow = (scenario: string, slippage: number, net: number, p95: number, dd: number) => ({
  scenario, slippage, verdict: "FAIL",
  gates: { G1_expectancy: false, G2_benchmark: false, G3_drawdown: false, G4_dsr: false, G5_trades: true },
  values: { expectancy: -1.509, net, benchmark_p95: p95, max_drawdown: dd, trades: 1308, dsr_recorded: 0.000523, dsr_corrected: 1.9e-7 },
});
const RESEARCH: ResearchOverview = {
  versions: [{
    version_id: V031, strategy_id: "SF-XAU-M5-MOM-001", version: "0.3.1", status: "RESEARCH", source: "bundled",
    readiness: { label: "BACKTEST READY", by_server: { "ICMarketsSC-Demo": true, "MetaQuotes-Demo": false } },
    outcome: { label: "FAIL", trial_row: 25 },
    eligibility: { eligible: false, label: "NOT ELIGIBLE", reason: "backtest FAIL (trial row 25): rejected for promotion" },
  }],
  backtests: [{
    row: 25, version_id: V031, strategy_id: "SF-XAU-M5-MOM-001", version: "0.3.1", verdict: "FAIL", created_at: "2026-11-24T17:40:41Z",
    server: "ICMarketsSC-Demo", trial_sha256: "9f8a960f".padEnd(64, "0"), runs: 15, gate_runs: 6, dsr_basis: "per-run N as recorded 1..15 (E-1)",
    corrected_dsr_n: 15, corrected_dsr_max: 3.3073709e-5, corrected_verdict: "FAIL",
    gate_matrix: [gateRow("profile_base", 0.1, -1973.25, 941.83, 0.2304), gateRow("profile_base", 0.3, -3057.01, -725.29, 0.3063),
      gateRow("profile_stress", 0.1, -2123.25, 836, 0.2378), gateRow("profile_stress", 0.3, -3183, -603.22, 0.3189),
      gateRow("flat_0.25", 0.1, -2210.94, 700.03, 0.241), gateRow("flat_0.25", 0.3, -3233.07, -840.37, 0.3233)],
    series: [], split: { bars: 205523, is_end: 123313, oos_end: 184970 },
  }],
  artifacts: [],
  campaigns: [],
  candidates: [],
  activity: [{ at: "2026-11-24T17:40:41Z", what: "backtest FAIL", ref: "trial row 25", hash: "1ac8217ed58afd25" }],
  cost_profiles: [{ row: 22, server: "ICMarketsSC-Demo", account_type: "standard", verdict: "PASS", representativeness: "confirmed",
    profile_sha256: "3bf93714".padEnd(64, "0"), overall: { p50: 0.18, p95: 0.22 }, markup: { spread_adjust: 0.1 }, created_at: "2026-11-24T16:20:00Z" }],
  accounting: [{ program: "SF-XAU-M5-MOM-001", backtest_trials: 1, backtest_runs: 15 }],
  chain: { rows: 23, ok: true, first_bad: null, head: "1ac8217ed58afd25" },
};
const FORBIDDEN = /\b(backtest now|run backtest|buy|sell|order|execute|trade now|go live|paper trade|enable trading|promote)\b/i;

function load(data: ResearchOverview) {
  const profile = { instrument: "XAUUSD", source: "mt5-gateway", unit: "price (ask - bid)", window_start: "2026-11-20T20:59:59Z",
    window_end: "2026-11-23T08:00:00Z", rows_read: 10, repeated_ticks: 0, invalid: 0, samples: 10, days: 1, weekdays: [0],
    representative: false, overall: { n: 10, median: 0.2, p75: 0.2, p95: 0.3, max: 0.4 }, by_hour: {}, days_window: 28 };
  mockApi(scenarios.loaded, { "factory/research": data, "factory/strategies": { versions: [], bundled: [] }, "factory/cost-profile": profile, "factory/cost-profiles": [] });
  renderApp("/factory");
}

describe("Strategy Factory research dashboard", () => {
  it("shows v0.3.1 as BACKTEST READY / FAIL / NOT ELIGIBLE, three separate statuses", async () => {
    load(RESEARCH);
    const card = (await screen.findByText("Strategy status")).closest("section, div") as HTMLElement;
    expect(await screen.findAllByText("BACKTEST READY")).not.toHaveLength(0);
    expect(screen.getAllByText("NOT ELIGIBLE").length).toBeGreaterThan(0);
    expect(screen.getByText("backtest FAIL (trial row 25): rejected for promotion")).toBeInTheDocument();
    expect(within(document.body).queryByText("ELIGIBLE")).toBeNull(); // never a bare "eligible"
    expect(card).toBeTruthy();
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("renders the G1–G5 matrix from the recorded trial with the corrected DSR", async () => {
    load(RESEARCH);
    const matrix = await screen.findByRole("region", { name: "Acceptance matrix" });
    const rows = within(matrix).getAllByRole("row");
    expect(rows).toHaveLength(7); // header + six gate runs
    expect(within(matrix).getByText("profile_base / s=0.10")).toBeInTheDocument();
    expect(within(matrix).getAllByText("PASS")).toHaveLength(6); // only G5, once per gate run
    expect(screen.getByText(/corrected DSR N = 15, max 0\.000033/)).toBeInTheDocument();
  });

  it("ranks nothing when no candidate passes and says so; empty campaign and curve states are honest", async () => {
    load(RESEARCH);
    expect(await screen.findByText("No candidate passes the gates")).toBeInTheDocument();
    expect(screen.getAllByText("No research campaign yet").length).toBeGreaterThan(0);
    expect(screen.getByText("No daily curve recorded for this trial")).toBeInTheDocument();
    expect(screen.getByText("No monthly results recorded")).toBeInTheDocument();
    expect(screen.getByText("0.0000 USD")).toBeInTheDocument(); // no spend recorded, none invented
  });

  it("shows campaign budget and candidates exactly as recorded", async () => {
    load({
      ...RESEARCH,
      campaigns: [{ name: "camp-1", program: "SF-XAU-M5-MOM-001", server: "ICMarketsSC-Demo", created_at: "2026-11-25T08:00:00Z",
        preregistration_sha256: "c".repeat(64), model: "claude-opus-5-5", template_version_id: V031, prior_runs_at_creation: 15, ai_research: "excluded", ai_research_effective: "excluded",
        budget: { calls_used: 1, max_calls: 2, usd_spent: 0.096, max_usd: 2, candidates_accepted: 1, max_candidates: 10, pending_reservations: [], frozen: false },
        candidates: { accepted: 1, refused: 1 }, lifecycle: { evidence_checked: 1, refused: 1 }, snapshot: null, results: null }],
      candidates: [
        { id: 2, campaign_id: 1, status: "refused", strategy_id: null, family: "momentum", hypothesis: "x", evidence_refs: ["ds:a"],
          model: "claude-opus-5-5", spec_sha256: null, problems: ["indicators outside the parity allow-list (D-C1): ['ema21']"], created_at: "2026-11-25T08:01:00Z",
          lifecycle: "refused", version_id: null, evidence: {} },
        { id: 1, campaign_id: 1, status: "accepted", strategy_id: "SF-XAU-M5-MOM-001-C01-01", family: "pullback",
          hypothesis: "Buy dips inside an EMA uptrend.", evidence_refs: ["ds:a"], model: "claude-opus-5-5", spec_sha256: "d".repeat(64), problems: [], created_at: "2026-11-25T08:01:00Z",
          lifecycle: "evidence_checked", version_id: "d".repeat(64), evidence: { indicators: "INHERITED", cost_profile: "INHERITED" } },
      ],
    });
    expect((await screen.findAllByText("camp-1")).length).toBeGreaterThan(0);
    expect(screen.getByRole("meter", { name: "Generation calls" })).toHaveAttribute("aria-valuenow", "0.5");
    expect(screen.getByRole("meter", { name: "AI spend" })).toHaveAttribute("aria-valuenow", "0.048");
    expect(screen.getByText("SF-XAU-M5-MOM-001-C01-01")).toBeInTheDocument();
    expect(screen.getByText(/parity allow-list/)).toBeInTheDocument();
    expect(screen.getByText("0.0960 USD")).toBeInTheDocument();
    expect(screen.getByText("EVIDENCE CHECKED")).toBeInTheDocument();
    expect(screen.getByText("2/2 inherited")).toBeInTheDocument();
  });

  it("shows a recorded campaign result honestly and offers only research controls", async () => {
    const campaign = {
      name: "camp-2", program: "SF-XAU-M5-MOM-001", server: "ICMarketsSC-Demo", created_at: "2026-11-25T08:00:00Z",
      preregistration_sha256: "c".repeat(64), model: "claude-opus-5-5", template_version_id: V031, prior_runs_at_creation: 15, ai_research: "excluded" as const, ai_research_effective: "excluded" as const,
      generator: { calls: [{ reservation: 1, version: "techi-generator/1", structured_output: false },
                           { reservation: 3, version: "techi-generator/2", structured_output: true }],
                   change: { from: ["techi-generator/1"], to: "techi-generator/2", reason: "contract corrected", at: "2026-11-25T08:30:00Z" } },
      budget: { calls_used: 1, max_calls: 2, usd_spent: 0.2, max_usd: 2, candidates_accepted: 2, max_candidates: 10, pending_reservations: [], frozen: true },
      candidates: { accepted: 2, refused: 0 }, lifecycle: { backtested: 2 },
      snapshot: { sha256: "e".repeat(64), taken_at: "2026-11-25T09:00:00Z", engine_commit: "24913a4abcdef", dsr_basis_n: 45,
        historical_trial_count: 15, planned_trial_count: 30, candidates: 2, ranking_criteria: "only passing", dataset_sha256: "1b8f".padEnd(64, "0"),
        cost_profile_sha256: "3bf9".padEnd(64, "0"), broker: { server: "ICMarketsSC-Demo", account_type: "standard" },
        research_sources: { ai_research: "excluded" as const, dataset_statistics: ["ds:a", "ds:b", "ds:c", "ds:d", "ds:e", "ds:f", "ds:g"],
          exploratory_trials: ["tr:25"], ai_research_refs: [], generation_contexts: [{ generation_run: 1, context_sha256: "a".repeat(64), refs: 8 }] } },
      results: { label: "NO QUALIFIED CANDIDATES" as const, dsr_basis_n: 45, snapshot_sha256: "e".repeat(64), bundle_sha256: "f".repeat(64),
        verdicts: { PASS: 0, FAIL: 1, INCONCLUSIVE: 1 }, not_evaluated: 0, recorded_at: "2026-11-25T10:00:00Z", ranking_criteria: "only passing",
        ranking: [], results: [
          { candidate_id: 1, strategy_id: "SF-XAU-M5-MOM-001-C02-01", status: "evaluated", verdict: "FAIL", trial_row: 40 },
          { candidate_id: 2, strategy_id: "SF-XAU-M5-MOM-001-C02-02", status: "evaluated", verdict: "INCONCLUSIVE", trial_row: 41 },
        ] },
    };
    load({ ...RESEARCH, campaigns: [campaign] });
    expect((await screen.findAllByText("NO QUALIFIED CANDIDATES")).length).toBeGreaterThan(0);
    expect(screen.getByText(/DSR basis N = 45 \(15 historical \+ 30 planned\)/)).toBeInTheDocument();
    expect(screen.getByText("SF-XAU-M5-MOM-001-C02-02")).toBeInTheDocument();
    expect(screen.getByText("Benchmark comparison")).toBeInTheDocument();
    expect(screen.getByText("No cost breakdown recorded for this trial")).toBeInTheDocument();
    expect(screen.getByText("PAPER")).toBeInTheDocument(); // the stage legend says PAPER is not available
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    // v03.4.1: the research exclusion is shown, with the sources frozen in the snapshot
    expect(screen.getByText("AI RESEARCH EXCLUDED")).toBeInTheDocument();
    expect(screen.getByText(/Generator: call 1 techi-generator\/1 · call 2 techi-generator\/2 \(structured output\)/)).toBeInTheDocument();
    expect(screen.getByText(/change to techi-generator\/2 recorded: contract corrected/)).toBeInTheDocument();
    expect(screen.getByText(/7 pre-hold-out dataset statistics, trials tr:25, 0 AI references; persisted AI analyses excluded \(pre-registered\)/)).toBeInTheDocument();
  });

  it("shows the recorded in-sample market-research snapshot read-only (v03.4.4)", async () => {
    const item = marketResearch as unknown as NonNullable<ResearchOverview["market_research"]>[number];
    load({ ...RESEARCH, market_research: [item] });
    expect(await screen.findByText("Market research snapshot (in-sample only)")).toBeInTheDocument();
    expect(screen.getByText("sha256 verified")).toBeInTheDocument();
    expect(screen.getByText("IN-SAMPLE ONLY")).toBeInTheDocument();
    expect(screen.getByText(/2024-01-01 23:00 → 2025-09-25 09:40/)).toBeInTheDocument();
    expect(screen.getByText("123,313")).toBeInTheDocument();
    expect(screen.getByText("MODELED")).toBeInTheDocument();
    expect(screen.getByText("Trading sessions (UTC, DST-aware)")).toBeInTheDocument();
    expect(screen.getByText("london new york")).toBeInTheDocument();
    expect(screen.getByText("Cost efficiency (modeled)")).toBeInTheDocument();
    expect(screen.getByText("profile_base / 0.10")).toBeInTheDocument();
    expect(screen.getByText("360m")).toBeInTheDocument();
    expect(screen.getByText(/tl:56 · SF-XAU-M5-MOM-001-C01-09/)).toBeInTheDocument();
    expect(screen.getByText(/withheld on purpose/)).toBeInTheDocument();
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("says when no market-research snapshot is recorded and flags a mismatch", async () => {
    load({ ...RESEARCH, market_research: [] });
    expect(await screen.findByText("No market-research snapshot recorded")).toBeInTheDocument();
  });

  it("flags a snapshot whose identity does not verify", async () => {
    const item = { ...(marketResearch as unknown as NonNullable<ResearchOverview["market_research"]>[number]), verified: false };
    load({ ...RESEARCH, market_research: [item] });
    expect(await screen.findByText("sha256 MISMATCH")).toBeInTheDocument();
  });

  it("names an attested row and a broken row in the audit trail (v03.4.3)", async () => {
    load({ ...RESEARCH, chain: { rows: 49, ok: true, first_bad: null, head: "abc", attested: [56] } });
    expect(await screen.findByText(/chain verified \(49 rows; attested: row 56\)/)).toBeInTheDocument();
  });

  it("shows where the chain fails when it does not verify", async () => {
    load({ ...RESEARCH, chain: { rows: 48, ok: false, first_bad: 56, head: null } });
    expect(await screen.findByText(/chain BROKEN at row 56 \(48 rows\)/)).toBeInTheDocument();
  });

  it("shows the historical trial's costs from its reconstruction artifact, labelled, without inventing curves", async () => {
    const oos = (spread: number) => ({ net_usd: -1973.25, max_dd_pct: 23.04, win_rate_pct: 41.9, profit_factor: 0.88, sharpe_annual: -2.2,
      sortino_annual: -2.7, spread_cost_usd: spread, slippage_cost_usd: 130.8, swap_usd: -3.79, commission_usd: 0, trades: 1308 });
    const artifact = { row: 28, kind: "analysis_reconstruction", version_id: V031, bound_trial_row: 25,
      label: "deterministic reconstruction of the recorded trial", verified_digests: 30, created_at: "2026-11-24T19:45:00Z",
      gate_runs: [{ scenario: "profile_base", slippage: 0.1, in_sample: null, out_of_sample: { "2025-12": -120.5 }, oos_summary: oos(679.14) },
                  { scenario: "profile_base", slippage: 0.3, in_sample: null, out_of_sample: { "2025-12": -180.5 }, oos_summary: oos(681.02) }] };
    load({ ...RESEARCH, artifacts: [artifact] });
    expect(await screen.findByText(/reconstructed analysis, artifact row 28 bound to trial row 25 \(not original trial output\)/)).toBeInTheDocument();
    expect(screen.getByText("679.14")).toBeInTheDocument();
    expect(screen.queryByText("No cost breakdown recorded for this trial")).not.toBeInTheDocument();
    expect(screen.getByText("No daily curve recorded for this trial")).toBeInTheDocument(); // never drawn from monthly totals
  });
});
