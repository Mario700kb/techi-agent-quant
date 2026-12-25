import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ContinuationParents } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";
import { IdeaChecks } from "../components/researchViews";
import { allocationOf, hybridCapacity, resolveGeneration, selectedRoles } from "../pages/ResearchCampaigns";

afterEach(() => vi.unstubAllGlobals());

const ID = "a55f0b794d89a3c915966738207af46d6a4dd2773d1169166367e91fb7ef1aab";
const BUNDLE = "26e13b9e6717376177da29f2ce14bed138a14b81dacdc78d808acedb54d201cd";
const statuses = { engineering: "PASS", financial: "negative", qualification: "not_qualified", eligibility: "native_reference", learning_eligible: true, promotion_eligible: false };
const summary = {
  evidence_id: ID, source: "mt5_native_tester", strategy_version: "5".repeat(64), package_id: "ire7-s01-todate-002", instrument: "XAUUSD",
  timeframe: "M1", window_start: "2026-05-11T00:00:00Z", window_end: "2026-08-01T00:00:00Z", data_authorization: "authorized_dev", trades: 36,
  net: -564.79, engineering_verdict: "PASS", financial_verdict: "negative", eligibility_status: "native_reference", learning_eligible: true,
  promotion_eligible: false, imported_at: "2026-12-01T14:00:00Z",
};
const research = {
  "research/overview": {
    notice: "record only", jobs: { queued: 1, leased: 0, succeeded: 2, failed: 0 },
    evidence: { total: 1, by_source: { mt5_native_tester: 1 }, financial: { negative: 1 }, learning_eligible: 1 }, legacy: 2, packages: 1,
    latest: [{ evidence_id: ID, source: "mt5_native_tester", trades: 36, net: -564.79, statuses, imported_at: "2026-12-01T14:00:00Z" }],
    capabilities: { evidence_store: true, input_store: false, native_allowlist: true, promotion_enabled: false }, reauth_expires_at: null,
  },
  "research/evidence": { notice: "record only", evidence: [summary] },
  [`research/evidence/${ID}`]: {
    ...summary, notice: "record only", format: "techi-research-evidence/1", duplicate_key: "f".repeat(64), nonce: "n".repeat(32),
    job_spec_sha256: null, cost_model_sha256: null, config_sha256: "1".repeat(64),
    engine: { kind: "mt5_strategy_tester", ex5_sha256: "0193e58c".padEnd(64, "0"), terminal_build: 6230, tester_model: "every_tick_real", image: null, engine_sha256: null },
    dataset_sha256: "d".repeat(64), holdout_boundary: "2026-08-10T00:00:00Z",
    metrics: { net: -564.79, profit_factor: 0.47, expectancy: -15.69, win_rate: 0.33, max_drawdown: 615.28 },
    eligibility: { status: "native_reference", reasons: [], limitations: ["native_tester: not equivalent to the Docker engine; a reference run"] },
    files: { "trades.csv": { sha256: "e".repeat(64), bytes: 7888 } },
    raw: { bundle_sha256: BUNDLE, bundle_bytes: 90000, storage_ref: `bundles/26/${BUNDLE}.zip` }, generated_at: "2026-12-01T14:00:00Z", imported_by: "op",
  },
  [`research/evidence/${ID}/equity`]: {
    evidence_id: ID, basis: "cumulative", net: -21.2, max_drawdown: 59.3, metrics_max_drawdown: 615.28,
    points: [{ seq: 1, t: "2026-07-01T10:00:00Z", equity: 38.1, drawdown: 0 }, { seq: 2, t: "2026-07-02T10:00:00Z", equity: -21.2, drawdown: -59.3 }],
  },
  [`research/evidence/${ID}/trades`]: { notice: "record only", evidence_id: ID, columns: [], trades: [{ seq: 1, side: "BUY", entry_time: "2026-07-01T09:00:00Z", exit_time: "2026-07-01T10:00:00Z", volume: "0.10", exit_reason: "TP", net: "38.10" }] },
  "research/legacy": {
    notice: "LEGACY_UNVERIFIED", legacy: [{
      id: "59388508".padEnd(64, "0"), label: "W8-S01-LIVE-PARITY", strategy_id: "TX-XAU-M1-S01-MOM", original_name: "TECHI-S01.zip", classification: "LEGACY_UNVERIFIED",
      learning_eligible: false, promotion_eligible: false, archive_bytes: 1, storage_ref: "legacy/59/x.zip", entries: [], summary: { trades_rows: 36 },
      note: "W8 S01 July 2026", registered_at: "2026-12-01T14:00:00Z",
    }],
  },
  "research/packages": {
    steps: ["AQ builds the package"], reauth_expires_at: null,
    packages: [{ package_id: "ire7-s01-todate-003", revision: 2, package_sha256: "p".repeat(64), ex5_sha256: "0193e58c".padEnd(64, "0"), created_at: "2026-12-01T13:00:00Z",
      registered_at: "2026-12-01T13:00:00Z", spec: { from_date: "2026-05-11", to_date: "2026-07-31" }, files: [], evidence_id: null, state: "awaiting_collection" }],
  },
  "research/jobs": { jobs: [] },
  "research/inputs": { configured: false, strategies: [], datasets: [], cost_models: [] },
};

/** WS-A D-3: a techi-continuation-parents/1 answer: every listed version eligible, "by merit" selects the first. */
function parentsOf(key: string, versions: string[], over: Partial<ContinuationParents> = {}): ContinuationParents {
  return { format: "techi-continuation-parents/1", key, parent_sample: 100, policy: "techi-evolution/2", continuable: true, refusal: null,
    versions: versions.map((v) => ({ version: v, eligible: true, kind: "root", reason: "root version", trades_min: 300, elite: false, pareto_front: false,
      merit_kind: "root", merit_selectable: true })),
    merit: { eligible: true, code: null, would_select: versions[0] ? { version: versions[0], kind: "root", reason: "root version" } : null, reason: "the first round would improve it" },
    ...over };
}

it("shows the research overview with promotion disabled and evidence as a record", async () => {
  mockApi(scenarios.loaded, research);
  renderApp("/advanced?tab=research-overview"); // C2: the research engine overview lives in Advanced Tools
  expect(await screen.findByText("Strategy promotion is disabled in this release")).toBeInTheDocument();
  expect(screen.getByText("Evidence is a record, never a permission")).toBeInTheDocument();
  expect(screen.getByText("Sealed evidence")).toBeInTheDocument();
});

it("keeps engineering, financial, qualification and learning statuses apart, with provenance", async () => {
  mockApi(scenarios.loaded, research);
  renderApp(`/research?tab=evidence&evidence=${ID}`);
  const card = (await screen.findByText("Provenance and integrity")).closest("section")!;
  expect(within(card).getByText(BUNDLE)).toBeInTheDocument();
  expect((await screen.findAllByText("Engineering PASS")).length).toBeGreaterThan(0);
  expect(screen.getAllByText("Net negative").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Not qualified").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Learning-eligible").length).toBeGreaterThan(0);
  expect(screen.getByText("Equity and drawdown")).toBeInTheDocument();
});

it("marks legacy archives LEGACY_UNVERIFIED, apart from sealed evidence", async () => {
  mockApi(scenarios.loaded, research);
  renderApp("/research?tab=legacy");
  expect(await screen.findByText("LEGACY_UNVERIFIED: historical reference only")).toBeInTheDocument();
  expect(await screen.findByText("W8-S01-LIVE-PARITY")).toBeInTheDocument();
  expect(screen.getAllByText("LEGACY_UNVERIFIED").length).toBeGreaterThan(0);
});

it("shows the native Windows workflow and a package awaiting its collection", async () => {
  mockApi(scenarios.loaded, research);
  renderApp("/research?tab=windows");
  expect(await screen.findByText("ire7-s01-todate-003")).toBeInTheDocument();
  expect(screen.getByText("Awaiting collection")).toBeInTheDocument();
  expect(screen.getByText("Native Windows tests are manual")).toBeInTheDocument();
});

const learning = {
  ...research,
  "research/learning": {
    comparison: {
      columns: ["trades", "net"], sources_never_pooled: true, ranking: null, notice: "diagnostics only: never a qualification",
      strategies: [{ strategy_version: "5".repeat(64), by_source: { mt5_native_tester: [{
        evidence_id: ID, data_authorization: "authorized_dev", window: { start: "2026-05-11", end: "2026-08-01" }, trades: 36, net: -564.79,
        expectancy: -15.69, win_rate: 0.33, payoff_ratio: 0.9, profit_factor: 0.47, max_drawdown: 615.28, mean_r: -0.42,
        failure_reasons: ["no_pre_cost_edge", "side_imbalance"], learning_eligible: true }] } }],
    },
    refused: [],
    lessons: [{
      lesson_id: "l".repeat(64), evidence_refs: [ID], strategy_version: "5".repeat(64), source: "mt5_native_tester", profile: "RESEARCH",
      span_class: "C", tier: "X", generator_visible: false, not_generator_visible_because: ["span class C"], reproduction: "not_validated",
      pattern: { kind: "failure", code: "no_pre_cost_edge", description: "negative before costs" }, metrics: { trades: 36 },
      uncertainty: { sample_size: 36, mean: -15.69, standard_error: 4.1, ci95: [-23.7, -7.6], sufficient: true },
      limitations: ["observational"], proposed_hypothesis: { title: "The entry rule has no edge before costs", mechanism: "m",
        prediction: { metric: "summary.gross", direction: "at_most", size: 0 }, falsification: "f" }, validation_requirements: ["V span"],
    }],
    experiments: [{ key: "x-0001", version: 1, versions: 1, created_at: "2026-12-02T16:00:00Z",
      content: { title: "S01 momentum", purpose: "development", profile: "DEPLOYMENT_PARITY", hypotheses: [], trials: [{ evidence_id: ID, kind: "independent_hypothesis" }] } }],
    validations: {},
    trial_accounting: { binding: "N_sel", n_raw: 271, n_sel: 19, format: "techi-trial-accounting/2", superseded: "techi-trial-accounting/1 (OD-17 A)",
      components: { factory_runs: 270, research_trials: 1, technical_reruns_not_counted: 0, holdout_looks: 0 },
      selection: { factory_trials: 18, research_units: 1, holdout_looks: 0, stress_scenarios_not_counted: 0, technical_reruns_not_counted: 0,
        representative: { factory: "base run" }, calendars: { research: "xau-session-17ny/1" }, annualization: "sqrt(252) sessions per year (reporting only)",
        units: [{ kind: "factory_trial", ref: "1", strategy_version: "5".repeat(64), sharpe: -0.0948, representative: "profile_base/slippage 0.0", runs: 15, calendar: "utc-date-marks/1" }] },
      reported: { factory_by_family: { m5: 270 }, research_by_strategy: {}, research_n_eff: { n: 1, mean_correlation: null, n_eff: null, unavailable: "x" } },
      g4_min_dsr: 0.95, limitations: ["hold-out looks are counted"] },
    qualification: { format: "techi-qualification-policy/1", stages: ["research_eligible"], policy: {}, versions: [{
      strategy_version: "5".repeat(64), strategy_id: "SF-XAU-M5-MOM-001", version_label: "0.3", stage: "research_eligible", reached: ["research_eligible"],
      next_blocked_by: "development: no_evidence", lifecycle_state: "qualification_failed", executions: 15, selection_trials: 1,
      qualification: "not financially qualified", exploratory_paper: { eligible: false, label: "exploratory PAPER: not financially qualified; never submits broker orders", needs: "operator approval" },
      g4: { role: "-", dsr: null, threshold: 0.95 }, screens: {}, real_eligible: false }] },
    spans: { format: "techi-span/1", sha256: "s".repeat(64), validation_spans: [], spans: [
      { id: "xauusd-factory-is", span_class: "D", label: "authorized development", start: "2024-01-01T00:00:00+00:00", end: "2025-09-25T09:40:00+00:00", status: "in_use", source: "OD-18" },
      { id: "xauusd-holdout", span_class: "H", label: "protected hold-out", start: "2026-08-10T00:00:00+00:00", end: null, status: "protected", source: "OD-06" }] },
    profiles: { limits: { latch_drawdown_fraction: 0.03 }, notice: "n" },
    agents: { roles: ["strategy_diagnostics", "risk_review"], gates: { released: false, server_ceiling: false, panel_switch: false, max_run_usd: 2, default_run_usd: 0.5 } },
    trial_kinds: ["independent_hypothesis", "variant", "optimization", "correlated", "technical_rerun"],
    hypotheses: [{ key: "h-0001", version: 2, versions: 2, created_at: "2026-12-02T15:00:00Z", created_by: "op", note: null, content: {
      format: "techi-hypothesis/1", title: "Asia breakouts fail", mechanism: "thin liquidity reverses early breakouts",
      prediction: { metric: "sessions.asia.expectancy", direction: "at_most", size: 0 }, falsification: "a positive Asia expectancy",
      applies_to: ["5".repeat(64)], source: "operator", status: "under_test", evidence_refs: [], qualification: "never a qualification" } }],
    taxonomy: { format: "techi-failure-taxonomy/1", thresholds: { too_few_trades: 30 } },
    hypothesis_statuses: ["proposed", "under_test", "supported", "rejected", "retired"],
    hypothesis_edges: { proposed: ["under_test"], under_test: ["supported", "rejected", "retired"], supported: [], rejected: [], retired: [] },
    blocked: { span_classes: "OD-18 open: nothing is generator-visible" },
    notice: "diagnostics only: never a qualification",
  },
};

