// Strategy Factory research dashboard (v03.4): real-shaped data only; three separate statuses;
// the rejected v0.3.1 is never shown eligible; nothing is ranked unless it passes every gate.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { FactoryVersionDetail, ResearchDailyPoint, ResearchOverview } from "../api/types";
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

/** v03.4.5: the page has seven tabs; ``tab`` opens one by its link (?tab=). */
function mocks(data: ResearchOverview, extra: Record<string, unknown> = {}) {
  const profile = { instrument: "XAUUSD", source: "mt5-gateway", unit: "price (ask - bid)", window_start: "2026-11-20T20:59:59Z",
    window_end: "2026-11-23T08:00:00Z", rows_read: 10, repeated_ticks: 0, invalid: 0, samples: 10, days: 1, weekdays: [0],
    representative: false, overall: { n: 10, median: 0.2, p75: 0.2, p95: 0.3, max: 0.4 }, by_hour: {}, days_window: 28 };
  mockApi(scenarios.loaded, { "factory/research": data, "factory/strategies": { versions: [], bundled: [] }, "factory/cost-profile": profile, "factory/cost-profiles": [], ...extra });
}

/** C2 (OD-45): the former Factory tabs now live in Advanced Tools (Strategies in Strategy Manager); /factory?tab=
 * links redirect there, so the content checks below are unchanged. */
function load(data: ResearchOverview, tab?: string) {
  mocks(data);
  renderApp(tab ? `/factory?tab=${tab}` : "/advanced?tab=factory-overview");
}

const NEW_TAB: Record<string, string> = {
  Overview: "Factory overview", Research: "Market research", Campaigns: "Factory campaigns (history)",
  Backtests: "Factory backtests (history)", "Market Costs": "Market costs", Evidence: "Factory evidence",
};

async function openTab(name: string) {
  if (name === "Strategies") {  // now in Strategy Manager
    await userEvent.click(screen.getAllByRole("link", { name: "Strategies" })[0]!);
    await userEvent.click(await screen.findByRole("link", { name: "Strategy manager" }));
    await userEvent.click(await screen.findByRole("tab", { name: "Versions and registry" }));
  } else {
    if (!screen.queryByRole("tablist", { name: "Advanced Tools sections" })) {
      await userEvent.click(screen.getAllByRole("link", { name: "Research & Learning" })[0]!); // V3.1: the area, then its tab
      await userEvent.click(await screen.findByRole("link", { name: "Tools and archive" }));
      await userEvent.click(await screen.findByRole("link", { name: /^Backtest jobs/ }));
    }
    await userEvent.click(await screen.findByRole("tab", { name: NEW_TAB[name] ?? name }));
  }
  await waitFor(() => expect(screen.queryAllByText(/Loading…/)).toHaveLength(0));
}

/** Every tab, one after the other: no control on any of them may start a backtest, PAPER or an order. */
async function expectOnlyResearchControlsOnEveryTab() {
  for (const tab of screen.getAllByRole("tab").map((t) => t.textContent ?? "").filter((x) => Object.values(NEW_TAB).includes(x))) {
    await openTab(tab);
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    expect(within(document.body).queryByText("ELIGIBLE")).toBeNull(); // never a bare "eligible"
  }
}