it("shows the A5 learning view: comparison by source, failure reasons, hypotheses and what is blocked", async () => {
  mockApi(scenarios.loaded, learning);
  renderApp("/research?tab=learning"); // C2: the old link opens the Learning monitor
  expect(await screen.findByText("Strategy comparison")).toBeInTheDocument();
  expect(screen.getByText("no_pre_cost_edge, side_imbalance")).toBeInTheDocument();
  expect(screen.getByText("Lesson registry")).toBeInTheDocument();
  expect(screen.getByText("Selection trials (N_sel, binding)")).toBeInTheDocument();
  expect(screen.getByText("Backtest executions (N_raw)")).toBeInTheDocument();
  expect(screen.getByText("Qualification stage (OD-40)")).toBeInTheDocument();
  expect(screen.getByText("SF-XAU-M5-MOM-001 v0.3")).toBeInTheDocument();
  expect(screen.getByText("Research eligible")).toBeInTheDocument();
  expect(screen.getByText(/never submits broker orders/)).toBeInTheDocument();
  expect(screen.getByText(/validation stays blocked until A6/)).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "Propose hypothesis" })).toBeNull(); // Learning is monitoring only
});

it("C2: hypotheses, experiments and the AI agents are managed in Advanced Tools", async () => {
  mockApi(scenarios.loaded, learning);
  renderApp("/advanced?tab=hypotheses");
  expect(await screen.findByText("Asia breakouts fail")).toBeInTheDocument();
  expect(screen.getByText(/OD-18 open/)).toBeInTheDocument();
  expect(screen.getByRole("form", { name: "Propose hypothesis" })).toBeInTheDocument();
  expect(screen.getByText("paid runs not released")).toBeInTheDocument();
  expect(screen.getByText("S01 momentum")).toBeInTheDocument(); // the experiment history
});

it("shows the A6 data view: acquisition, datasets, cost profiles and the blocked v2 protocol", async () => {
  mockApi(scenarios.loaded, {
    ...research,
    "research/datasets": { datasets: [], years_covered: [], historical_2018_2023: [], validation_spans: [],
      blocked: { historical_data: "no 2018-2023 export is registered: the operator exports XAUUSD history (OD-34)", classification: "x" }, notice: "n" },
    "research/cost-profiles": { profiles: [{ key: "cp-0001", version: 1, content: { name: "IC Raw 2019", account: { server: "ICMarketsSC-Demo", type: "raw" },
      spread_by_session: { london: { value: null, basis: "unavailable" } },
      components: { commission_per_lot_round_turn: { value: 7, unit: "USD", basis: "modeled", assumption: "public price" } }, scenarios: {} } }],
      scenarios: {}, components: [], notice: "n" },
    "research/protocols": { drafts: [], skeleton: {}, skeleton_blockers: ["no validation span is registered"], gates: { G4_dsr: "DSR >= 0.95 at N_raw (binding)" },
      power_floor: 0.8, notice: "n" },
    "research/acquisition": { configured: true, used_bytes: 16265000, notice: "n",
      sources: { dukascopy: { name: "Dukascopy historical datafeed", status: "blocked", evaluated_at: "2026-12-03", coverage: "unverified",
        bid_ask: "b", timestamps: "UTC", price_scale: "p", licence: "l", access: "a", blocked_reason: "paid access route" },
        histdata: { name: "HistData.com free forex data", status: "available", evaluated_at: "2026-12-03", coverage: "c", bid_ask: "b",
          timestamps: "EST", price_scale: "p", licence: "l", access: "a", blocked_reason: null } },
      partitions: [{ source: "histdata", symbol: "XAUUSD", partition: "2018-01", state: "verified", attempts: 1, last_error: null, duplicate_of: null,
        original: { filename: "f.zip", sha256: "efb764aae6f06ddb", bytes: 14315562, fetched_at: "2026-12-03" },
        derived: { filename: "d.csv", sha256: "beef33df", bytes: 1949425, rows: 30468, format: "techi-thirdparty-bars/1" },
        quality: { ticks: 3326569, ticks_in_partition: 3326569, first_utc: null, last_utc: null, exact_duplicates: 0, same_timestamp: 0,
          non_increasing: 0, ask_below_bid: 0, outside_partition: 0, weekday_gaps_over_5min: 18, m1_bars: 30468, ok: true,
          spread: { median: 35, p10: 35, p90: 35, varies: false, meaning: "CONSTANT" } },
        import: { status: "not_registered", dataset: null } }],
      estimate_2018_2023: { months: 72, basis: "measured", basis_kind: "modeled", assumption: "up to 3x density (assumption)",
        originals_gib: { low: 0.96, high: 2.88 }, derived_m1_gib: { low: 0.13, high: 0.14 },
        uncompressed_ticks_gib_never_stored: { low: 10, high: 30.1 }, note: "n" } },
  });
  renderApp("/research?tab=data");
  expect(await screen.findByText("Historical data acquisition")).toBeInTheDocument();
  expect(await screen.findByText("histdata · XAUUSD · 2018-01")).toBeInTheDocument();
  expect(screen.getByText("constant markup")).toBeInTheDocument();
  expect(screen.getByText("0.96-2.88 GiB")).toBeInTheDocument();
  expect(await screen.findByText("Historical datasets")).toBeInTheDocument();
  expect(await screen.findByText(/OD-34/)).toBeInTheDocument();
  expect(screen.getByText("IC Raw 2019")).toBeInTheDocument();
  expect(screen.getByText("no validation span is registered")).toBeInTheDocument();
});

it("queues a backtest by name: the strategy, dataset and cost are selected, the window proposed, the hashes sent", async () => {
  const S = "a".repeat(64), D = "b".repeat(64), C = "c".repeat(64);
  const inputs = {
    configured: true, datasets: [D], cost_models: [C],
    strategies: [{ sha256: S, strategy_id: "SF-XAU-B3-H1-TSM", label: "0.1", version: "0.1", timeframe: "M5", status: "RESEARCH", warmup_bars: 288 }],
    dataset_details: [{ sha256: D, symbol: "XAUUSD", timeframe: "PERIOD_M1", source: "histdata", partition: "2019-03", first_bar: "2019-03-01T00:00:00Z", last_bar: "2019-03-29T20:59:00Z", clock_rule: "techi-histdata-clock/1", span_class: "D" }],
    cost_details: [{ sha256: C, profile: "cp-0002", profile_version: 1, name: "OD-33 C modeled IC Standard", scenario: "base", commission_per_lot_round_turn: 0, commission_status: "provisional", commission_zero_reason: "standard_account_cost_in_spread", format: "techi-research-costs/2" }],
  };
  const { calls } = mockApi(scenarios.loaded, { ...research, "research/inputs": inputs });
  renderApp("/research?tab=jobs");
  const strategy = await screen.findByRole("option", { name: "SF-XAU-B3-H1-TSM · v0.1 · M5" });
  fireEvent.change(strategy.closest("select")!, { target: { value: S } });
  const dataset = screen.getByRole("option", { name: "XAUUSD · M1 · histdata · 2019-03-01 → 2019-03-29 · D" });
  fireEvent.change(dataset.closest("select")!, { target: { value: D } });
  const cost = screen.getByRole("option", { name: "OD-33 C modeled IC Standard · base · 0 USD (cost in spread)" });
  fireEvent.change(cost.closest("select")!, { target: { value: C } });
  expect(screen.getByTestId("window-plan")).toHaveTextContent("at least 288 M5 bars");
  expect(screen.getByDisplayValue("2019-03-04")).toBeInTheDocument(); // 288 x 5 min = 24 h: two 23 h trading days + the first day
  expect(screen.getByDisplayValue("2019-03-29")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Queue job" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/research/jobs")).toBe(true));
  const posted = calls.find((c) => c.method === "POST" && c.url === "/api/v1/research/jobs")!.body as { spec: Record<string, unknown> };
  expect(posted.spec).toMatchObject({ kind: "backtest", strategy_version: S, dataset: D, cost_model: C,
    window: { start: "2019-03-04T00:00:00Z", end: "2019-03-29T00:00:00Z" } });
});