describe("Strategy Factory research dashboard", () => {
  it("shows v0.3.1 as BACKTEST READY / FAIL / NOT ELIGIBLE, three separate statuses", async () => {
    load(RESEARCH, "strategies");
    const card = (await screen.findByText("Strategy status")).closest("section, div") as HTMLElement;
    expect(await screen.findAllByText("BACKTEST READY")).not.toHaveLength(0);
    expect(screen.getAllByText("NOT ELIGIBLE").length).toBeGreaterThan(0);
    expect(screen.getByText("backtest FAIL (trial row 25): rejected for promotion")).toBeInTheDocument();
    expect(within(document.body).queryByText("ELIGIBLE")).toBeNull(); // never a bare "eligible"
    expect(card).toBeTruthy();
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    await expectOnlyResearchControlsOnEveryTab();
    expect(within(document.body).queryByText("ELIGIBLE")).toBeNull();
  });

  it("renders the G1–G5 matrix from the recorded trial with the corrected DSR", async () => {
    load(RESEARCH, "backtests");
    const matrix = await screen.findByRole("region", { name: "Acceptance matrix" });
    const rows = within(matrix).getAllByRole("row");
    expect(rows).toHaveLength(7); // header + six gate runs
    expect(within(matrix).getByText("profile_base / s=0.10")).toBeInTheDocument();
    expect(within(matrix).getAllByText("PASS")).toHaveLength(6); // only G5, once per gate run
    expect(screen.getByText(/corrected DSR N = 15, max over all configurations 3\.31e-5/)).toBeInTheDocument(); // F-06
  });

  it("ranks nothing when no candidate passes and says so; empty campaign and curve states are honest", async () => {
    load(RESEARCH);
    expect(await screen.findByText("0.0000 USD")).toBeInTheDocument(); // no spend recorded, none invented
    expect(screen.getAllByText("No research campaign yet").length).toBeGreaterThan(0); // campaign comparison
    await openTab("Campaigns");
    expect(await screen.findByText("No candidate passes the gates")).toBeInTheDocument();
    expect(screen.getAllByText("No research campaign yet").length).toBeGreaterThan(0);
    await openTab("Backtests");
    expect(screen.getByText("No daily curve recorded for this trial")).toBeInTheDocument();
    expect(screen.getByText("No monthly results recorded")).toBeInTheDocument();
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
    expect(screen.getByText("0.0960 USD")).toBeInTheDocument(); // overview total
    await openTab("Campaigns");
    expect((await screen.findAllByText("camp-1")).length).toBeGreaterThan(0);
    expect(screen.getByRole("meter", { name: "Generation calls" })).toHaveAttribute("aria-valuenow", "0.5");
    expect(screen.getByRole("meter", { name: "AI spend" })).toHaveAttribute("aria-valuenow", "0.048");
    expect(screen.getByText("SF-XAU-M5-MOM-001-C01-01")).toBeInTheDocument();
    expect(screen.getByText(/parity allow-list/)).toBeInTheDocument();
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
    expect((await screen.findAllByText("NO QUALIFIED CANDIDATES")).length).toBeGreaterThan(0); // campaign comparison
    expect(screen.getByText("PAPER")).toBeInTheDocument(); // the stage legend says PAPER is not available
    await openTab("Backtests");
    expect(screen.getByText("Benchmark comparison")).toBeInTheDocument();
    expect(screen.getByText("No cost breakdown recorded for this trial")).toBeInTheDocument();
    await openTab("Campaigns");
    expect((await screen.findAllByText("NO QUALIFIED CANDIDATES")).length).toBeGreaterThan(0);
    expect(screen.getByText(/DSR basis N = 45 \(15 historical \+ 30 planned\)/)).toBeInTheDocument();
    expect(screen.getByText("SF-XAU-M5-MOM-001-C02-02")).toBeInTheDocument();
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    // v03.4.1: the research exclusion is shown, with the sources frozen in the snapshot
    expect(screen.getByText("AI RESEARCH EXCLUDED")).toBeInTheDocument();
    expect(screen.getByText(/Generator: call 1 techi-generator\/1 · call 2 techi-generator\/2 \(structured output\)/)).toBeInTheDocument();
    expect(screen.getByText(/change to techi-generator\/2 recorded: contract corrected/)).toBeInTheDocument();
    expect(screen.getByText(/7 pre-hold-out dataset statistics, trials tr:25, 0 AI references; persisted AI analyses excluded \(pre-registered\)/)).toBeInTheDocument();
    await expectOnlyResearchControlsOnEveryTab();
  });

  it("shows the recorded in-sample market-research snapshot read-only (v03.4.4)", async () => {
    const item = marketResearch as unknown as NonNullable<ResearchOverview["market_research"]>[number];
    load({ ...RESEARCH, market_research: [item] }, "research");
    expect(await screen.findByText("Market research snapshot (in-sample only)")).toBeInTheDocument();
    expect(screen.getByText("sha256 verified")).toBeInTheDocument();
    expect(screen.getByText("IN-SAMPLE ONLY")).toBeInTheDocument();
    expect(screen.getByText(/2024-01-01 23:00 → 2025-09-25 09:40/)).toBeInTheDocument();
    expect(screen.getByText("123,313")).toBeInTheDocument();
    expect(screen.getByText("MODELED")).toBeInTheDocument();
    expect(screen.getByText("Trading sessions (UTC, DST-aware)")).toBeInTheDocument();
    expect(screen.getByText("london new york")).toBeInTheDocument();
    expect(screen.getByText("360m")).toBeInTheDocument();
    expect(screen.getByText(/tl:56 · SF-XAU-M5-MOM-001-C01-09/)).toBeInTheDocument();
    expect(screen.getByText(/withheld on purpose/)).toBeInTheDocument();
    expect(screen.queryByText("Cost efficiency (modeled)")).toBeNull(); // shown once, on the Market Costs tab
    for (const button of screen.queryAllByRole("button")) expect(button.textContent ?? "").not.toMatch(FORBIDDEN);
    await openTab("Market Costs");
    expect(screen.getByText("Cost efficiency (modeled)")).toBeInTheDocument();
    expect(screen.getByText("profile_base / 0.10")).toBeInTheDocument();
    expect(screen.getByText("ICMarketsSC-Demo modeled (frozen profile, row 22)")).toBeInTheDocument();
    await openTab("Evidence");
    expect(screen.getByText("VERIFIED")).toBeInTheDocument(); // the snapshot record, re-verified on read
    await expectOnlyResearchControlsOnEveryTab();
  });

  it("says when no market-research snapshot is recorded and flags a mismatch", async () => {
    load({ ...RESEARCH, market_research: [] }, "research");
    expect(await screen.findByText("No market-research snapshot recorded")).toBeInTheDocument();
  });

  it("flags a snapshot whose identity does not verify", async () => {
    const item = { ...(marketResearch as unknown as NonNullable<ResearchOverview["market_research"]>[number]), verified: false };
    load({ ...RESEARCH, market_research: [item] }, "research");
    expect(await screen.findByText("sha256 MISMATCH")).toBeInTheDocument();
    // v03.4.6 review F-01: no figure of an unverified snapshot on the Research tab either
    expect(screen.getByText("The latest market-research snapshot does not verify")).toBeInTheDocument();
    expect(screen.queryByText("Round trip / ATR")).toBeNull();
    await openTab("Evidence");
    expect(screen.getByText("MISMATCH")).toBeInTheDocument();
  });

  it("hides the cost figures of a snapshot that does not verify on the Market Costs tab (v03.4.6)", async () => {
    const good = marketResearch as unknown as NonNullable<ResearchOverview["market_research"]>[number];
    load({ ...RESEARCH, market_research: [good] }, "market-costs");
    expect(await screen.findByText("Cost efficiency (modeled)", { exact: false })).toBeInTheDocument();
    expect(screen.queryByText("The latest market-research snapshot does not verify")).toBeNull();
    cleanup();
    load({ ...RESEARCH, market_research: [{ ...good, verified: false }] }, "market-costs");
    expect(await screen.findByText("The latest market-research snapshot does not verify")).toBeInTheDocument();
    expect(screen.getByText("sha256 MISMATCH")).toBeInTheDocument();
  });

  it("names an attested row and a broken row in the audit trail (v03.4.3)", async () => {
    load({ ...RESEARCH, chain: { rows: 49, ok: true, first_bad: null, head: "abc", attested: [56] } }, "evidence");
    expect(await screen.findByText(/chain verified \(49 rows; attested: row 56\)/)).toBeInTheDocument();
  });

  it("shows where the chain fails when it does not verify", async () => {
    load({ ...RESEARCH, chain: { rows: 48, ok: false, first_bad: 56, head: null } }, "evidence");
    expect(await screen.findByText(/chain BROKEN at row 56 \(48 rows\)/)).toBeInTheDocument();
  });

  it("shows the historical trial's costs from its reconstruction artifact, labelled, without inventing curves", async () => {
    const oos = (spread: number) => ({ net_usd: -1973.25, max_dd_pct: 23.04, win_rate_pct: 41.9, profit_factor: 0.88, sharpe_annual: -2.2,
      sortino_annual: -2.7, spread_cost_usd: spread, slippage_cost_usd: 130.8, swap_usd: -3.79, commission_usd: 0, trades: 1308 });
    const artifact = { row: 28, kind: "analysis_reconstruction", version_id: V031, bound_trial_row: 25,
      label: "deterministic reconstruction of the recorded trial", verified_digests: 30, created_at: "2026-11-24T19:45:00Z",
      gate_runs: [{ scenario: "profile_base", slippage: 0.1, in_sample: null, out_of_sample: { "2025-12": -120.5 }, oos_summary: oos(679.14) },
                  { scenario: "profile_base", slippage: 0.3, in_sample: null, out_of_sample: { "2025-12": -180.5 }, oos_summary: oos(681.02) }] };
    load({ ...RESEARCH, artifacts: [artifact] }, "backtests");
    expect(await screen.findByText(/reconstructed analysis, artifact row 28 bound to trial row 25 \(not original trial output\)/)).toBeInTheDocument();
    expect(screen.getByText("679.14")).toBeInTheDocument();
    expect(screen.queryByText("No cost breakdown recorded for this trial")).not.toBeInTheDocument();
    expect(screen.getByText("No daily curve recorded for this trial")).toBeInTheDocument(); // never drawn from monthly totals
  });
});