it("operates automated campaigns from the jobs tab: preset, status actions, no-qualified outcome, AI not released", async () => {
  const V = "a".repeat(64);
  const campaign = {
    key: "rc-0001", version: 3, name: "B3 wave 1 (preregistered)", mode: "existing", status: "completed", strategies: [V], roles: {}, generation: null,
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null,
    events: [{ at: "2026-12-05T10:00:00Z", event: "start" }], generated: [], iterations: [], experiment: "x-0002",
    names: { [V]: { strategy_id: "SF-XAU-B3-H5-VEX", version: "0.1" } },
    progress: { planned: 2, by_state: { succeeded: 2 }, problems: [] },
    evaluations: { [V]: { strategy_version: V, stages: { development: { status: "fail", cost_sensitivity: 0.4, reasons: ["base: G1 fail"],
      runs: [{ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 140, net: -50, expectancy_r: -0.05, g2_pass: false, gates: { G1: "fail" } }] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [{ strategy_version: V, reasons: ["base: G1 fail"] }], incomplete: [],
      exploratory_paper: [{ strategy_version: V, eligible: false, label: "exploratory PAPER: not financially qualified; never submits broker orders", auto_enroll: false, reason: "development fail, robustness not run" }] },
  };
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0001", version: 3, name: "B3 wave 1 (preregistered)", mode: "existing", status: "completed", strategies: 1, outcome: "NO_QUALIFIED_CANDIDATE", created_at: "2026-12-05T10:00:00Z" },
        { key: "rc-0002", version: 1, name: "draft one", mode: "existing", status: "draft", strategies: 2, outcome: null, created_at: "2026-12-05T11:00:00Z" }],
      preset: { ...campaign, name: "B3 wave 1 (preregistered)" }, generation: { available: false, reason: "paid AI generation is not released" },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 271, n_sel: 19, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0001": campaign,
  });
  renderApp("/research?view=campaigns");
  expect(await screen.findByRole("heading", { name: "Campaigns", level: 2 })).toBeInTheDocument();
  expect(await screen.findByText("Paid AI generation is disabled")).toBeInTheDocument(); // C2: stated plainly
  expect(screen.getByText(/paid AI generation is not released/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Start" })).toBeInTheDocument(); // the draft can start; the completed one has no action
  fireEvent.click(screen.getByRole("button", { name: "B3 wave 1 (preregistered)" }));
  expect(await screen.findByText("No candidate")).toBeInTheDocument();
  expect(screen.getAllByText(/SF-XAU-B3-H5-VEX v0.1/).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/base: G1 fail/).length).toBeGreaterThan(0);
  expect(screen.getByRole("button", { name: "Use the prepared B3 wave 1 campaign" })).toBeInTheDocument();
});

it("v03.9.3-rc2: an inconclusive campaign shows its technical failures apart and offers a recovery (reauth)", async () => {
  const H5 = "a".repeat(64), H3 = "b".repeat(64);
  const failure = { scenario: "base", code: "timeframe_mismatch", kind: "technical", strategy_version: H5, stage: "development",
    reason: "The dataset timeframe could not be resolved to the strategy timeframe (no supported aggregation was applied).",
    detail: "PERIOD_M5 bars for a M15 strategy" };
  const campaign = {
    key: "rc-0002", version: 3, name: "B3 wave 1 (preregistered)", mode: "existing", status: "completed", strategies: [H5, H3], roles: {}, generation: null,
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], generated: [], iterations: [], experiment: "x-0002",
    names: { [H5]: { strategy_id: "SF-XAU-B3-H5-VEX", version: "0.1" }, [H3]: { strategy_id: "SF-XAU-B3-H3-SPB", version: "0.1" } },
    progress: { planned: 4, by_state: { succeeded: 2, failed: 2 }, problems: [] },
    evaluations: {
      [H5]: { strategy_version: H5, stages: { development: { status: "incomplete", cost_sensitivity: null, reasons: [], technical: [failure],
        runs: [{ role: "gating", scenario: "base", job_state: "failed", error: "timeframe_mismatch: PERIOD_M5 bars for a M15 strategy", evidence: null }] } } },
      [H3]: { strategy_version: H3, stages: { development: { status: "fail", cost_sensitivity: 0.3, reasons: ["base: G1 fail"], technical: [],
        runs: [{ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 832, net: -1651, g2_pass: false }] } } },
    },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [{ strategy_version: H3, reasons: ["base: G1 fail"] }],
      incomplete: [{ strategy_version: H5, status: "incomplete", reasons: ["base: job timeframe_mismatch: timeframe_mismatch: PERIOD_M5 bars for a M15 strategy"] }] },
    outcome_view: { result: "INCONCLUSIVE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "completed_with_technical_errors", derived_at_read: true,
      technical_failures: [failure], runs: 2, runs_with_evidence: 1,
      summary: "Inconclusive: 1 of 2 evaluation runs did not complete for technical reasons; no financial conclusion for 1 strategy version(s). 1 version(s) were fully evaluated and rejected; 1 runs produced evidence." },
    recoverable: 1, recovery: null,
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0002", version: 3, name: "B3 wave 1 (preregistered)", mode: "existing", status: "completed", strategies: 2,
        outcome: "INCONCLUSIVE", evaluation: "completed_with_technical_errors", recovery_of: null, created_at: "2026-12-04T15:43:00Z" }],
      preset: null, generation: { available: false, reason: "paid AI generation is not released" },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 275, n_sel: 21, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0002": campaign,
  });
  renderApp("/research?view=campaigns");
  expect(await screen.findByText("completed with technical errors")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "B3 wave 1 (preregistered)" }));
  expect(await screen.findByText("No financial conclusion")).toBeInTheDocument();
  expect(screen.getByText(/Recorded as NO_QUALIFIED_CANDIDATE/)).toBeInTheDocument();
  expect(screen.getByText(/Technical failures \(no evidence, not a strategy result\)/)).toBeInTheDocument();
  expect(screen.getAllByText(/no supported aggregation was applied/).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/base: G1 fail/).length).toBeGreaterThan(0); // the financial reason stays a financial reason
  fireEvent.click(screen.getByRole("button", { name: "Prepare recovery campaign" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns/rc-0002/recovery")).toBe(true));
  const posted = calls.find((c) => c.url === "/api/v1/research/campaigns/rc-0002/recovery")!.body as Record<string, string>;
  expect(posted).toEqual({ password: "operator-password-1", code: "123456" });
});

it("v03.9.4-rc3: a campaign created after the B3 preset sends only the roles of the selected versions", async () => {
  const H5 = "a".repeat(64), V1 = "b".repeat(64), D = "d".repeat(64), R = "r".repeat(64), C = "c".repeat(64);
  expect(selectedRoles({ strategies: [], roles: { [H5]: { kind: "independent_hypothesis" } } } as never)).toEqual({});
  expect(selectedRoles({ strategies: [V1], roles: { [H5]: { kind: "independent_hypothesis" }, [V1]: { kind: "variant", parent: H5 } } } as never))
    .toEqual({ [V1]: { kind: "variant", parent: H5 } }); // never rewritten: the server refuses a variant without its parent
  const preset = {
    name: "B3 wave 1 (preregistered)", mode: "existing", strategies: [H5, V1],
    roles: { [H5]: { kind: "independent_hypothesis" }, [V1]: { kind: "variant", parent: H5 } }, generation: null,
    development: { dataset: D, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: R },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null,
  };
  const inputs = {
    configured: true, datasets: [D, R], cost_models: [C],
    strategies: [{ sha256: H5, strategy_id: "SF-XAU-B3-H5-VEX", label: "0.1", version: "0.1", timeframe: "M15", category: "hypothesis", failed: false },
      { sha256: V1, strategy_id: "SF-XAU-B3-H5-VEX-V1", label: "0.1", version: "0.1", timeframe: "M15", category: "variant", parent: H5, failed: false }],
    dataset_details: [], cost_details: [{ sha256: C, profile: "cp-0001", name: "IC Raw", scenario: "base" }],
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research, "research/inputs": inputs,
    "research/campaigns": {
      campaigns: [], preset, generation: { available: false, reason: "not released" },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 283, n_sel: 25, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByText("Advanced form")); // P2-02: the complete form (the wizard is /research/new)
  fireEvent.click(await screen.findByRole("button", { name: "Use the prepared B3 wave 1 campaign" }));
  expect(screen.getByText("Research hypotheses (1)")).toBeInTheDocument(); // grouped by recorded organisation
  expect(screen.getByText("Variants (1)")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox", { name: /SF-XAU-B3-H5-VEX-V1 · v0.1/ }));
  fireEvent.click(screen.getByRole("button", { name: "Create campaign" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns")).toBe(true));
  const posted = calls.find((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns")!.body as Record<string, unknown>;
  expect(posted.mode).toBe("existing");
  expect(posted.strategies).toEqual([H5]);
  expect(posted.roles).toEqual({ [H5]: { kind: "independent_hypothesis" } }); // before the fix: the deselected variant's role too (422)
});

it("v03.9.4-rc4: cancelled campaigns are hidden by default and shown on request (nothing is deleted)", async () => {
  const row = (key: string, status: string) => ({ key, version: 2, name: `campaign ${key}`, mode: "generate", status, strategies: 0, outcome: null,
    evaluation: null, recovery_of: null, created_at: "2026-12-04T23:57:00Z" });
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [row("rc-0010", "completed"), row("rc-0009", "cancelled"), row("rc-0008", "cancelled")], preset: null,
      generation: { available: false, reason: "not released" },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 283, n_sel: 25, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
  });
  renderApp("/research?view=campaigns");
  expect(await screen.findByText("campaign rc-0010")).toBeInTheDocument();
  expect(screen.queryByText("campaign rc-0009")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox", { name: "Show cancelled (2)" }));
  expect(screen.getByText("campaign rc-0009")).toBeInTheDocument();
  expect(screen.getByText("campaign rc-0008")).toBeInTheDocument();
});

it("v03.9.6: a finished campaign shows allocation, budget, lineage and stop reason and continues by reauth", async () => {
  const P = "a".repeat(64), C = "c".repeat(64), T = "t".repeat(64);
  const run = (net: number) => ({ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 300, net, g2_pass: false });
  const merit = (stress: number, base: number) => ({ status: "fail", stress_net: stress, base_net: base, random_median_excess: 0.2, max_drawdown: 0.05, trades_min: 300 });
  const campaign = {
    key: "rc-0016", version: 9, name: "Techi-XAU-Research-06", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { model: "claude-opus-5-5", effort: null, templates: [T] },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 8, max_iterations: 2, max_backtests: 32, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 7, max_variants_per_round: 1 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0009",
    generated: [{ version: P, parent: null, hypothesis: null, cost_usd: 1 }, { version: C, parent: P, hypothesis: "h-0002", cost_usd: 1 }], iterations: [],
    names: { [P]: { strategy_id: "SF-XAU-M15-MOM-001-C68-06", version: "1.0" }, [C]: { strategy_id: "SF-XAU-M15-MOM-001-C69-01", version: "1.0" } },
    progress: { planned: 16, by_state: { succeeded: 16 }, problems: [] },
    evaluations: { [P]: { strategy_version: P, stages: { development: { status: "fail", cost_sensitivity: 2, reasons: ["base: G2 fail"], runs: [run(371.85)] } } },
      [C]: { strategy_version: C, stages: { development: { status: "fail", cost_sensitivity: 0.5, reasons: ["base: G2 fail"], runs: [run(573.18)] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 16, runs_with_evidence: 16, summary: "s" },
    recoverable: 0, recovered_by: null, ai: [],
    allocation: { total: 8, initial: 7, reserved_for_improvement: 1, rounds: 2, per_round: 1 },
    budget: { max_ai_usd: 8, spent_usd: 4.2521, remaining_usd: 3.7479, ceiling_usd: 8, next_call: { model: "claude-opus-5-5", effort: "medium", output_tokens: 24000, output_usd: 0.48, last_reserved_usd: 0.82 } },
    lineage: [{ version: P, parent: null, generation: 0, mechanism: "a|two_sided|target", lineage: "new_mechanism", execution: "mql5_verified", parent_merit: null, child_merit: merit(-372.26, 371.85), improved: null },
      { version: C, parent: P, generation: 1, mechanism: "b|long_only|target", lineage: "new_mechanism", execution: "mql5_verified", parent_merit: merit(-372.26, 371.85), child_merit: merit(272.36, 573.18), improved: true }],
    stop: { reason: "version_limit", detail: "8 of 8 strategy versions generated" }, continued_by: null,
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0016", version: 9, name: "Techi-XAU-Research-06", mode: "generate", status: "completed", strategies: 8, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T11:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 4, output_per_mtok: 20, default: true,
        effort_levels: ["low", "medium", "high", "xhigh"], default_effort: "medium", max_output_tokens: 128000, output_tokens_by_effort: { low: 12000, medium: 24000, high: 48000, xhigh: 64000 } }], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 339, n_sel: 53, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0016": campaign,
    "research/campaigns/rc-0016/continuation-parents": parentsOf("rc-0016", [P, C]),
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "Techi-XAU-Research-06" }));
  expect(await screen.findByText(/7 initial · 1 reserved for improvement · 2 improvement rounds · 1 per round/)).toBeInTheDocument();
  expect(screen.getByText(/remaining 3.7479 USD/)).toBeInTheDocument();
  expect(screen.getByText(/24,000 output tokens · output alone 0.48 USD/)).toBeInTheDocument();
  expect(screen.getByText(/8 of 8 strategy versions generated/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Improvement history · 2/));
  expect(screen.getByText("-372.26 → 272.36")).toBeInTheDocument(); // parent versus child under stress
  fireEvent.click(screen.getAllByText("Continue Research")[0]!); // the expandable section's summary
  const form = screen.getByLabelText("Starting parent").closest("div")!; // the continuation form only
  await waitFor(() => expect(within(form).getByLabelText("Starting parent")).toBeEnabled()); // WS-A D-3: the eligible parents are loaded
  fireEvent.change(within(form).getByLabelText("Starting parent"), { target: { value: C } });
  fireEvent.change(within(form).getByLabelText("Effort"), { target: { value: "high" } });
  expect(within(form).getByText(/48,000 tokens \(thinking included\) · output alone 0.96 USD · server ceiling 8.00 USD/)).toBeInTheDocument();
  fireEvent.click(within(form).getByRole("button", { name: "Continue Research" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
  await waitFor(() => expect(calls.some((x) => x.method === "POST" && x.url === "/api/v1/research/campaigns/rc-0016/continuation")).toBe(true));
  const body = calls.find((x) => x.url === "/api/v1/research/campaigns/rc-0016/continuation")!.body as Record<string, unknown>;
  // exactly the fields of the backend's CampaignContinuation model
  expect(Object.keys(body).sort()).toEqual(["code", "effort", "max_ai_usd", "max_generated", "max_iterations", "max_variants_per_round", "model", "parent", "password", "retry_on_truncation"]);
  expect(body).toMatchObject({ parent: C, model: "claude-opus-5-5", effort: "high", max_ai_usd: 8, max_generated: 3, max_iterations: 3, max_variants_per_round: 1 });
});

it("v03.9.7: the campaign shows the elite, parent selection, trade-count evolution, inherited backtests and the non-gating benchmark v2", async () => {
  const E = "a".repeat(64), C1 = "b".repeat(64), C2 = "c".repeat(64), T = "t".repeat(64);
  const v2 = { method: "techi-random-benchmark/2", gating: false as const, eligible_entry_bars: 9000, skipped_trades: 0,
    risk_matched: { median: 80, p95: 410, strategy_above_p95: false }, independent_side_hold: { median: 75, p95: 430, strategy_above_p95: false },
    bracketed: { median: 70, p95: 380, strategy_above_p95: true } };
  const run = (trades: number, net: number) => ({ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades, net,
    g2_pass: false, benchmark_median: 230, benchmark_p95: 694, benchmark_v2: v2 });
  const merit = (stress: number, trades: number) => ({ status: "fail", stress_net: stress, base_net: stress + 200, random_median_excess: 0.5, max_drawdown: 120, trades_min: trades });
  const campaign = {
    key: "rc-0018", version: 4, name: "Continuation of rc-0017", mode: "existing", status: "completed", strategies: [E], roles: {},
    generation: { model: "claude-opus-5-5", effort: null, templates: [T] },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 4, max_iterations: 2, max_backtests: 10, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 0, max_variants_per_round: 2 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0006",
    generated: [{ version: C1, parent: E, hypothesis: "h-0008", cost_usd: 1 }, { version: C2, parent: E, hypothesis: "h-0008", cost_usd: 1 }], iterations: [],
    names: { [E]: { strategy_id: "SF-XAU-M15-MOM-001-C74-01", version: "1.0" }, [C1]: { strategy_id: "SF-XAU-M15-MOM-001-C78-01", version: "1.0" },
      [C2]: { strategy_id: "SF-XAU-M15-MOM-001-C78-02", version: "1.0" } },
    progress: { planned: 6, by_state: { succeeded: 6 }, problems: [] },
    evaluations: { [E]: { strategy_version: E, stages: { development: { status: "fail", cost_sensitivity: 0.3, reasons: [], runs: [run(126, 625.14)] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 6, runs_with_evidence: 6, summary: "s" },
    recoverable: 0, recovered_by: null, ai: [],
    lineage: [{ version: C2, parent: E, generation: 5, mechanism: "breakout_level|target", lineage: "parameter_variant", execution: "research_engine_only",
      parent_merit: merit(401.49, 124), child_merit: merit(341.33, 71), improved: false, variation: "filter_variant" }],
    evolution: { policy: "techi-evolution/1", parent_sample: 100, elite: { version: E, merit: merit(401.49, 124), replaced: [] },
      candidates: [
        { version: E, parent: null, kind: "elite_retry", reason: "the elite again", selectable: true, elite: true, attempts: 1, trades_min: 124, random_median_excess: 0.56, stress_net: 401.49, max_drawdown: 146, rank: 1 },
        { version: C2, parent: E, kind: "ineligible", reason: "71 trades in a development run: below the development stage's G5 sample of 100", selectable: false, elite: false, attempts: 0, trades_min: 71, random_median_excess: 0.6, stress_net: 341.33, max_drawdown: 114, rank: 2 },
      ],
      last_selection: { kind: "elite_retry", version: E, reason: "none of its 2 descendants improved it" },
      trade_series: [{ version: "x", trades_min: 716 }, { version: "y", trades_min: 327 }, { version: E, trades_min: 124 }],
      improvement: { rounds: 2, rounds_without_improvement: 2, stagnation_limit: 2 }, evidence: { inherited: 2, new: 8 } },
    stop: { reason: "stagnation", detail: "no improved child" }, continued_by: null,
  };
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0018", version: 4, name: "Continuation of rc-0017", mode: "existing", status: "completed", strategies: 1, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T20:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 359, n_sel: 63, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0018": campaign,
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "Continuation of rc-0017" }));
  expect(await screen.findByText(/SF-XAU-M15-MOM-001-C74-01 v1.0 · stress net 401.49 · 124 trades/)).toBeInTheDocument();
  expect(screen.getByText(/elite \(bounded retry\) · SF-XAU-M15-MOM-001-C74-01 v1.0/)).toBeInTheDocument();
  expect(screen.getByText("716 → 327 → 124")).toBeInTheDocument();
  expect(screen.getByText(/2 inherited \(reused, never re-run\) · 8 newly executed/)).toBeInTheDocument();
  expect(screen.getByText(/2 without an improved child \(stagnation stop at 2\)/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Parent selection · 1 eligible · parent sample 100 trades/));
  expect(screen.getByText(/below the development stage's G5 sample of 100/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Improvement history · 1/));
  expect(screen.getByText("filter variant")).toBeInTheDocument();
  expect(screen.getByText("124 → 71")).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Advanced · Benchmark v2 diagnostics \(non-gating\)/));
  expect(screen.getByText(/G2 and every qualification decision use benchmark v1/)).toBeInTheDocument();
  expect(screen.getByText("80 / 410")).toBeInTheDocument();
});

it("v03.9.8: a cut-off AI request is shown apart from the backtests, with its bounded compact recovery", async () => {
  const E = "a".repeat(64), T = "t".repeat(64);
  const run = { role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 743, net: 724.93, g2_pass: false };
  const campaign = {
    key: "rc-0019", version: 9, name: "TECHI-XAU-RESEARCH-08", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { model: "claude-fable-5-2", effort: "xhigh", templates: [T] },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 12, max_iterations: 2, max_backtests: 48, max_duration_hours: 72, max_ai_usd: 20, initial_generated: 6, max_variants_per_round: 3 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0010",
    generated: [{ version: E, parent: null, hypothesis: null, cost_usd: 1 }], iterations: [],
    names: { [E]: { strategy_id: "SF-XAU-M15-MOM-001-C85-01", version: "1.0" } },
    progress: { planned: 16, by_state: { succeeded: 16 }, problems: [] },
    evaluations: { [E]: { strategy_version: E, stages: { development: { status: "fail", cost_sensitivity: 1.2, reasons: [], runs: [run] } } } },
    outcome: { result: "INCONCLUSIVE", candidates: [], rejected: [{ strategy_version: E, reasons: ["base: G2 fail"] }], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "INCONCLUSIVE", evaluation: "complete", derived_at_read: true,
      technical_failures: [{ scenario: "", code: "generation_failed", reason: "The paid AI generation call produced no usable proposal", detail: "cut off at 64000 tokens", kind: "technical", stage: "generation" }],
      runs: 16, runs_with_evidence: 16, summary: "No qualified candidate after a complete evaluation (16 runs). AI improvement incomplete: 1 failed AI request(s) (3.1714 USD) produced no version; the backtests are unaffected.",
      backtests: { runs: 16, with_evidence: 16, technical_failures: 0 }, ai_requests: { failed: 1, failed_cost_usd: 3.171432 } },
    generation_summary: { requests: 4, failed: 0, recovered: 1, failed_cost_usd: 3.171432, status: "complete", improvement_rounds: 1, technical_attempts: 0 },
    recoverable: 0, recovered_by: null,
    ai: [{ id: "r1", kind: "improve", template: T, source: E, candidates: 3, status: "failed", cost_usd: 3.171432, error: "the answer was cut off at 64000 tokens (stop_reason: max_tokens)", retry: { queued: true, request: "r2", mode: "compact" } },
      { id: "r2", kind: "improve", template: T, source: E, candidates: 1, status: "done", cost_usd: 1.9, versions: [E], retry_of: "r1", effort: "high",
        recovery: { format: "techi-generation-recovery/1", of: "r1", reason: "cut off", effort: ["xhigh", "high"], candidates: [3, 1], max_output_tokens: 64000 } }],
    stop: { reason: "iteration_limit", detail: "2 of 2" }, continued_by: null,
  };
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0019", version: 9, name: "TECHI-XAU-RESEARCH-08", mode: "generate", status: "completed", strategies: 8, outcome: "INCONCLUSIVE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T22:36:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 375, n_sel: 71, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0019": campaign,
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "TECHI-XAU-RESEARCH-08" }));
  expect(await screen.findByText(/16 of 16 runs with evidence · 0 backtest failures/)).toBeInTheDocument();
  expect(screen.getByText(/4 · 0 failed · 1 recovered · failed calls cost 3.1714 USD · 1 improvement rounds · 0 technical attempts/)).toBeInTheDocument();
  expect(screen.getByText(/compact retry · effort xhigh → high · versions 3 → 1/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Technical failures \(no evidence, not a strategy result\) · 1 AI requests · 0 backtests/));
  expect(screen.getAllByText(/cut off at 64000 tokens/).length).toBeGreaterThan(1); // the request and its failure
});

it("generator 9: ideas stopped before a backtest, warnings and open slots are shown with their reasons", () => {
  render(<IdeaChecks requests={[{ id: "r1", kind: "generate", template: "t", source: null, candidates: 3, status: "done",
    screen: { status: "checked", candidates: [{ candidate: 1, strategy_id: "SF-A", refused: [{ code: "too_few_signals", text: "its entry rule is true on 12 bars" }], warnings: [] },
      { candidate: 2, strategy_id: "SF-B", refused: [], warnings: [{ code: "repeats_signals", text: "95% of its signals are those of abc" }] }] },
    open_slots: { asked: 3, proposed: 2, unexplained: 0, open: [{ mechanism: "gap fade", reason: "not_expressible", detail: "No gap operand." }] } }]} />);
  expect(screen.getByText("stopped before the backtest")).toBeInTheDocument();
  expect(screen.getByText(/true on 12 bars/)).toBeInTheDocument();
  expect(screen.getByText(/95% of its signals/)).toBeInTheDocument();
  expect(screen.getByText(/not expressible with the rules · No gap operand\./)).toBeInTheDocument();
  expect(render(<IdeaChecks requests={[]} />).container).toBeEmptyDOMElement();
});

it("v03.9.9 H2: effective round limits are shown and the continuation refuses rounds beyond the version reserve", async () => {
  const P = "a".repeat(64), C = "c".repeat(64), T = "t".repeat(64);
  const run = (net: number) => ({ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 300, net, g2_pass: false });
  const merit = (stress: number, base: number) => ({ status: "fail", stress_net: stress, base_net: base, random_median_excess: 0.2, max_drawdown: 0.05, trades_min: 300 });
  const campaign = {
    key: "rc-0016", version: 9, name: "Techi-XAU-Research-06", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { model: "claude-opus-5-5", effort: null, templates: [T] },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 8, max_iterations: 2, max_backtests: 32, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 7, max_variants_per_round: 1 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0009",
    generated: [{ version: P, parent: null, hypothesis: null, cost_usd: 1 }, { version: C, parent: P, hypothesis: "h-0002", cost_usd: 1 }], iterations: [],
    names: { [P]: { strategy_id: "SF-XAU-M15-MOM-001-C68-06", version: "1.0" }, [C]: { strategy_id: "SF-XAU-M15-MOM-001-C69-01", version: "1.0" } },
    progress: { planned: 16, by_state: { succeeded: 16 }, problems: [] },
    evaluations: { [P]: { strategy_version: P, stages: { development: { status: "fail", cost_sensitivity: 2, reasons: ["base: G2 fail"], runs: [run(371.85)] } } },
      [C]: { strategy_version: C, stages: { development: { status: "fail", cost_sensitivity: 0.5, reasons: ["base: G2 fail"], runs: [run(573.18)] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 16, runs_with_evidence: 16, summary: "s" },
    recoverable: 0, recovered_by: null, ai: [],
    allocation: { total: 8, initial: 7, reserved_for_improvement: 1, rounds: 2, per_round: 1, rounds_guaranteed: 1, rounds_possible: 1 },
    budget: { max_ai_usd: 8, spent_usd: 4.2521, remaining_usd: 3.7479, ceiling_usd: 8, next_call: { model: "claude-opus-5-5", effort: "medium", output_tokens: 24000, output_usd: 0.48, last_reserved_usd: 0.82 } },
    lineage: [{ version: P, parent: null, generation: 0, mechanism: "a|two_sided|target", lineage: "new_mechanism", execution: "mql5_verified", parent_merit: null, child_merit: merit(-372.26, 371.85), improved: null },
      { version: C, parent: P, generation: 1, mechanism: "b|long_only|target", lineage: "new_mechanism", execution: "mql5_verified", parent_merit: merit(-372.26, 371.85), child_merit: merit(272.36, 573.18), improved: true }],
    stop: { reason: "version_limit", detail: "8 of 8 strategy versions generated" }, continued_by: null,
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0016", version: 9, name: "Techi-XAU-Research-06", mode: "generate", status: "completed", strategies: 8, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T11:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 4, output_per_mtok: 20, default: true,
        effort_levels: ["low", "medium", "high", "xhigh"], default_effort: "medium", max_output_tokens: 128000, output_tokens_by_effort: { low: 12000, medium: 24000, high: 48000, xhigh: 64000 } }], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 339, n_sel: 53, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0016": campaign,
    "research/campaigns/rc-0016/continuation-parents": parentsOf("rc-0016", [P, C]),
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "Techi-XAU-Research-06" }));
  expect(await screen.findByText(/7 initial · 1 reserved for improvement · 2 improvement rounds · 1 per round/)).toBeInTheDocument();
  expect(screen.getByText(/remaining 3.7479 USD/)).toBeInTheDocument();
  expect(screen.getByText(/24,000 output tokens · output alone 0.48 USD/)).toBeInTheDocument();
  expect(screen.getByText(/8 of 8 strategy versions generated/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Improvement history · 2/));
  expect(screen.getByText("-372.26 → 272.36")).toBeInTheDocument(); // parent versus child under stress
  fireEvent.click(screen.getAllByText("Continue Research")[0]!); // the expandable section's summary
  const form = screen.getByLabelText("Starting parent").closest("div")!; // the continuation form only
  await waitFor(() => expect(within(form).getByLabelText("Starting parent")).toBeEnabled()); // WS-A D-3: the eligible parents are loaded
  // SF2.1: reserved capacity, never "guaranteed" execution
  expect(screen.getByText(/1 versions reserved for the configured AI rounds · at most 1 possible \(configured 2\) · the version reserve ends the loop first/)).toBeInTheDocument();
  expect(within(form).getByText(/Effective improvement rounds: 3 guaranteed · at most 3 possible \(configured 3\)/)).toBeInTheDocument();
  fireEvent.change(within(form).getByLabelText("Maximum new versions"), { target: { value: 2 } });
  expect(within(form).getByText("Rounds exceed the version reserve")).toBeInTheDocument();
  expect(within(form).getByRole("button", { name: "Continue Research" })).toBeDisabled();
  fireEvent.change(within(form).getByLabelText("Maximum improvement iterations"), { target: { value: 2 } });
  expect(within(form).queryByText("Rounds exceed the version reserve")).not.toBeInTheDocument();
  expect(within(form).getByText(/Effective improvement rounds: 2 guaranteed · at most 2 possible \(configured 2\)/)).toBeInTheDocument();
  expect(calls.some((x) => x.method === "POST")).toBe(false);
});

it("v03.9.9 H3: a Pareto research candidate and the Pareto front are shown beside the statistical elite", async () => {
  const E = "a".repeat(64), C1 = "b".repeat(64), C2 = "c".repeat(64), T = "t".repeat(64);
  const v2 = { method: "techi-random-benchmark/2", gating: false as const, eligible_entry_bars: 9000, skipped_trades: 0,
    risk_matched: { median: 80, p95: 410, strategy_above_p95: false }, independent_side_hold: { median: 75, p95: 430, strategy_above_p95: false },
    bracketed: { median: 70, p95: 380, strategy_above_p95: true } };
  const run = (trades: number, net: number) => ({ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades, net,
    g2_pass: false, benchmark_median: 230, benchmark_p95: 694, benchmark_v2: v2 });
  const merit = (stress: number, trades: number) => ({ status: "fail", stress_net: stress, base_net: stress + 200, random_median_excess: 0.5, max_drawdown: 120, trades_min: trades });
  const campaign = {
    key: "rc-0018", version: 4, name: "Continuation of rc-0017", mode: "existing", status: "completed", strategies: [E], roles: {},
    generation: { model: "claude-opus-5-5", effort: null, templates: [T] },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 4, max_iterations: 2, max_backtests: 10, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 0, max_variants_per_round: 2 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0006",
    generated: [{ version: C1, parent: E, hypothesis: "h-0008", cost_usd: 1 }, { version: C2, parent: E, hypothesis: "h-0008", cost_usd: 1 }], iterations: [],
    names: { [E]: { strategy_id: "SF-XAU-M15-MOM-001-C74-01", version: "1.0" }, [C1]: { strategy_id: "SF-XAU-M15-MOM-001-C78-01", version: "1.0" },
      [C2]: { strategy_id: "SF-XAU-M15-MOM-001-C78-02", version: "1.0" } },
    progress: { planned: 6, by_state: { succeeded: 6 }, problems: [] },
    evaluations: { [E]: { strategy_version: E, stages: { development: { status: "fail", cost_sensitivity: 0.3, reasons: [], runs: [run(126, 625.14)] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 6, runs_with_evidence: 6, summary: "s" },
    recoverable: 0, recovered_by: null, ai: [],
    lineage: [{ version: C2, parent: E, generation: 5, mechanism: "breakout_level|target", lineage: "parameter_variant", execution: "research_engine_only",
      parent_merit: merit(401.49, 124), child_merit: merit(341.33, 71), improved: false, variation: "filter_variant" }],
    evolution: { policy: "techi-evolution/1", parent_sample: 100, elite: { version: E, merit: merit(401.49, 124), replaced: [] },
      candidates: [
        { version: E, parent: null, kind: "elite_retry", reason: "the elite again", selectable: true, elite: true, attempts: 1, trades_min: 124, random_median_excess: 0.56, stress_net: 401.49, max_drawdown: 146, rank: 1 },
        { version: C1, parent: E, kind: "pareto", reason: "Pareto research candidate (front rank 1): no lineage version is better", selectable: true, elite: false, attempts: 0, trades_min: 377, random_median_excess: 0.79, stress_net: 1100.32, max_drawdown: 428.25, rank: 0, pareto_front: true, pareto_rank: 1 },
        { version: C2, parent: E, kind: "ineligible", reason: "71 trades in a development run: below the development stage's G5 sample of 100", selectable: false, elite: false, attempts: 0, trades_min: 71, random_median_excess: 0.6, stress_net: 341.33, max_drawdown: 114, rank: 2 },
      ],
      pareto: { limit: 3, rounds_used: 0, front: [
        { version: C1, rank: 1, stress_net: 1100.32, random_median_excess: 0.79, stress_expectancy_r: 0.134, max_drawdown: 428.25, trades_min: 377 },
        { version: E, rank: 2, stress_net: -145.02, random_median_excess: 1.008, stress_expectancy_r: -0.004, max_drawdown: 946.33, trades_min: 743 }] },
      last_selection: { kind: "elite_retry", version: E, reason: "none of its 2 descendants improved it" },
      trade_series: [{ version: "x", trades_min: 716 }, { version: "y", trades_min: 327 }, { version: E, trades_min: 124 }],
      improvement: { rounds: 2, rounds_without_improvement: 2, stagnation_limit: 2 }, evidence: { inherited: 2, new: 8 } },
    stop: { reason: "stagnation", detail: "no improved child" }, continued_by: null,
  };
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0018", version: 4, name: "Continuation of rc-0017", mode: "existing", status: "completed", strategies: 1, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T20:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 359, n_sel: 63, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0018": campaign,
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "Continuation of rc-0017" }));
  expect(await screen.findByText(/SF-XAU-M15-MOM-001-C74-01 v1.0 · stress net 401.49 · 124 trades/)).toBeInTheDocument();
  expect(screen.getByText(/elite \(bounded retry\) · SF-XAU-M15-MOM-001-C74-01 v1.0/)).toBeInTheDocument();
  expect(screen.getByText("716 → 327 → 124")).toBeInTheDocument();
  expect(screen.getByText(/2 inherited \(reused, never re-run\) · 8 newly executed/)).toBeInTheDocument();
  expect(screen.getByText(/2 without an improved child \(stagnation stop at 2\)/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Parent selection · 2 eligible · parent sample 100 trades/));
  expect(screen.getByText("Pareto research candidate")).toBeInTheDocument();
  expect(screen.getByText(/Pareto front · 0 of 3 Pareto rounds used · research-parent eligibility only, never a qualification/)).toBeInTheDocument();
  expect(screen.getAllByText("1,100.32").length).toBeGreaterThan(0);
  expect(screen.getByText("0.134")).toBeInTheDocument();
});

it("v03.9.9 H6: a hybrid campaign shows its mode, measured AI usage, Python exploration and parameter changes", async () => {
  const E = "a".repeat(64), T = "t".repeat(64), P1 = "p".repeat(64);
  const run = { role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 743, net: 724.93, g2_pass: false };
  const campaign = {
    key: "rc-0019", version: 9, name: "TECHI-XAU-RESEARCH-08", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { model: "claude-fable-5-2", effort: "xhigh", templates: [T], hybrid: true },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 12, max_iterations: 2, max_backtests: 48, max_duration_hours: 72, max_ai_usd: 20, initial_generated: 6, max_variants_per_round: 3 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0010",
    generated: [{ version: E, parent: null, hypothesis: null, cost_usd: 1 }, { version: P1, parent: E, hypothesis: null, cost_usd: 0, origin: "python_optimizer", optimization: { space_root: E, seed: "s", point: { "exits.stop_loss_atr": 3 }, changes: [{ path: "exits.stop_loss_atr", from: 2.5, to: 3 }] } }], iterations: [],
    names: { [E]: { strategy_id: "SF-XAU-M15-MOM-001-C85-01", version: "1.0" }, [P1]: { strategy_id: "SF-XAU-M15-MOM-001-C85-01-O3FA9C2", version: "1.0" } },
    progress: { planned: 16, by_state: { succeeded: 16 }, problems: [] },
    evaluations: { [E]: { strategy_version: E, stages: { development: { status: "fail", cost_sensitivity: 1.2, reasons: [], runs: [run] } } } },
    outcome: { result: "INCONCLUSIVE", candidates: [], rejected: [{ strategy_version: E, reasons: ["base: G2 fail"] }], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "INCONCLUSIVE", evaluation: "complete", derived_at_read: true,
      technical_failures: [{ scenario: "", code: "generation_failed", reason: "The paid AI generation call produced no usable proposal", detail: "cut off at 64000 tokens", kind: "technical", stage: "generation" }],
      runs: 16, runs_with_evidence: 16, summary: "No qualified candidate after a complete evaluation (16 runs). AI improvement incomplete: 1 failed AI request(s) (3.1714 USD) produced no version; the backtests are unaffected.",
      backtests: { runs: 16, with_evidence: 16, technical_failures: 0 }, ai_requests: { failed: 1, failed_cost_usd: 3.171432 } },
    generation_summary: { requests: 4, failed: 0, recovered: 1, failed_cost_usd: 3.171432, status: "complete", improvement_rounds: 1, technical_attempts: 0,
      cost_usd: 5.07, cached_requests: 1, tokens: { input_tokens: 61350, output_tokens: 6300, thinking_tokens: 4116, cache_creation_input_tokens: 26000, cache_read_input_tokens: 0 } },
    lineage: [{ version: P1, parent: E, generation: 1, mechanism: "breakout_level|target", lineage: "parameter_variant", execution: "research_engine_only",
      parent_merit: null, child_merit: null, improved: null, variation: "parameter_variant" }],
    optimization: { mode: "hybrid", policy: {}, limits: { optimization_variants_per_parent: 4, max_optimization_variants: 16, stagnation_cycles: 2 },
      used: 1, stagnation: 1, versions: { ai: 1, python: 1 }, next: { none: "2 exploration cycles without improvement: structural (AI) improvement" },
      capacity: { versions_left: 9, ai_reserve: 2, backtests_left: 18, optimization_left: 15 },
      cycles: [{ at: "2026-12-07T01:00:00Z", parent: E, space_root: E, seed: "s", requested: 4, points: [{ "exits.stop_loss_atr": 3 }], versions: [P1], skipped: [], improved: false, pareto: [P1], progress: true }],
      escalations: [{ at: "2026-12-07T02:00:00Z", reason: "2 exploration cycles without improvement: structural (AI) improvement", request: "r9", parent: E }] },
    recoverable: 0, recovered_by: null,
    ai: [{ id: "r1", kind: "improve", template: T, source: E, candidates: 3, status: "failed", cost_usd: 3.171432, error: "the answer was cut off at 64000 tokens (stop_reason: max_tokens)", retry: { queued: true, request: "r2", mode: "compact" } },
      { id: "r2", kind: "improve", template: T, source: E, candidates: 1, status: "done", cost_usd: 1.9, versions: [E], retry_of: "r1", effort: "high",
        recovery: { format: "techi-generation-recovery/1", of: "r1", reason: "cut off", effort: ["xhigh", "high"], candidates: [3, 1], max_output_tokens: 64000 } }],
    stop: { reason: "iteration_limit", detail: "2 of 2" }, continued_by: null,
  };
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0019", version: 9, name: "TECHI-XAU-RESEARCH-08", mode: "generate", status: "completed", strategies: 8, outcome: "INCONCLUSIVE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T22:36:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 375, n_sel: 71, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0019": campaign,
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "TECHI-XAU-RESEARCH-08" }));
  expect(await screen.findByText(/16 of 16 runs with evidence · 0 backtest failures/)).toBeInTheDocument();
  expect(screen.getByText(/4 · 0 failed · 1 recovered · failed calls cost 3.1714 USD · 1 improvement rounds · 0 technical attempts/)).toBeInTheDocument();
  expect(screen.getByText(/compact retry · effort xhigh → high · versions 3 → 1/)).toBeInTheDocument();
  expect(screen.getAllByText("Hybrid (AI structure + Python parameter exploration)").length).toBeGreaterThan(0);
  expect(screen.getByText(/61,350 input · 6,300 output · 4,116 thinking · cache 26,000 written \/ 0 read · 5.0700 USD recorded/)).toBeInTheDocument();
  expect(screen.getByText(/1 versions · 0 USD API cost · 1 of 16 optimization variants used/)).toBeInTheDocument();
  expect(screen.getByText(/9 versions · 18 backtests · 2 versions reserved for the configured AI rounds/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Python parameter exploration · 1 cycles · 1 Python \/ 1 AI versions/));
  expect(screen.getByText("Pareto candidate")).toBeInTheDocument();
  expect(screen.getByText(/AI asked: 2 exploration cycles without improvement/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Improvement history · 1/));
  expect(screen.getByText("stop_loss_atr 2.5 → 3")).toBeInTheDocument();
});

it("v03.9.9 H6: the hybrid generation body carries the mode and the server-default exploration limits", () => {
  const defaults = { development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 2 }, problems: [] };
  const templates = [{ template: "t".repeat(64), strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "s".repeat(64) }];
  const models = [{ id: "claude-opus-5-5", display_name: "Opus", input_per_mtok: 4, output_per_mtok: 20, default: true, effort_levels: ["low", "medium", "high", "xhigh"],
    default_effort: "medium", max_output_tokens: 128000 }];
  const limitsMax = { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 };
  const choice = { name: "hybrid pilot", instrument: "XAUUSD", timeframe: "M15", model: "claude-opus-5-5", objective: "", max_generated: 12, max_ai_usd: 10,
    effort: null, max_iterations: 2, max_backtests: null, max_duration_hours: null, evaluation: null, initial_generated: 4, max_variants_per_round: 2, hybrid: true };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const out = resolveGeneration(choice as any, defaults, templates, models as any, limitsMax);
  expect(out.problems).toEqual([]);
  expect(out.body?.generation?.hybrid).toBe(true);
  expect(out.body?.limits).toMatchObject({ optimization_variants_per_parent: 4, max_optimization_variants: 16 });
  expect(hybridCapacity(12, 4, 2, 2, 16)).toBe(4);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const tight = resolveGeneration({ ...choice, max_generated: 8 } as any, defaults, templates, models as any, limitsMax);
  expect(tight.problems.some((x) => x.startsWith("a hybrid campaign needs"))).toBe(true);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const ai = resolveGeneration({ ...choice, hybrid: false } as any, defaults, templates, models as any, limitsMax);
  expect(ai.body?.generation && "hybrid" in ai.body.generation).toBe(false);
  expect(ai.body?.limits && "max_optimization_variants" in ai.body.limits).toBe(false);  // AI-only body unchanged
});

it("SF2.1 (RC-0042): an evolution campaign's finalists get explicit capacity, computed as the server does", () => {
  const defaults = { development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 2 }, problems: [] };
  const templates = [{ template: "t".repeat(64), strategy_id: "SF-XAU-H1-MOM-001", timeframe: "H1", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "s".repeat(64) }];
  const models = [{ id: "claude-opus-5-5", display_name: "Opus", input_per_mtok: 4, output_per_mtok: 20, default: true, effort_levels: ["low", "medium", "high", "xhigh"],
    default_effort: "medium", max_output_tokens: 128000 }];
  const limitsMax = { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 };
  // the recorded RC-0042 configuration: 10 versions, 8 initial, 2 rounds x 1, 5 finalists requested
  const rc0042 = { name: "rc-0042", instrument: "XAUUSD", timeframe: "H1", model: "claude-opus-5-5", objective: "", max_generated: 10, max_ai_usd: 5,
    effort: null, max_iterations: 2, max_backtests: 40, max_duration_hours: 72, evaluation: null, initial_generated: 8, max_variants_per_round: 1,
    research_mode: "hybrid_evolution" as const, evolution: { finalists: 5 } };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  expect(allocationOf(rc0042 as any, 2)).toEqual({ initial: 8, reserved: 2, perRound: 1, finalists: 0, requestedFinalists: 5, limitInitial: 8 });
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const refused = resolveGeneration(rc0042 as any, defaults, templates, models as any, limitsMax);
  expect(refused.body).toBeNull();
  expect(refused.problems.some((x) => x.startsWith("the evolution's 5 finalist(s) do not fit"))).toBe(true);
  // the derived default leaves the finalists and the rounds their capacity: 3 initial + 5 finalists + 2 reserved = 10
  const derived = { ...rc0042, initial_generated: null, max_variants_per_round: null };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  expect(allocationOf(derived as any, 2)).toEqual({ initial: 3, reserved: 2, perRound: 1, finalists: 5, requestedFinalists: 5, limitInitial: 3 });
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const ok = resolveGeneration(derived as any, defaults, templates, models as any, limitsMax);
  expect(ok.problems).toEqual([]);
  expect(ok.body?.limits).toMatchObject({ max_generated: 10, initial_generated: 3, max_variants_per_round: 1, max_iterations: 2 });
  // local research: no initial AI version and no improvement reserve; the body's initial_generated is unchanged
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  expect(allocationOf({ ...rc0042, research_mode: "local", initial_generated: null } as any, 0)).toEqual({ initial: 0, reserved: 0, perRound: 1, finalists: 5, requestedFinalists: 5, limitInitial: 10 });
  // AI research: the earlier allocation, no finalists
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  expect(allocationOf({ ...rc0042, research_mode: "ai" } as any, 2)).toEqual({ initial: 8, reserved: 2, perRound: 1, finalists: 0, requestedFinalists: 0, limitInitial: 8 });
});

it("v03.9.9 H6: a hybrid continuation sends the mode and the exploration limits", async () => {
  const P = "a".repeat(64), C = "c".repeat(64), T = "t".repeat(64);
  const run = (net: number) => ({ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 300, net, g2_pass: false });
  const merit = (stress: number, base: number) => ({ status: "fail", stress_net: stress, base_net: base, random_median_excess: 0.2, max_drawdown: 0.05, trades_min: 300 });
  const campaign = {
    key: "rc-0016", version: 9, name: "Techi-XAU-Research-06", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { model: "claude-opus-5-5", effort: null, templates: [T] },
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 8, max_iterations: 2, max_backtests: 32, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 7, max_variants_per_round: 1 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0009",
    generated: [{ version: P, parent: null, hypothesis: null, cost_usd: 1 }, { version: C, parent: P, hypothesis: "h-0002", cost_usd: 1 }], iterations: [],
    names: { [P]: { strategy_id: "SF-XAU-M15-MOM-001-C68-06", version: "1.0" }, [C]: { strategy_id: "SF-XAU-M15-MOM-001-C69-01", version: "1.0" } },
    progress: { planned: 16, by_state: { succeeded: 16 }, problems: [] },
    evaluations: { [P]: { strategy_version: P, stages: { development: { status: "fail", cost_sensitivity: 2, reasons: ["base: G2 fail"], runs: [run(371.85)] } } },
      [C]: { strategy_version: C, stages: { development: { status: "fail", cost_sensitivity: 0.5, reasons: ["base: G2 fail"], runs: [run(573.18)] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 16, runs_with_evidence: 16, summary: "s" },
    recoverable: 0, recovered_by: null, ai: [],
    allocation: { total: 8, initial: 7, reserved_for_improvement: 1, rounds: 2, per_round: 1 },
    budget: { max_ai_usd: 8, spent_usd: 4.2521, remaining_usd: 3.7479, ceiling_usd: 8, next_call: { model: "claude-opus-5-5", effort: "medium", output_tokens: 24000, output_usd: 0.48, last_reserved_usd: 0.82 } },
    lineage: [{ version: P, parent: null, generation: 0, mechanism: "a|two_sided|target", lineage: "new_mechanism", execution: "mql5_verified", parent_merit: null, child_merit: merit(-372.26, 371.85), improved: null },
      { version: C, parent: P, generation: 1, mechanism: "b|long_only|target", lineage: "new_mechanism", execution: "mql5_verified", parent_merit: merit(-372.26, 371.85), child_merit: merit(272.36, 573.18), improved: true }],
    stop: { reason: "version_limit", detail: "8 of 8 strategy versions generated" }, continued_by: null,
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0016", version: 9, name: "Techi-XAU-Research-06", mode: "generate", status: "completed", strategies: 8, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-05T11:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 4, output_per_mtok: 20, default: true,
        effort_levels: ["low", "medium", "high", "xhigh"], default_effort: "medium", max_output_tokens: 128000, output_tokens_by_effort: { low: 12000, medium: 24000, high: 48000, xhigh: 64000 } }], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 339, n_sel: 53, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0016": campaign,
    "research/campaigns/rc-0016/continuation-parents": parentsOf("rc-0016", [P, C]),
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "Techi-XAU-Research-06" }));
  expect(await screen.findByText(/7 initial · 1 reserved for improvement · 2 improvement rounds · 1 per round/)).toBeInTheDocument();
  expect(screen.getByText(/remaining 3.7479 USD/)).toBeInTheDocument();
  expect(screen.getByText(/24,000 output tokens · output alone 0.48 USD/)).toBeInTheDocument();
  expect(screen.getByText(/8 of 8 strategy versions generated/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Improvement history · 2/));
  expect(screen.getByText("-372.26 → 272.36")).toBeInTheDocument(); // parent versus child under stress
  fireEvent.click(screen.getAllByText("Continue Research")[0]!); // the expandable section's summary
  const form = screen.getByLabelText("Starting parent").closest("div")!; // the continuation form only
  await waitFor(() => expect(within(form).getByLabelText("Starting parent")).toBeEnabled()); // WS-A D-3: the eligible parents are loaded
  fireEvent.change(within(form).getByLabelText("Starting parent"), { target: { value: C } });
  fireEvent.change(within(form).getByLabelText("Effort"), { target: { value: "high" } });
  fireEvent.change(within(form).getByLabelText("Research mode"), { target: { value: "hybrid" } });
  expect(within(form).getByText(/Python exploration: 0 versions at most/)).toBeInTheDocument();  // 3 versions - 3 AI rounds x 1
  expect(within(form).getByRole("button", { name: "Continue Research" })).toBeDisabled();
  fireEvent.change(within(form).getByLabelText("Maximum new versions"), { target: { value: 8 } });
  expect(within(form).getByText(/Python exploration: 5 versions at most/)).toBeInTheDocument();
  fireEvent.click(within(form).getByRole("button", { name: "Continue Research" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
  await waitFor(() => expect(calls.some((x) => x.method === "POST" && x.url === "/api/v1/research/campaigns/rc-0016/continuation")).toBe(true));
  const body = calls.find((x) => x.url === "/api/v1/research/campaigns/rc-0016/continuation")!.body as Record<string, unknown>;
  expect(body).toMatchObject({ parent: C, hybrid: true, max_generated: 8, optimization_variants_per_parent: 4, max_optimization_variants: 16 });
});

it("H9: an unavailable robustness stage names the missing capability and the resumption sends the substitute dataset", async () => {
  const A = "a".repeat(64), B = "b".repeat(64), S = "5".repeat(64);
  const run = { role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 310, net: 1415.32, g2_pass: true };
  const missing = { code: "dataset_incompatible", capability: "broker_bar_spread", source_kind: "third_party", features: ["filters.spread_gate"],
    detail: "the strategy reads the bar spread", stage: "robustness", dataset: "r".repeat(64) };
  const stages = { development: { status: "pass", cost_sensitivity: 0.15, reasons: [], runs: [run] },
    robustness: { status: "unavailable", cost_sensitivity: null, reasons: [], technical: [], runs: [], unavailable: missing } };
  const campaign = {
    key: "rc-0022", version: 5, name: "HYBRID-02", mode: "existing", status: "completed", strategies: [A, B], roles: {},
    generation: null, development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 8, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0007", generated: [], iterations: [],
    names: { [A]: { strategy_id: "SF-XAU-M15-MOM-001-C95-01-O93E4CC", version: "1.0" }, [B]: { strategy_id: "SF-XAU-M15-MOM-001-C95-01-OD80B9D", version: "1.0" } },
    progress: { planned: 4, by_state: { succeeded: 4 }, problems: [], unavailable: 4 },
    evaluations: { [A]: { strategy_version: A, stages }, [B]: { strategy_version: B, stages } },
    outcome: { result: "CANDIDATES", candidates: [{ strategy_version: A, robustness: "unavailable", worst_expectancy_r: 0.2, worst_profit_factor: 1.4, cost_sensitivity: 0.2 }], rejected: [], incomplete: [] },
    outcome_view: { result: "CANDIDATES", recorded_result: "CANDIDATES", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 4, runs_with_evidence: 4,
      summary: "2 candidate(s); evaluation complete. Robustness unavailable for 2 version(s): the dataset lacks broker_bar_spread.",
      backtests: { runs: 4, with_evidence: 4, technical_failures: 0 }, unavailable: [{ ...missing, strategy_version: A }] },
    recoverable: 0, recovered_by: null, ai: [], stop: null, continued_by: null,
    robustness_resumption: { versions: [A, B], missing_capabilities: ["broker_bar_spread"], open: null,
      datasets: [{ key: "ds-5555", sha256: S, source: "ICMarketsSC-Demo MT5 export", source_kind: "mt5_export", timeframe: "PERIOD_M5", server: "ICMarketsSC-Demo",
        first_utc: "2018-01-02T00:00:00+00:00", last_utc: "2021-12-30T00:00:00+00:00" }] },
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0022", version: 5, name: "HYBRID-02", mode: "existing", status: "completed", strategies: 2, outcome: "CANDIDATES", evaluation: "complete", recovery_of: null, created_at: "2026-12-07T00:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 407, n_sel: 87, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0022": campaign,
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "HYBRID-02" }));
  expect(await screen.findByText("Robustness unavailable: missing dataset capability")).toBeInTheDocument();
  expect(screen.getAllByText(/unavailable: needs broker bar spread \(MT5 export\)/).length).toBe(2);
  expect(screen.getByText(/the robustness dataset lacks broker bar spread \(MT5 export\)/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Prepare recovery campaign" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Prepare robustness campaign" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
  await waitFor(() => expect(calls.some((x) => x.method === "POST" && x.url === "/api/v1/research/campaigns/rc-0022/robustness")).toBe(true));
  const body = calls.find((x) => x.url === "/api/v1/research/campaigns/rc-0022/robustness")!.body as Record<string, unknown>;
  expect(body).toEqual({ dataset: S, password: "operator-password-1", code: "123456" });
});

it("shows the campaign phase, cost against budget, the operator-action panel and per-strategy qualification", async () => {
  const A = "a".repeat(64), B = "b".repeat(64);
  const runOf = (job_state: string) => ({ role: "gating", scenario: "base", job_state, error: null, evidence: null, trades: 12, gates: { g2: "fail" } });
  const campaign = {
    key: "rc-0030", version: 1, name: "PHASE-01", mode: "generate", status: "running", strategies: [A, B], roles: {},
    generation: null, development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: [] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 4, max_iterations: 0, max_backtests: 8, max_duration_hours: 72, max_ai_usd: 5 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: null, generated: [], iterations: [],
    names: { [A]: { strategy_id: "S-A", version: "1.0" }, [B]: { strategy_id: "S-B", version: "1.0" } },
    progress: { planned: 6, by_state: { succeeded: 3, leased: 1 }, problems: [] },
    evaluations: {
      [A]: { strategy_version: A, stages: { development: { status: "pass", cost_sensitivity: 0, reasons: [], runs: [{ ...runOf("succeeded"), gates: {} }] }, robustness: { status: "running", cost_sensitivity: null, reasons: [], runs: [runOf("leased")] } } },
      [B]: { strategy_version: B, stages: { development: { status: "fail", cost_sensitivity: 0, reasons: [], runs: [runOf("succeeded")] } } },
    },
    outcome: { result: "CANDIDATES", candidates: [{ strategy_version: A, robustness: null, worst_expectancy_r: 0.1, worst_profit_factor: 1.2, cost_sensitivity: 0 }], rejected: [{ strategy_version: B, reasons: ["G2 failed"] }], incomplete: [] },
    verdicts: { [A]: "development_candidate_robustness_pending" },
    outcome_view: null, recoverable: 2, recovered_by: null, ai: [], stop: null, continued_by: null,
    budget: { max_ai_usd: 5, spent_usd: 1.25, remaining_usd: 3.75, ceiling_usd: 25, next_call: null },
    robustness_resumption: { versions: [A], missing_capabilities: ["broker_bar_spread"], open: null, datasets: [] },
  };
  mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [
        { key: "rc-0030", version: 1, name: "PHASE-01", mode: "generate", status: "running", strategies: 2, outcome: null, evaluation: null, recovery_of: null, created_at: "2026-12-07T00:00:00Z" },
        { key: "rc-0031", version: 1, name: "DRAFT-01", mode: "existing", status: "draft", strategies: 1, outcome: null, evaluation: null, recovery_of: null, created_at: "2026-12-07T00:00:00Z" },
      ],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0030": campaign,
  });
  renderApp("/research?view=campaigns");
  expect(await screen.findByText("DRAFT-01: draft, not started")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "PHASE-01" }));
  const header = await screen.findByTestId("campaign-progress");
  expect(within(header).getByText("1.2500 / 5.00")).toBeInTheDocument();
  expect(within(header).getByText("AI budget left: 3.75")).toBeInTheDocument();
  expect(within(header).getByText("3 / 6")).toBeInTheDocument();
  expect(within(header).getByText("Robustness").className).toMatch(/./); // the robustness job is leased: that phase is current
  expect(screen.getAllByText("Needs your action").length).toBe(2);
  expect(screen.getAllByText(/2 technically failed jobs can be retried/).length).toBeGreaterThan(0);
  expect(screen.getByText(/Dataset capability missing/)).toBeInTheDocument();
  // P0-06: a development candidate whose robustness is not run is never shown as qualified (no green badge)
  expect(screen.queryByText(/^qualified$/i)).not.toBeInTheDocument();
  const pending = screen.getAllByText("Development candidate: robustness not run");
  expect(pending.length).toBeGreaterThan(0);
  expect(pending.every((el) => !/ok|green/.test(el.className))).toBe(true);
  expect(screen.getByText("rejected", { selector: "span" })).toBeInTheDocument();
  expect(screen.getByText("g2")).toBeInTheDocument();
});