// ------------------------------------------------------------------------------- v03.4.5: tabs
function Probe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname + location.search}</output>;
}

/** Like renderApp, plus the router location (to check that the selected tab is in the URL). */
function renderWithLocation(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false, staleTime: Infinity } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}><App /><Probe /></MemoryRouter>
    </QueryClientProvider>,
  );
}
const location = () => screen.getByTestId("location").textContent;
const TAB_NAMES = ["Backtest jobs", "Evidence", "Compare", "Datasets", "Factor discovery", "Cost profiles", "Market costs", "Market research",
  "Experiments and hypotheses", "Factory campaigns (history)", "Factory backtests (history)", "Factory evidence",
  "Factory overview", "Research engine", "Legacy evidence", "Native Windows tests"];
const EMPTY: ResearchOverview = { versions: [], backtests: [], artifacts: [], campaigns: [], candidates: [], activity: [], cost_profiles: [],
  accounting: [], market_research: [], chain: { rows: 0, ok: true, first_bad: null, head: null } };

describe("Advanced Tools tabs (C2; the former Strategy Factory tabs, v03.4.5)", () => {
  it("has accessible tabs, Backtest jobs first, each controlling its own panel", async () => {
    mocks(RESEARCH);
    renderApp("/advanced?tab=jobs");
    const list = await screen.findByRole("tablist", { name: "Advanced Tools sections" });
    const tabs = within(list).getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(TAB_NAMES);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(tabs.filter((t) => t.getAttribute("aria-selected") === "true")).toHaveLength(1);
    expect(tabs.map((t) => t.tabIndex)).toEqual(TAB_NAMES.map((_, i) => (i === 0 ? 0 : -1))); // roving tab stop
    for (const tab of tabs) {
      const panel = document.getElementById(tab.getAttribute("aria-controls")!);
      expect(panel).toHaveAttribute("role", "tabpanel");
      expect(panel).toHaveAttribute("aria-labelledby", tab.id);
    }
    expect(screen.getByRole("tabpanel")).toHaveAttribute("id", tabs[0]!.getAttribute("aria-controls"));
  });

  it("keeps the selected tab in the URL and opens a tab from a link", async () => {
    mocks(RESEARCH);
    renderWithLocation("/factory?tab=evidence"); // the old link redirects to its new home
    expect(await screen.findByRole("tab", { name: "Factory evidence" })).toHaveAttribute("aria-selected", "true");
    expect(location()).toBe("/advanced?tab=factory-evidence");
    expect(await screen.findByText("Analysis artifacts")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Factory backtests (history)" }));
    expect(location()).toBe("/advanced?tab=factory-backtests");
    expect(await screen.findByRole("region", { name: "Acceptance matrix" })).toBeInTheDocument();
    expect(screen.queryByText("Analysis artifacts")).toBeNull(); // only the selected panel is rendered
  });

  it("falls back to the first tab for an unknown tab", async () => {
    mocks(RESEARCH);
    renderApp("/advanced?tab=nonsense");
    expect(await screen.findByRole("tab", { name: "Backtest jobs" })).toHaveAttribute("aria-selected", "true");
  });

  it("moves between tabs with the arrow keys, Home and End (wrapping)", async () => {
    mocks(RESEARCH);
    renderWithLocation("/advanced?tab=jobs");
    const first = await screen.findByRole("tab", { name: "Backtest jobs" });
    first.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Evidence" })).toHaveFocus();
    expect(screen.getByRole("tab", { name: "Evidence" })).toHaveAttribute("aria-selected", "true");
    expect(location()).toBe("/advanced?tab=evidence");
    await userEvent.keyboard("{End}");
    expect(screen.getByRole("tab", { name: "Native Windows tests" })).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Backtest jobs" })).toHaveFocus(); // wraps to the first
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "Native Windows tests" })).toHaveAttribute("aria-selected", "true");
    await userEvent.keyboard("{Home}");
    expect(screen.getByRole("tab", { name: "Backtest jobs" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Backtest jobs" }).tabIndex).toBe(0);
    expect(screen.getByRole("tab", { name: "Native Windows tests" }).tabIndex).toBe(-1);
  });

  it("Overview: totals, chain, accounting, connectivity and the campaign comparison", async () => {
    const campaign = { name: "camp-9", program: "SF-XAU-M5-MOM-001", server: "ICMarketsSC-Demo", created_at: "2026-11-25T08:00:00Z",
      preregistration_sha256: "c".repeat(64), model: "m", template_version_id: V031, prior_runs_at_creation: 15, ai_research: "excluded" as const,
      ai_research_effective: "excluded" as const,
      budget: { calls_used: 2, max_calls: 2, usd_spent: 0.31, max_usd: 2, candidates_accepted: 7, max_candidates: 10, pending_reservations: [], frozen: true },
      candidates: { accepted: 7, refused: 3 }, lifecycle: {}, snapshot: null,
      results: { label: "NO QUALIFIED CANDIDATES" as const, dsr_basis_n: 56, snapshot_sha256: "e".repeat(64), bundle_sha256: "f".repeat(64),
        verdicts: {}, not_evaluated: 0, recorded_at: "2026-11-25T10:00:00Z", ranking_criteria: "x", ranking: [], results: [] } };
    load({ ...RESEARCH, campaigns: [campaign], chain: { rows: 49, ok: true, first_bad: null, head: "abc", attested: [56] } });
    const table = (await screen.findByText("Campaign comparison")).closest("section") as HTMLElement;
    const row = within(table).getByText("camp-9").closest("tr") as HTMLElement;
    expect(within(row).getByText("RESULTS RECORDED")).toBeInTheDocument();
    expect(within(row).getByText("2 / 2")).toBeInTheDocument();
    expect(within(row).getByText("0.3100")).toBeInTheDocument();
    expect(within(row).getByText("7 / 3")).toBeInTheDocument();
    expect(within(row).getByText("NO QUALIFIED CANDIDATES")).toBeInTheDocument();
    expect(within(row).getByText("56")).toBeInTheDocument(); // DSR basis N of the recorded result
    const totals = screen.getByLabelText("Research totals");
    expect(within(totals).getByText("Eligible for promotion").parentElement).toHaveTextContent("Eligible for promotion0none: needs hold-out and forward PAPER");
    expect(within(totals).getByText("Configurations counted (N)").parentElement).toHaveTextContent("15");
    expect(screen.getByText("CHAIN VERIFIED")).toBeInTheDocument();
    expect(screen.getByText("#56")).toBeInTheDocument(); // attested row
    const accounting = screen.getByText("Program accounting").closest("section") as HTMLElement;
    expect(within(accounting).getAllByText("SF-XAU-M5-MOM-001")).toHaveLength(2); // program and (its own) family
    expect(screen.getByText("Research pipeline")).toBeInTheDocument();
    expect(await screen.findByText("MT5 gateway: connected")).toBeInTheDocument();
    expect(screen.getByText("Broker writes LOCKED")).toBeInTheDocument();
    expect(screen.getByText("backtest FAIL")).toBeInTheDocument(); // recent activity
  });

  it("Strategies: a selected version shows its identity, campaign, statuses and rules (?version=)", async () => {
    const generated = "d".repeat(64);
    const research: ResearchOverview = { ...RESEARCH, versions: [
      { ...RESEARCH.versions[0]!, instrument: "XAUUSD", timeframe: "M5", campaign: null },
      { ...RESEARCH.versions[0]!, version_id: generated, strategy_id: "SF-XAU-M5-MOM-001-C01-01", version: "1.0", source: "generated",
        instrument: "XAUUSD", timeframe: "M5", campaign: "camp-1", outcome: { label: "NO BACKTEST", trial_row: null },
        eligibility: { eligible: false, label: "NOT ELIGIBLE", reason: "no backtest recorded" } },
    ] };
    const detail: FactoryVersionDetail = {
      version_id: V031, strategy_id: "SF-XAU-M5-MOM-001", version: "0.3.1", status: "RESEARCH", engine: "agent_quant_mt5", instrument: "XAUUSD",
      timeframe: "M5", type: "momentum", backtest_ready: true, blockers: [], open_conventions: 0, registered_at: "2026-11-23T09:00:00Z",
      registered_by: "op-1", source_file: "SF-XAU-M5-MOM-001.v0.3.1.yaml",
      spec: { strategy_id: "SF-XAU-M5-MOM-001", version: "0.3.1", status: "RESEARCH", engine: "agent_quant_mt5", instrument: "XAUUSD", timeframe: "M5",
        type: "momentum", description: "", indicators: {}, optimisation: "none", costs: {},
        entries: [{ side: "buy", all: [{ op: "gt", left: "ema20", right: "ema50" }] }],
        exits: { atr: "atr14", stop_loss_atr: 1.5, take_profit_atr: 2, max_bars: 12, trailing: "none" },
        risk: { risk_per_trade: 0.0025, max_positions: 1, max_trades_per_day: null, max_daily_loss: null, cooldown_bars: 3 },
        execution: { closed_bars_only: true, entry: "next", buy: { entry: "ask", exit: "bid" }, sell: { entry: "bid", exit: "ask" }, intrabar_conflict: "sl_first" },
        conventions: [] },
    };
    mocks(research, { "factory/versions/:id": detail });
    renderWithLocation("/factory?tab=strategies");
    expect(await screen.findByText("No version selected")).toBeInTheDocument();
    await userEvent.click(await screen.findByText("SF-XAU-M5-MOM-001 v0.3.1"));
    expect(location()).toBe(`/strategies?tab=versions&version=${V031}`); // C2: now in Strategy Manager
    const card = (await screen.findByText("Version detail")).closest("section") as HTMLElement;
    expect(within(card).getByText("none (bundled file)")).toBeInTheDocument();
    expect(within(card).getByText("XAUUSD · M5")).toBeInTheDocument();
    expect(within(card).getByText("FAIL")).toBeInTheDocument();
    expect(within(card).getByText("NOT ELIGIBLE")).toBeInTheDocument();
    expect(within(card).getByText("ICMarketsSC-Demo: ready")).toBeInTheDocument();
    expect(within(card).getByText("MetaQuotes-Demo: not ready")).toBeInTheDocument();
    expect(await screen.findByText("ema20 > ema50")).toBeInTheDocument(); // entry rule from GET /factory/versions/:id
    expect(screen.getByText("1.5 × atr14")).toBeInTheDocument(); // exit rule
    await userEvent.click(within(card).getByRole("button", { name: "Trial row 25" }));
    expect(location()).toMatch(/^\/advanced\?tab=factory-backtests&.*trial=25/); // C2: the trial opens in Advanced Tools
    expect(await screen.findByRole("region", { name: "Acceptance matrix" })).toBeInTheDocument();
    await openTab("Strategies");
    await userEvent.click(await screen.findByText("SF-XAU-M5-MOM-001-C01-01 v1.0"));
    const generatedCard = (await screen.findByText("Version detail")).closest("section") as HTMLElement;
    expect(within(generatedCard).getByText("camp-1")).toBeInTheDocument(); // the source campaign of a generated version
    expect(within(generatedCard).getByText("no backtest recorded")).toBeInTheDocument();
  });

  it("Backtests: the recorded trials, the IS / OOS / hold-out split and honest empty series", async () => {
    load(RESEARCH, "backtests");
    const trials = (await screen.findByText("Recorded backtest trials")).closest("section") as HTMLElement;
    expect(within(trials).getByText("#25")).toBeInTheDocument();
    expect(within(trials).getByText("15 / 6")).toBeInTheDocument(); // configurations / gate runs
    const split = screen.getByText("In-sample / out-of-sample split").closest("section") as HTMLElement;
    expect(within(split).getByText("205,523")).toBeInTheDocument();
    expect(within(split).getByText("123,313")).toBeInTheDocument();
    expect(within(split).getByText("61,657")).toBeInTheDocument(); // 184970 - 123313
    expect(within(split).getByText("20,553")).toBeInTheDocument(); // hold-out, never read
    expect(screen.getByText("No per-configuration series recorded for this trial")).toBeInTheDocument();
  });

  it("Backtests: per-configuration in-sample and out-of-sample sums stay in separate columns", async () => {
    const series = { daily: [["2025-10-01", 10000, 0], ["2025-10-02", 9990, -0.1]] as ResearchDailyPoint[],
      costs: { spread: 1, slippage: 1, swap: 0, commission: 0 } };
    const bt = { ...RESEARCH.backtests[0]!, series: [{ scenario: "profile_base", slippage: 0.1,
      in_sample: { ...series, monthly_net: { "2024-01": 12.5, "2024-02": -2.5 } }, out_of_sample: { ...series, monthly_net: { "2025-10": -40.25 } } }] };
    load({ ...RESEARCH, backtests: [bt] }, "backtests");
    const card = (await screen.findByText("All gate configurations: in-sample vs out-of-sample")).closest("section") as HTMLElement;
    const row = within(card).getByText("profile_base / s=0.10").closest("tr") as HTMLElement;
    expect(within(row).getByText("10.00")).toBeInTheDocument(); // IS: 12.5 - 2.5
    expect(within(row).getByText("-40.25")).toBeInTheDocument(); // OOS
    // v03.4.6 review F-02: the monthly chart marks where the out-of-sample months start
    expect(screen.getByLabelText("in-sample | out-of-sample boundary")).toBeInTheDocument();
  });

  it("Market Costs: the modeled frozen profile and the live observations are labelled apart", async () => {
    load(RESEARCH, "market-costs");
    expect(await screen.findByText("ICMarketsSC-Demo modeled (frozen profile)")).toBeInTheDocument();
    expect(screen.getByText("spread adjust 0.1")).toBeInTheDocument(); // the recorded markup
    expect(await screen.findByText("gateway live observations (now Sim-Demo; quotes are not recorded per server)")).toBeInTheDocument(); // server from /overview, never claimed for every quote
    expect(screen.getByText("Not representative yet")).toBeInTheDocument();
    expect(screen.getByText("No market-research snapshot recorded")).toBeInTheDocument();
  });

  it("Evidence: chain, records and an audit trail that can be filtered", async () => {
    const activity = [
      { at: "2026-11-24T17:40:41Z", what: "backtest FAIL", ref: "trial row 25", hash: "1ac8217ed58afd25" },
      { at: "2026-11-24T16:20:00Z", what: "evidence_spread_profile PASS", ref: "trial row 22", hash: "aa00" },
    ];
    load({ ...RESEARCH, activity }, "evidence");
    expect(await screen.findByText("CHAIN VERIFIED")).toBeInTheDocument();
    expect(screen.getByText("No analysis artifact recorded")).toBeInTheDocument();
    expect(screen.getByText("No snapshot record")).toBeInTheDocument();
    expect(screen.getByText("evidence_spread_profile PASS")).toBeInTheDocument();
    const filter = screen.getByRole("searchbox", { name: "Filter activity" });
    await userEvent.type(filter, "row 25");
    expect(screen.getByText("backtest FAIL")).toBeInTheDocument();
    expect(screen.queryByText("evidence_spread_profile PASS")).toBeNull();
    await userEvent.clear(filter);
    await userEvent.type(filter, "nothing like this");
    expect(screen.getByText("No activity matches the filter")).toBeInTheDocument();
  });

  it("Research: campaign provenance next to the snapshot", async () => {
    load(RESEARCH, "research");
    expect(await screen.findByText("Campaign research provenance")).toBeInTheDocument();
    expect(screen.getByText("No market-research snapshot recorded")).toBeInTheDocument();
  });

  it("shows explicit empty states on every tab when nothing is recorded", async () => {
    load(EMPTY);
    expect(await screen.findByText("0.0000 USD")).toBeInTheDocument();
    expect(screen.getByText("No research campaign yet")).toBeInTheDocument();
    expect(screen.getByText("No activity recorded")).toBeInTheDocument();
    expect(screen.getByText("No backtest recorded yet")).toBeInTheDocument(); // program accounting
    await openTab("Research");
    expect(screen.getByText("No market-research snapshot recorded")).toBeInTheDocument();
    await openTab("Campaigns");
    expect(screen.getByText("No candidate passes the gates")).toBeInTheDocument();
    expect(screen.getByText("No AI candidate yet")).toBeInTheDocument();
    await openTab("Strategies");
    expect(await screen.findByText("No strategy version recorded")).toBeInTheDocument();
    expect(screen.getByText("No version selected")).toBeInTheDocument();
    await openTab("Backtests");
    expect(screen.getAllByText("No backtest recorded yet").length).toBe(2); // trials table and matrix
    expect(screen.getByText("No daily curve recorded for this trial")).toBeInTheDocument();
    await openTab("Market Costs");
    expect(screen.getByText("No broker cost profile recorded")).toBeInTheDocument();
    await openTab("Evidence");
    expect(screen.getByText("No snapshot record")).toBeInTheDocument();
    expect(screen.getByText("No analysis artifact recorded")).toBeInTheDocument();
    expect(screen.getByText("No activity recorded")).toBeInTheDocument();
    await expectOnlyResearchControlsOnEveryTab();
  });
});

describe("dashboard review F-06/F-07 (v03.4.7)", () => {
  it("DSR cells use one format: an exponent below 1e-3, never a rounded 0.000001", async () => {
    const { dsrNum } = await import("../components/factory/Research");
    expect(dsrNum(1.299829e-6)).toBe("1.30e-6");
    expect(dsrNum(8.25e-6)).toBe("8.25e-6");
    expect(dsrNum(5.6e-7)).toBe("5.60e-7");
    expect(dsrNum(0)).toBe("<1e-12");
    expect(dsrNum(0.951234)).toBe("0.951234");
    expect(dsrNum(null)).toBe("—");
  });
});