it("labels a candidate by the server verdict: qualified only with a formal qualification, never from the candidate list alone", async () => {
  const { qualification, verdictOf } = await import("../pages/ResearchCampaigns");
  const A = "a".repeat(64), B = "b".repeat(64), C = "c".repeat(64);
  const cand = (v: string, robustness: string | null) => ({ strategy_version: v, robustness, worst_expectancy_r: 0.1, worst_profit_factor: 1.2, cost_sensitivity: 0 });
  const c = { outcome: { result: "CANDIDATES", candidates: [cand(A, null), cand(B, "incomplete"), cand(C, "pass")], rejected: [], incomplete: [] },
    verdicts: { [C]: "qualified" } } as never;
  expect(qualification(c, A)).toBe("development_candidate_robustness_pending"); // an older server never yields "qualified"
  expect(qualification(c, B)).toBe("development_candidate_robustness_incomplete");
  expect(qualification(c, C)).toBe("qualified");
  expect(verdictOf({ outcome: { candidates: [cand(A, "pass")], rejected: [], incomplete: [] } } as never, A)).toBe("robust_candidate");
  // a live verdict never contradicts the recorded outcome: a version that is not a recorded candidate has none
  const D = "d".repeat(64);
  expect(verdictOf({ ...(c as object), verdicts: { [C]: "qualified", [D]: "robust_candidate" } } as never, D)).toBeNull();
  expect(qualification({ ...(c as object), verdicts: { [D]: "robust_candidate" } } as never, D)).toBe("pending");
  // an unknown verdict from a newer server gets a neutral tone and its raw text, never undefined
  const { verdictLabel, verdictTone } = await import("../pages/ResearchCampaigns");
  expect(verdictLabel("some_future_verdict")).toBe("some_future_verdict");
  expect(verdictTone("some_future_verdict")).toBe("info");
  expect(verdictTone("qualified")).toBe("ok");
});

it("derives the campaign phase from existing fields only", async () => {
  const { campaignPhase, operatorActions } = await import("../pages/ResearchCampaigns");
  const base = { status: "running", ai: [{ status: "running" }], progress: { by_state: {} }, evaluations: {}, generated: [], recoverable: 0 } as never;
  expect(campaignPhase(base)).toBe("generation");
  expect(campaignPhase({ ...(base as object), ai: [], progress: { by_state: { queued: 2 } } } as never)).toBe("backtesting");
  expect(campaignPhase({ ...(base as object), ai: [] } as never)).toBe("evaluating");
  expect(campaignPhase({ ...(base as object), status: "completed" } as never)).toBe("completed");
  expect(campaignPhase({ ...(base as object), status: "paused" } as never)).toBeNull();
  expect(operatorActions({ ...(base as object), status: "draft", recoverable: 0 } as never, (s) => s).map((a) => a.id)).toEqual(["start"]);
});

const traceDossier = (lifecycle_trace: unknown) => ({
  ...learning,
  [`research/strategies/${"5".repeat(64)}`]: {
    strategy_version: "5".repeat(64), lifecycle_state: "registered", promotion: "disabled", lessons: [], experiments: [], hypotheses: [], validations: {}, dsr: {},
    generator_context: { preview: {}, firewall: {}, sent: false }, comparison: learning["research/learning"].comparison, lifecycle_trace,
  },
});

it("the dossier shows the lifecycle trace: steps, next action, blockers and the native MT5 section without a native claim", async () => {
  const ids = ["campaign", "origin", "development", "combined_stress", "robustness", "learning", "candidate", "qualification", "paper", "demo"];
  const status = (id: string) => (id === "campaign" || id === "origin" || id === "development" ? "done" : id === "robustness" ? "failed" : id === "combined_stress" ? "unavailable" : "pending");
  mockApi(scenarios.loaded, traceDossier({
    format: "techi-lifecycle-trace/1", strategy_version: "5".repeat(64), current_step: "robustness",
    steps: ids.map((id) => ({ id, status: status(id), detail: null })), by_step: {}, lifecycle_state: "registered",
    next_required_action: "register a broker MT5 export", blocked_by: ["robustness: missing broker_bar_spread"],
    native: { format: "techi-native-summary/1", version_id: "5".repeat(64), qualification: "none", native_execution_claimed: false,
      capability: { status: "partial", gaps: [{ element: "filters.spread_gate", code: "no_mql5_equivalent", detail: "bar spread" }], reasons: [], mql5_parity_verified: false, native_package: null } },
    read_only: true, promotes: false,
  }));
  renderApp("/strategies?tab=research");
  const trace = await screen.findByTestId("lifecycle-trace");
  expect(within(trace).getByText("Robustness: failed")).toBeInTheDocument();
  expect(within(trace).getByText("Combined stress: unavailable")).toBeInTheDocument();
  expect(within(trace).getByText(/register a broker MT5 export/)).toBeInTheDocument();
  expect(within(trace).getByText(/Blocked by: robustness: missing broker_bar_spread/)).toBeInTheDocument();
  fireEvent.click(within(trace).getByText(/Native MT5/));
  expect(within(trace).getByText("no native run claimed")).toBeInTheDocument();
  expect(within(trace).getByText(/filters.spread_gate: no_mql5_equivalent/)).toBeInTheDocument();
});

it("the dossier hides the lifecycle trace when the server returns null", async () => {
  mockApi(scenarios.loaded, traceDossier(null));
  renderApp("/strategies?tab=research");
  expect(await screen.findByText("Strategy dossier (OD-19)")).toBeInTheDocument();
  await screen.findByText("Lifecycle state");
  expect(screen.queryByTestId("lifecycle-trace")).toBeNull();
});

const ackView = (extra: Record<string, unknown> = {}) => ({
  campaigns: [{ key: "rc-0050", version: 1, name: "CAP-01", mode: "generate", status: "completed", strategies: 1, outcome: "NONE", evaluation: "complete", recovery_of: null, created_at: "2026-12-07T00:00:00Z" }],
  preset: null, generation: { available: true, reason: "ok", models: [{ id: "m1", display_name: "M1", input_per_mtok: 1, output_per_mtok: 5, default: true, effort_levels: [], default_effort: null, max_output_tokens: 8000 }],
    templates: [{ template: "t".repeat(64), strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "S", snapshot: "s".repeat(64) }] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "f" }, exploratory_label: "x", statuses: [], actions: [],
  styles: { format: "techi-style-availability/1", profiles: [
    { id: "intraday", label: "Intraday", description: "same-day", timeframes: ["M15"], holding: { min_minutes: 60, max_minutes: 480 }, status: "available", reasons: [] },
    { id: "swing", label: "Swing", description: "multi-day", timeframes: ["H4"], holding: { min_minutes: 480, max_minutes: 7200 }, status: "unavailable", reasons: [{ code: "missing_swap_financing", capability: "swap", detail: "no swap model" }] }] },
  ...extra,
});

it("resolveGeneration adds acknowledge_unavailable and the style only when the operator chose them", () => {
  const models = [{ id: "m1", display_name: "M1", input_per_mtok: 1, output_per_mtok: 5, default: true, effort_levels: [], default_effort: null, max_output_tokens: 8000 }];
  const templates = [{ template: "t".repeat(64), strategy_id: "X", timeframe: "M15", instrument: "XAUUSD", server: "S", snapshot: "s" }];
  const defaults = { development: { dataset: "d", cost_profile: "cp", gating_scenario: "base", stress_scenarios: [] }, robustness: { enabled: true, dataset: "r" },
    limits: { max_iterations: 0, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] };
  const limitsMax = { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 };
  const choice = { name: "n", instrument: "XAUUSD", timeframe: "M15", model: "m1", objective: "", max_generated: 4, max_ai_usd: 5, effort: null, max_iterations: 0, max_backtests: null, max_duration_hours: null, evaluation: null };
  const plain = resolveGeneration(choice, defaults, templates, models, limitsMax).body!;
  expect(plain.robustness).toEqual({ enabled: true, dataset: "r" });
  expect(plain.generation).not.toHaveProperty("style");
  const chosen = resolveGeneration({ ...choice, acknowledge_unavailable: true, style: "intraday" }, defaults, templates, models, limitsMax).body!;
  expect(chosen.robustness.acknowledge_unavailable).toBe(true);
  expect(chosen.generation?.style).toBe("intraday");
});

it("the creation forms offer the explicit acknowledgement (unchecked) and the style selector with unavailable profiles disabled and explained", async () => {
  mockApi(scenarios.loaded, { ...research, "research/campaigns": ackView() });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByText("Advanced form")); // P2-02: the complete form (the wizard is /research/new)
  const ack = await screen.findAllByLabelText(/Accept: robustness unavailable for strategies that read the bar spread/);
  expect(ack.length).toBeGreaterThan(0);
  expect(ack[0]).not.toBeChecked();
  const select = screen.getByLabelText("Research style");
  expect(within(select).getByRole("option", { name: "Swing (unavailable)" })).toBeDisabled();
  expect(within(select).getByRole("option", { name: "Intraday" })).not.toBeDisabled();
  expect(screen.getByText(/Swing: unavailable · missing_swap_financing \(no swap model\)/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Evaluate existing strategies/ }));
  expect(screen.getByLabelText(/Accept: robustness unavailable/)).not.toBeChecked();
});

it("the chosen style lists the stated limitation of its cost profile (H7 swap from one current specification)", async () => {
  const view = ackView();
  const profiles = (view.styles as { profiles: Array<Record<string, unknown>> }).profiles;
  profiles[0] = { ...profiles[0], limitations: [{ code: "swap_constant_current_specification", cost_profile: "cp-0002", detail: "constant current-specification assumption" }] };
  mockApi(scenarios.loaded, { ...research, "research/campaigns": view });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByText("Advanced form")); // P2-02: the complete form (the wizard is /research/new)
  expect(screen.queryByText(/Limitation \(cp-0002\)/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Research style"), { target: { value: "intraday" } });
  expect(screen.getByText("Limitation (cp-0002): constant current-specification assumption")).toBeInTheDocument();
});

it("the campaign detail shows datasets & capabilities, the style and the technical badge of an optimization cycle", async () => {
  const A = "a".repeat(64);
  const campaign = {
    key: "rc-0050", version: 1, name: "CAP-01", mode: "generate", status: "completed", strategies: [A], roles: {}, generation: null,
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: [] }, robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 1, max_iterations: 0, max_backtests: 4, max_duration_hours: 72, max_ai_usd: 1 }, exploratory_paper: { auto_enroll: false, max_strategies: 0 },
    seed: 1, note: null, events: [], experiment: null, generated: [], iterations: [], names: { [A]: { strategy_id: "SF-XAU-M15-MOM-001", version: "1.0" } },
    progress: { planned: 1, by_state: { succeeded: 1 }, problems: [] }, evaluations: {}, outcome: null, outcome_view: null, recoverable: 0, recovered_by: null, ai: [],
    capability_view: { datasets: [{ stage: "robustness", dataset: "r".repeat(64), registered: true, source: "HistData", source_kind: "third_party", timeframe: "M1", capabilities: ["ohlc"], strategy_timeframes: ["M15"], acknowledged_unavailable: true }],
      cost_model: { profile: "cp-0001", registered: true, account_type: "demo", spread_model: "fixed", swap_modelled: false, swap_basis: null, commission_basis: null, latency_simulated: false },
      strategies: [{ version: A, role: "base", strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", reads_bar_spread: true, stages: { development: "ok", robustness: { code: "dataset_incompatible", detail: "reads spread", capability: "broker_bar_spread" } } }] },
    dataset_capabilities: { unavailable: [{ stage: "robustness", version: A, role: "base", strategy_id: "SF-XAU-M15-MOM-001", acknowledged: true, code: "dataset_incompatible", detail: "the strategy reads the bar spread" }] },
    style: { format: "techi-style/1", id: "intraday", label: "Intraday", holding: { min_minutes: 60, max_minutes: 480 }, timeframes: ["M15"], unmet: [] },
    optimization: { mode: "hybrid", policy: {}, versions: { python: 2, ai: 1 }, used: 2, limits: { max_optimization_variants: 4 }, capacity: null, escalations: [],
      cycles: [{ at: "2026-12-07T00:00:00Z", parent: A, space_root: "x", seed: "1", points: [], versions: [], improved: false, technical: ["v1", "v2"] }] },
  };
  mockApi(scenarios.loaded, { ...research, "research/campaigns": ackView(), "research/campaigns/rc-0050": campaign });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "CAP-01" }));
  fireEvent.click(await screen.findByText(/Datasets & capabilities/));
  expect(await screen.findByText("HistData")).toBeInTheDocument();
  expect(screen.getByText(/unavailable: broker bar spread \(MT5 export\)/)).toBeInTheDocument();
  expect(screen.getByText(/the strategy reads the bar spread \(accepted by the operator\)/)).toBeInTheDocument();
  expect(screen.getAllByText(/Intraday/).length).toBeGreaterThan(0);
  fireEvent.click(screen.getByText(/Python parameter exploration · 1 cycles/));
  expect(await screen.findByText("2 technical failures")).toBeInTheDocument();
});

// ---------------------------------------------------------------------------- Workstream 3: automatic lifecycle
const W3_POLICY = { format: "techi-lifecycle-policy/1", default_automatic: true, actor: "research-orchestrator", max_automatic_recoveries: 2,
  steps: [], gates: {}, never_automatic: [] };
const w3List = (extra: Record<string, unknown> = {}) => ({
  campaigns: [{ key: "rc-0031", version: 4, name: "W3 campaign", mode: "existing", status: "completed", strategies: 1, outcome: "INCONCLUSIVE",
    evaluation: "completed_with_technical_errors", recovery_of: null, created_at: "2026-12-07T08:00:00Z", lifecycle_automatic: true }],
  preset: null, generation: { available: false, reason: "not released" },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
  lifecycle_policy: W3_POLICY, ...extra,
});

it("W3: the campaign view shows the automatic lifecycle, its next step and the automatic transitions; recovery is no operator action", async () => {
  const V = "a".repeat(64);
  const campaign = {
    key: "rc-0031", version: 4, name: "W3 campaign", mode: "existing", status: "completed", strategies: [V], roles: {}, generation: null,
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null }, limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], generated: [], iterations: [], experiment: null,
    names: {}, progress: { planned: 2, by_state: { succeeded: 1, failed: 1 }, problems: [] }, evaluations: {}, outcome: null,
    recoverable: 1, recovered_by: "rc-0032", lifecycle: { automatic: true, policy: "techi-lifecycle-policy/1" },
    lifecycle_view: { format: "techi-lifecycle-policy/1", automatic: true, recorded: true, inherited_from: null,
      steps: [{ id: "recovery", automation: "automatic", gate: null }, { id: "robustness_resumption", automation: "automatic", gate: null },
        { id: "continuation", automation: "gate", gate: "operator_ai_budget" }],
      events: [{ at: "2026-12-07T09:00:00Z", event: "lifecycle_automatic", step: "recovery", created: "rc-0032", actor: "research-orchestrator" }],
      children: [{ key: "rc-0032", relation: "recovery", name: "Recovery of rc-0031", status: "running", automatic: true, zero_ai: true,
        max_ai_usd: 0, max_backtests: 12, result: null },
      { key: "rc-0033", relation: "continuation", name: "Continuation of rc-0031", status: "draft", automatic: false, zero_ai: false,
        max_ai_usd: 5, max_backtests: 60, result: null }],
      next: { kind: "none", step: null, gate: null, detail: "nothing further in this campaign" } },
  };
  mockApi(scenarios.loaded, { ...research, "research/campaigns": w3List(), "research/campaigns/rc-0031": campaign });
  renderApp("/research?view=campaigns");
  expect(await screen.findByText("auto")).toBeInTheDocument(); // the list badge
  fireEvent.click(await screen.findByRole("button", { name: "W3 campaign" }));
  const box = await screen.findByTestId("campaign-lifecycle");
  expect(within(box).getByText("Automatic lifecycle")).toBeInTheDocument();
  expect(within(box).getByText("Recovery · automatic")).toBeInTheDocument();
  expect(within(box).getByText("Continuation · gate")).toBeInTheDocument();
  expect(within(box).getByText(/recovery created and started: rc-0032/)).toBeInTheDocument();
  expect(within(box).getByTestId("lifecycle-next")).toHaveTextContent("nothing further");
  const kids = within(box).getByTestId("lifecycle-children"); // F25: linked children with stage and cost
  expect(kids).toHaveTextContent("rc-0032 · Recovery · stage: running · zero-AI (0 USD) · at most 12 backtests · created automatically");
  expect(kids).toHaveTextContent("rc-0033 · Continuation · stage: draft · AI budget 5 USD · at most 60 backtests · created by the operator");
  const { operatorActions } = await import("../pages/ResearchCampaigns");
  const live = { ...campaign, recovered_by: null, status: "completed" } as never;
  expect(operatorActions(live, (s) => s).map((a) => a.id)).not.toContain("recover"); // the orchestrator recovers by itself
  const manual = { ...campaign, recovered_by: null, lifecycle_view: { ...campaign.lifecycle_view, automatic: false } } as never;
  expect(operatorActions(manual, (s) => s).map((a) => a.id)).toContain("recover"); // automation off: the operator button as before
});

it("W3: campaign creation sends the lifecycle opt-in, defaulting to the policy and switchable off", async () => {
  const H5 = "a".repeat(64), D = "d".repeat(64), R = "r".repeat(64), C = "c".repeat(64);
  const preset = {
    name: "B3 wave 1 (preregistered)", mode: "existing", strategies: [H5], roles: { [H5]: { kind: "independent_hypothesis" } }, generation: null,
    development: { dataset: D, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: R }, limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null,
  };
  const inputs = { configured: true, datasets: [D, R], cost_models: [C], dataset_details: [], cost_details: [{ sha256: C, profile: "cp-0001", name: "IC Raw", scenario: "base" }],
    strategies: [{ sha256: H5, strategy_id: "SF-XAU-B3-H5-VEX", label: "0.1", version: "0.1", timeframe: "M15", category: "hypothesis", failed: false }] };
  const { calls } = mockApi(scenarios.loaded, { ...research, "research/inputs": inputs, "research/campaigns": w3List({ campaigns: [], preset }) });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByText("Advanced form")); // P2-02: the complete form (the wizard is /research/new)
  const toggle = await screen.findByRole("checkbox", { name: "Automatic lifecycle" });
  expect(toggle).toBeChecked(); // the policy default
  fireEvent.click(screen.getByRole("button", { name: "Use the prepared B3 wave 1 campaign" }));
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole("button", { name: "Create campaign" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns")).toBe(true));
  const posted = calls.find((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns")!.body as Record<string, unknown>;
  expect(posted.lifecycle).toEqual({ automatic: false });
});

it("W3: the lifecycle trace marks gated steps and says who takes the next step", async () => {
  const ids = ["campaign", "origin", "development", "combined_stress", "robustness", "learning", "candidate", "qualification", "paper", "demo"];
  const gate: Record<string, string> = { campaign: "operator_start", qualification: "protected_validation", paper: "promotion_approval", demo: "promotion_approval" };
  mockApi(scenarios.loaded, traceDossier({
    format: "techi-lifecycle-trace/1", strategy_version: "5".repeat(64), current_step: "qualification",
    steps: ids.map((id) => ({ id, status: ["qualification", "paper", "demo"].includes(id) ? "pending" : "done", detail: null,
      automation: gate[id] ? "gate" : "automatic", gate: gate[id] ?? null })),
    by_step: {}, lifecycle_state: "registered", next_required_action: "formal qualification not run", blocked_by: [], native: null,
    automation: { policy: "techi-lifecycle-policy/1", automatic: true, next: { kind: "gate", step: "qualification", gate: "protected_validation" },
      campaigns: [{ key: "rc-0031", status: "completed", automatic: true }], linked: [] },
    read_only: true, promotes: false,
  }));
  renderApp("/strategies?tab=research");
  const trace = await screen.findByTestId("lifecycle-trace");
  expect(within(trace).getAllByText("gate")).toHaveLength(4);
  expect(within(trace).getByTestId("lifecycle-next")).toHaveTextContent("waiting for a gate: protected validation (hold-out) · Qualification");
  expect(within(trace).getByText("on")).toBeInTheDocument();
});

// WA-1 design R (AQ #29): the explicit, recorded methodology change of a legacy campaign's recovery
function wa1Campaign(extra: Record<string, unknown>) {
  const V = "a".repeat(64);
  return {
    key: "rc-0021", version: 5, name: "rc-0021 robustness", mode: "existing", status: "completed", strategies: [V], roles: {}, generation: null,
    development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 8, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], generated: [], iterations: [], experiment: "x-0021",
    names: { [V]: { strategy_id: "SF-XAU-T", version: "0.1" } },
    progress: { planned: 4, by_state: { succeeded: 2, failed: 2 }, problems: [] },
    evaluations: { [V]: { strategy_version: V, stages: { development: { status: "pass", cost_sensitivity: null, reasons: [], technical: [], runs: [] } } } },
    outcome: { result: "INCONCLUSIVE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "INCONCLUSIVE", recorded_result: "INCONCLUSIVE", evaluation: "completed_with_technical_errors", derived_at_read: false,
      technical_failures: [], runs: 4, runs_with_evidence: 2, summary: "Inconclusive." },
    recoverable: 2, recovery: null, ...extra,
  };
}

function mockWa1(campaign: Record<string, unknown>) {
  return mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0021", version: 5, name: "rc-0021 robustness", mode: "existing", status: "completed", strategies: 1,
        outcome: "INCONCLUSIVE", evaluation: "completed_with_technical_errors", recovery_of: null, created_at: "2026-12-06T10:00:00Z" }],
      preset: null, generation: { available: false, reason: "paid AI generation is not released" },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
      trial_accounting: { n_raw: 275, n_sel: 21, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0021": campaign,
  });
}

const GAP_LABEL = "Re-evaluate under the current gap policy (WA-1, source_minutes/1)";

it("WA-1: a legacy campaign's recovery may be re-evaluated under the current gap policy (sent only when checked)", async () => {
  const { calls } = mockWa1(wa1Campaign({}));
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "rc-0021 robustness" }));
  const box = await screen.findByRole("checkbox", { name: GAP_LABEL });
  expect(screen.getAllByText(/Development is re-run under the new rule before robustness; old evidence is kept\./).length).toBeGreaterThan(0);
  fireEvent.click(box);
  fireEvent.click(screen.getByRole("button", { name: "Prepare recovery campaign" }));
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns/rc-0021/recovery")).toBe(true));
  const posted = calls.find((c) => c.url === "/api/v1/research/campaigns/rc-0021/recovery")!.body as Record<string, string>;
  expect(posted).toEqual({ gap_policy: "source_minutes/1", password: "operator-password-1", code: "123456" });
});

it("WA-1: a campaign under the current gap policy offers no re-evaluation and shows a recorded methodology change", async () => {
  mockWa1(wa1Campaign({
    evaluation: { gap_policy: "source_minutes/1" },
    methodology_change: { of: "rc-0021", gap_policy: { from: null, to: "source_minutes/1" },
      reason: "WA-1 design R, operator decision 2026-12-08 (AQ #29)", note: "x" },
  }));
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: "rc-0021 robustness" }));
  expect(await screen.findByRole("button", { name: "Prepare recovery campaign" })).toBeInTheDocument();
  expect(screen.queryByRole("checkbox", { name: GAP_LABEL })).not.toBeInTheDocument();
  expect(screen.getByText("Methodology change")).toBeInTheDocument();
  expect(screen.getByText(/gap policy legacy → source_minutes\/1 · WA-1 design R, operator decision 2026-12-08 \(AQ #29\)/)).toBeInTheDocument();
});

it("F5: the campaign detail renders at most one primary action, the server's next_action; the panels stay secondary", async () => {
  const A = "a".repeat(64), S = "5".repeat(64);
  const run = { role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "e".repeat(64), trades: 310, net: 1415.32, g2_pass: true };
  const stages = { development: { status: "pass", cost_sensitivity: 0.15, reasons: [], runs: [run] },
    robustness: { status: "unavailable", cost_sensitivity: null, reasons: [], technical: [], runs: [],
      unavailable: { code: "dataset_incompatible", capability: "broker_bar_spread", detail: "x", stage: "robustness", dataset: "r".repeat(64) } } };
  const base = {
    key: "rc-0040", version: 3, name: "Recovery of rc-0039: GOLD-ROOT", mode: "existing", status: "completed", strategies: [A], roles: {},
    generation: { model: "m", templates: ["t"] }, development: { dataset: "d".repeat(64), cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: "r".repeat(64) },
    limits: { max_generated: 1, max_iterations: 1, max_backtests: 8, max_duration_hours: 72, max_ai_usd: 1 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0009", generated: [], iterations: [],
    names: { [A]: { strategy_id: "S-A", version: "1.0" } }, progress: { planned: 2, by_state: { succeeded: 2, failed: 1 }, problems: [] },
    evaluations: { [A]: { strategy_version: A, stages } }, outcome: null, outcome_view: null,
    recoverable: 1, recovered_by: null, ai: [], stop: null, continued_by: null,
    robustness_resumption: { versions: [A], missing_capabilities: ["broker_bar_spread"], open: null,
      datasets: [{ key: "ds-5555", sha256: S, source: "MT5 export", source_kind: "mt5_export", timeframe: "PERIOD_M5", server: "Demo",
        first_utc: "2018-01-02T00:00:00+00:00", last_utc: "2021-12-30T00:00:00+00:00" }] },
    root_name: "GOLD-ROOT",
    campaign_lineage: [{ key: "rc-0039", relation: null, name: "GOLD-ROOT" }, { key: "rc-0040", relation: "recovery", name: "Recovery of rc-0039: GOLD-ROOT" }],
    next_action: { action: "robustness", step: "robustness_resumption", gate: null, kind: "operator", detail: "x", reauth: true, method: "POST",
      path: "/research/campaigns/rc-0040/robustness", performed_by: "operator", blocked: null, params: { dataset: S, versions: 1 } },
  };
  const { calls } = mockApi(scenarios.loaded, {
    ...research,
    "research/campaigns": {
      campaigns: [{ key: "rc-0040", version: 3, name: base.name, mode: "existing", status: "completed", strategies: 1, outcome: null, evaluation: null, recovery_of: "rc-0039", created_at: "2026-12-09T00:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
      trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0040": base,
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByRole("button", { name: base.name }));
  const detail = await screen.findByTestId("campaign-detail");
  const primary = () => within(detail).getAllByRole("button").filter((b) => b.className.split(" ").includes("bg-action"));
  await waitFor(() => expect(within(detail).getByTestId("campaign-next-action")).toBeInTheDocument());
  expect(primary()).toHaveLength(1); // recovery, robustness and continuation are all possible: ONE recommendation
  expect(within(detail).queryByText("Needs your action")).toBeNull();
  expect(within(detail).getByText(/rc-0039 → rc-0040 · root campaign: GOLD-ROOT/)).toBeInTheDocument();
  // the panels stay reachable as secondary actions
  expect(within(detail).getAllByRole("button", { name: "Prepare recovery campaign" }).length).toBe(1);
  expect(within(detail).getAllByRole("button", { name: "Prepare robustness campaign" }).length).toBe(2);
  fireEvent.click(primary()[0]!);
  const dialog = await waitFor(() => {
    const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
    if (!found) throw new Error("no reauth dialog yet");
    return found;
  });
  expect(within(dialog).getByText(/Robustness dataset: ds-5555 · MT5 export · 2018-01-02 – 2021-12-30 · 555555555555/)).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
  fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
  await waitFor(() => expect(calls.some((x) => x.method === "POST" && x.url === "/api/v1/research/campaigns/rc-0040/robustness")).toBe(true));
  expect(calls.find((x) => x.url === "/api/v1/research/campaigns/rc-0040/robustness")!.body).toEqual({ dataset: S, password: "operator-password-1", code: "123456" });
});

it("F5: next_action null (the orchestrator acts) renders no primary action and a host-command action is no button", async () => {
  const { NextAction } = await import("../pages/ResearchCampaigns");
  const { render } = await import("@testing-library/react");
  const none = render(<NextAction action={null} onRun={() => undefined} />);
  expect(none.container.querySelectorAll("button")).toHaveLength(0);
  none.unmount();
  const host = render(<NextAction action={{ action: "dataset_admission", step: "robustness_resumption", gate: "dataset_admission", kind: "gate", detail: null,
    reauth: false, method: null, path: null, performed_by: "host_command", blocked: null, params: { versions: 1 } }} onRun={() => undefined} />);
  expect(host.container.querySelectorAll("button")).toHaveLength(0);
  expect(host.getByText(/Register a compatible dataset \(host command\)/)).toBeInTheDocument();
  host.unmount();
  const { NextActionInfo } = await import("../pages/ResearchCampaigns");
  const info = render(<NextActionInfo items={[{ id: "incomplete", text: "The evaluation is incomplete" }, { id: "open", text: "A robustness resumption is already open: rc-0041" }]} />);
  expect(info.getByTestId("campaign-next-info").querySelectorAll("li")).toHaveLength(2);
  expect(info.container.querySelectorAll("button")).toHaveLength(0); // informational only
});
