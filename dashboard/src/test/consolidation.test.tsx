// C2 (OD-45) acceptance: one navigation of eight operator areas, one campaign workflow (with the AI model, objective,
// strategy families, counts, improvement rounds and budget, priced by the factory's own preview), one strategy
// management interface with the research result, one learning monitor, and every former deep link still resolving.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ManagerList } from "../api/types";
import { NAV_GROUPS } from "../components/Layout";
import { mockApi, renderApp, scenarios } from "./render";

const TPL = "a".repeat(64);
const campaigns = {
  campaigns: [], preset: null,
  generation: { available: false, reason: "paid AI generation is not released (factory.research_lab.PAID_GENERATION_FROM_UI = False)",
    models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 4, output_per_mtok: 20, default: true,
      effort_levels: ["low", "medium", "high"], default_effort: "high", max_output_tokens: 64000 }],
    templates: [{ template: TPL, strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", server: "ICMarketsSC-Demo", snapshot: "b".repeat(64) }] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 8 },
  trial_accounting: { n_raw: 283, n_sel: 25, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
};

it("has nine areas and no Strategy Factory or Research Laboratory workflow (V3.1)", () => {
  expect(NAV_GROUPS).toHaveLength(9);
  const paths = NAV_GROUPS.flatMap((g) => g.items.map((i) => i.to));
  expect(paths).not.toContain("/factory");
  // /learning is a tab of the Strategy Manager and /mt5 part of Accounts and terminals (both redirect)
  expect(paths).toEqual(expect.arrayContaining(["/research", "/strategies", "/advanced", "/trading", "/control", "/health"]));
  expect(new Set(paths).size).toBe(paths.length); // no duplicate navigation entry
});

it("v03.9.4-rc3: one simple AI-generation form; templates, datasets, costs and limits resolved; Fable selectable; fail closed", async () => {
  const DEV = "d".repeat(64), ROB = "r".repeat(64);
  const view = {
    ...campaigns,
    generation: { available: true, reason: "the factory generator",
      models: [...campaigns.generation.models, { id: "claude-fable-5-2", display_name: "Claude Fable 5.2", input_per_mtok: 8, output_per_mtok: 40,
        default: false, effort_levels: ["low", "medium", "high", "xhigh"], default_effort: "high", max_output_tokens: 128000,
        output_tokens_by_effort: { low: 12000, medium: 24000, high: 48000, xhigh: 64000 } }],
      templates: [{ ...campaigns.generation.templates[0], instrument: "XAUUSD" }] },
    defaults: { development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
      robustness: { enabled: true, dataset: ROB }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] },
  };
  const inputs = { configured: true, datasets: [DEV, ROB], cost_models: [],
    strategies: Array.from({ length: 3 }, (_, i) => ({ sha256: String(i).repeat(64), strategy_id: `SF-XAU-M5-MOM-001-C01-0${i}`, label: "1.0", version: "1.0", timeframe: "M5", category: "generated", failed: true })),
    dataset_details: [{ sha256: DEV, symbol: "XAUUSD", timeframe: "PERIOD_M5", source: "mt5_export", partition: null, first_bar: "2024-01-02T00:00:00Z", last_bar: "2025-09-30T00:00:00Z", span_class: "D" },
      { sha256: ROB, symbol: "XAUUSD", timeframe: "PERIOD_M1", source: "histdata", partition: null, first_bar: "2018-01-02T00:00:00Z", last_bar: "2021-11-30T00:00:00Z", span_class: "D" }],
    cost_details: [{ sha256: "c".repeat(64), profile: "cp-0001", name: "IC Raw", scenario: "base" }, { sha256: "e".repeat(64), profile: "cp-0001", name: "IC Raw", scenario: "combined_stress" }] };
  const { calls } = mockApi(scenarios.loaded, {
    "research/campaigns": view, "research/inputs": inputs,
    "factory/lab/preview": { cost: { first_call_worst_case_usd: 0.4497, later_call_bound_usd: 0, calls_worst_case_usd: 0.4497, budget_usd: 2,
      campaign_worst_case_usd: 0.4497, basis: "b" } },
    // WS-A D-2: the default maximum backtests is the server's (26 here, never the former 6 versions x 4 in the dashboard)
    "research/campaigns/validate": { format: "techi-campaign-validation/1", valid: true, problems: [], checks: [], capacity: null, records: false,
      suggestions: { robustness: null, allocation: null }, evaluation: null,
      effective_allocation: { format: "techi-effective-allocation/1", mode: "ai_only", backtests_per_version: 4, development_backtests_per_version: 2,
        robustness_enabled: true, initial_versions: 4, ai_rounds: 2, ai_versions_per_round: 1, ai_improvement_versions: 2,
        python_variants_first_opportunity: 0, python_room_limited_by: null, existing_backtests: 0, first_opportunity_planned_backtests: 8,
        first_opportunity: null, development_backtests: 12, robustness_backtests: 12, reserved_backtests: 8, max_backtests: 300,
        min_max_backtests: 16, default_max_backtests: 26, rule: "r" } },
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByText("Advanced form")); // P2-02: the complete form (the wizard is /research/new)
  // the normal workflow asks only for these; no strategy version list, no dataset or cost selects outside Advanced
  for (const label of ["Campaign name", "Instrument", "Timeframe", "AI model", "Research objective", "Maximum strategy versions", "Maximum AI budget (USD)"]) {
    expect(screen.getByLabelText(label)).toBeInTheDocument();
  }
  expect(screen.queryByText(/SF-XAU-M5-MOM-001-C01-00/)).not.toBeInTheDocument();
  // the model is chosen first and stays chosen (before rc3 it snapped back to the default until a template was ticked)
  fireEvent.change(screen.getByLabelText("AI model"), { target: { value: "claude-fable-5-2" } });
  expect((screen.getByLabelText("AI model") as HTMLSelectElement).value).toBe("claude-fable-5-2");
  fireEvent.change(screen.getByLabelText("Campaign name"), { target: { value: "SF-XAU-M15 autonomous pilot 1" } });
  fireEvent.change(screen.getByLabelText("Research objective"), { target: { value: "trend continuation after volatility compression" } });
  const resolved = await screen.findByLabelText("Resolved configuration");
  expect(within(resolved).getByText("SF-XAU-M15-MOM-001 · M15 · ICMarketsSC-Demo")).toBeInTheDocument();
  expect(within(resolved).getByText(/mt5_export · 2024-01-02 → 2025-09-30 · D/)).toBeInTheDocument();
  expect(within(resolved).getByText(/histdata · 2018-01-02 → 2021-11-30 · D/)).toBeInTheDocument();
  expect(within(resolved).getByText("IC Raw · base + combined_stress")).toBeInTheDocument();
  expect(await within(resolved).findByText(/6 versions · 2 improvement rounds · 26 backtests · 72 h · 5 USD/)).toBeInTheDocument();
  expect(await within(resolved).findByTestId("effective-allocation")).toHaveTextContent("minimum 16 · default 26");
  expect(await within(resolved).findByText(/Worst case per call: 0.4497 USD · at most 3 calls · hard budget: 5 USD/)).toBeInTheDocument();
  expect(within(resolved).getByText("48,000 tokens (thinking included)")).toBeInTheDocument(); // Fable high: never the fixed 12 000
  await waitFor(() => {
    const last = calls.filter((c) => c.url === "/api/v1/factory/lab/preview").at(-1)!.body as { form: Record<string, unknown> };
    expect(last.form).toMatchObject({ template_version_id: TPL, model: "claude-fable-5-2", max_calls: 1, max_candidates: 6,
      max_output_tokens: 48000 }); // re-priced for the chosen model at its effort budget
  });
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
  const body = calls.find((c) => c.method === "POST" && c.url === "/api/v1/research/campaigns")!.body as Record<string, unknown>;
  expect(body).toMatchObject({
    name: "SF-XAU-M15 autonomous pilot 1", mode: "generate", strategies: [], roles: {},
    generation: { model: "claude-fable-5-2", effort: null, objective: "trend continuation after volatility compression", templates: [TPL] },
    development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: ROB },
    limits: { max_generated: 6, max_iterations: 2, max_backtests: 26, max_duration_hours: 72, max_ai_usd: 5 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, password: "operator-password-1", code: "123456",
  });
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/generate"))).toBe(false)); // nothing generates here
});

it("v03.9.4-rc3: without a resolvable configuration the AI-generation form fails closed and says why", async () => {
  mockApi(scenarios.loaded, {
    "research/campaigns": { ...campaigns, generation: { ...campaigns.generation, available: true },
      defaults: { development: { dataset: null, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
        robustness: { enabled: false, dataset: null }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 },
        problems: ["no registered development dataset of the released D span xauusd-factory-is"] } },
    "research/inputs": { configured: true, strategies: [], datasets: [], cost_models: [] },
  });
  renderApp("/research?view=campaigns");
  fireEvent.click(await screen.findByText("Advanced form")); // P2-02: the complete form (the wizard is /research/new)
  fireEvent.change(screen.getByLabelText("Campaign name"), { target: { value: "x" } });
  expect(screen.getByText("No eligible configuration")).toBeInTheDocument();
  expect(screen.getByText(/no registered development dataset of the released D span/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Create campaign" })).toBeDisabled();
});

it("Strategy Manager shows the research result apart from the lifecycle (a development candidate is not qualified)", async () => {
  const id = "c".repeat(64);
  const list: ManagerList = {
    view: "active", total: 1, archived: 0, reauth_expires_at: null, drafts: [],
    facets: { state: ["registered"], family: [], timeframe: ["M15"], campaign: [], verdict: [] },
    versions: [{ version_id: id, strategy_id: "SF-XAU-B3-H5-VEX-V1", version: "0.1", program: "SF-XAU-B3-H5-VEX-V1", program_family: "x",
      family: null, campaign: null, instrument: "XAUUSD", timeframe: "M15", engine: "gold_bot", source: "bundled", registered_at: "2026-12-04T00:00:00Z",
      state: "registered", state_source: "evidence", archived: false, trials: 0, verdict: null, trial_row: null, dsr_max: null,
      research: { stage: "research_eligible", next_blocked_by: "development: fail", development: "fail", robustness: "no_evidence",
        preregistered: [{ hypothesis: "h-0001", metric: "r.mean", direction: "at_least", size: 0.1, value: 0.0887, result: "fail" }],
        evidence: 4, campaigns: ["rc-0002", "rc-0003"], qualification: null, lineage: null,
        paper: { exploratory: null, ea: [], exploratory_eligible: false,
          ea_compatible: { compatible: false, reason: "only agent_quant_mt5 versions run in the MT5 EA" } } } }],
  };
  mockApi(scenarios.loaded, { "factory/manager": list });
  renderApp("/strategies?tab=manager");
  const row = (await screen.findByText("SF-XAU-B3-H5-VEX-V1 v0.1")).closest("tr")!;
  expect(within(row).getByText("research_eligible")).toBeInTheDocument();
  expect(within(row).getByText("rc-0002, rc-0003")).toBeInTheDocument();
  fireEvent.click(within(row).getByRole("button", { name: /SF-XAU-B3-H5-VEX-V1 v0.1/ }));
  expect(await screen.findByText("Research result")).toBeInTheDocument();
  expect(screen.getByText(/Preregistered r.mean at_least 0.1/)).toBeInTheDocument();
  expect(screen.getByText("Not qualified")).toBeInTheDocument();
  expect(screen.getByText("Path to execution")).toBeInTheDocument(); // C3: research -> exploratory -> EA -> formal -> DEMO
  expect(screen.getByText(/not compatible: only agent_quant_mt5 versions run in the MT5 EA/)).toBeInTheDocument();
  expect(screen.getAllByText("not reached").length).toBe(2); // formal PAPER and controlled DEMO
});

it("C3: strategy PAPER in one place: EA portfolios and the exploratory research PAPER (not released, never an order)", async () => {
  mockApi(scenarios.loaded, { "research/exploratory-paper": { released: false, label: "NOT FINANCIALLY QUALIFIED — EXPLORATORY PAPER",
    enrollments: [], broker_orders: "never" } });
  renderApp("/control");
  expect(await screen.findByText("Exploratory research PAPER")).toBeInTheDocument();
  expect(screen.getByText("Exploratory PAPER is not released")).toBeInTheDocument();
  expect(screen.getByText("NOT FINANCIALLY QUALIFIED — EXPLORATORY PAPER")).toBeInTheDocument();
});

it("Learning monitors the development lessons and the improvement rounds (tier D apart from G and X)", async () => {
  mockApi(scenarios.loaded, {
    "research/learning": {
      notice: "n", comparison: { columns: [], strategies: [] }, refused: [], lessons: [], hypotheses: [], experiments: [], validations: {},
      trial_accounting: { binding: "N_sel", n_raw: 283, n_sel: 25, format: "techi-trial-accounting/2", superseded: "x",
        components: { factory_runs: 270, research_trials: 13, technical_reruns_not_counted: 0, holdout_looks: 0 },
        selection: { factory_trials: 18, research_units: 7, holdout_looks: 0, stress_scenarios_not_counted: 6, technical_reruns_not_counted: 0,
          representative: { factory: "base run" }, calendars: { research: "xau-session-17ny/1" }, annualization: "a", units: [] },
        reported: { factory_by_family: {}, research_by_strategy: {}, research_n_eff: { n: 1, mean_correlation: null, n_eff: null, unavailable: "x" } },
        g4_min_dsr: 0.95, limitations: [] },
      qualification: { policy: {}, stages: [], format: "f", versions: [] },
      spans: { format: "techi-span/1", sha256: "s".repeat(64), spans: [], validation_spans: [], reserved_spans: [] },
      profiles: { limits: {}, notice: "n" }, agents: { roles: [], gates: {} }, taxonomy: { format: "t", thresholds: {} },
      hypothesis_statuses: [], hypothesis_edges: {}, trial_kinds: [], blocked: {},
      development: { policy: {}, policy_sha256: "p".repeat(64),
        tiers: { D: "development diagnostics: the improvement loop only (techi-dev-lesson/1)", G: "reproduced observations: generator-visible (techi-trial-lesson/2)",
          X: "restricted observations: diagnostics only, never in a generator payload" },
        records: [{ evidence_id: "e".repeat(64), strategy_version: "c".repeat(64), eligible: true, reasons: [],
          lessons: [{ kind: "negative_expectancy_before_costs", observation: "o", hypothesis: "Change the entry signal, not the costs" }] }],
        rounds: [{ campaign: "rc-0004", id: "r1", kind: "improve", status: "done", source: "c".repeat(64), lessons: 8, versions: ["d".repeat(64)],
          refused_proposals: 1, cost_usd: 0.1, error: null }],
        // P1-03 / P1-04: derived on read, informational
        attribution: { format: "techi-lesson-attribution/1", notice: "n", links: "l", lessons_total: 3, requests: [], lessons: [],
          totals: { requests: 1, lessons: 3, reproduced: 3, candidates: 2, technical: { evaluated_with_evidence: 2, not_evaluated: 0 },
            financial: { positive_gross: 1, positive_net: 1, positive_stress_net: 0, development_pass: 0, robustness_pass: 0, robustness_fail: 0 },
            predictions: { held: 1, failed: 1, not_evaluated: 0 } } },
        weaknesses: { format: "techi-learning-weaknesses/1", notice: "n", recurring_share: 0.5, g5_sample: 100, codes: {}, cross_timeframe: {}, mechanisms: {},
          timeframes: { M5: { versions: 24, evaluated_with_evidence: 24, technical_incomplete: 0, development_pass: 0,
            robustness: { evaluated: 0, pass: 0, fail: 0 }, medians: { trades: 551, gross: -744, net: -985, stress_net: -1772 }, codes: {},
            recurring: ["no_execution_adjusted_edge"], failing_gates: { G1: 24 },
            execution_costs: { versions: 24, trades: 15345, gross_before_execution: 2466.55, spread_cost: 20034.26, slippage_cost: 7718.25,
              commission: 6337.17, cost_per_trade: 2.2215, share_of_gross_before_execution: 13.8208 } } } },
        market_adjusted: { format: "techi-market-adjusted/1", gating: false, generator_visible: false, limitations: ["a development observation, never evidence of an edge and never a gate"],
          timeframes: { H1: { versions: 9, unavailable: 1, small_sample: 2, net_positive: 5, net_positive_without_market: 1, compared: 6, above_benchmark: 3, net_positive_and_both: 1 } } } },
    },
  });
  renderApp("/learning");
  expect(await screen.findByText("Development learning (tier D)")).toBeInTheDocument();
  expect(screen.getByText("Predictions held / failed")).toBeInTheDocument();
  expect(screen.getByText("Recurring weaknesses and execution costs by timeframe")).toBeInTheDocument();
  expect(screen.getByText("no_execution_adjusted_edge")).toBeInTheDocument();
  expect(screen.getByText("Results without the market's own move")).toBeInTheDocument();
  expect(screen.getByText("3 / 6")).toBeInTheDocument(); // above the matched benchmark, of the versions that carry one
  expect(screen.getByText("1382%")).toBeInTheDocument(); // costs exceed the edge before costs: shown, never hidden
  expect(screen.getByText(/reproduced observations: generator-visible/)).toBeInTheDocument();
  expect(screen.getByText(/restricted observations: diagnostics only/)).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "Propose hypothesis" })).toBeNull(); // no manual improvement workflow here
});

it("Strategy Manager shows the lifecycle track, PAPER/DEMO eligibility only, the blocking reason and marks missing data unavailable", async () => {
  const mk = (n: string, research: ManagerList["versions"][number]["research"], state: ManagerList["versions"][number]["state"] = "registered") => ({
    version_id: n.repeat(64), strategy_id: `S-${n}`, version: "1.0", program: "p", program_family: "x", family: null, campaign: null, instrument: "XAUUSD",
    timeframe: "M15", engine: "gold_bot", source: "bundled" as const, registered_at: "2026-12-04T00:00:00Z", state, state_source: "evidence" as const,
    archived: false, trials: 0, verdict: null, trial_row: null, dsr_max: null, research });
  const paper = { exploratory: null, ea: [], exploratory_eligible: false, ea_compatible: { compatible: true, reason: null } };
  const list: ManagerList = {
    view: "active", total: 3, archived: 0, reauth_expires_at: null, drafts: [],
    facets: { state: [], family: [], timeframe: [], campaign: [], verdict: [] },
    versions: [
      mk("a", { stage: "research_eligible", next_blocked_by: "development: fail", development: "fail", robustness: null, preregistered: [], evidence: 1, campaigns: ["rc-1"], qualification: null, lineage: null, paper }),
      mk("b", { stage: "exploratory_paper_eligible", next_blocked_by: null, development: "pass", robustness: "pass", preregistered: [], evidence: 2, campaigns: ["rc-2"], qualification: null, lineage: null, paper }),
      mk("c", undefined),
    ],
  };
  mockApi(scenarios.loaded, { "factory/manager": list });
  renderApp("/strategies?tab=manager");
  const rowOf = async (n: string) => (await screen.findByText(`S-${n} v1.0`)).closest("tr")!;
  expect(within(await rowOf("a")).getByText("PAPER: blocked")).toBeInTheDocument();
  expect(within(await rowOf("b")).getByText("PAPER: eligible")).toBeInTheDocument();
  expect(within(await rowOf("b")).getByText("DEMO: not reached")).toBeInTheDocument();
  expect(within(await rowOf("c")).getByText("PAPER: unavailable")).toBeInTheDocument();
  fireEvent.click(within(await rowOf("a")).getByRole("button", { name: /S-a v1.0/ }));
  const track = await screen.findByTestId("lifecycle-track");
  expect(within(track).getByText("Development screen: blocked")).toBeInTheDocument();
  expect(within(track).getByText(/Blocked at Development screen: development: fail/)).toBeInTheDocument();
  expect(within(track).getByText(/never permission to trade/)).toBeInTheDocument();
  // the duplicated campaign list was removed from the expanded result; the Campaign column keeps it
  expect(within(await rowOf("a")).getByText("rc-1")).toBeInTheDocument();
  expect(within(screen.getByRole("main")).queryByText("Research campaigns")).toBeNull();
});

it("the overview lists what needs the operator from the actions inbox and links to it (F4: never the full campaign list)", async () => {
  const action = (id: string, gate: string, title: string, link: string, severity = "action") => ({
    id, gate, kind: "campaign_start", severity, title, title_msg: { code: "operator_actions.campaign_start", params: { campaign: "DRAFT-X" } },
    detail: null, target: { type: "campaign", id: "rc-0040", label: "DRAFT-X" }, link, reauth_required: true, performed_by: "dashboard",
    executable: false, blocked: severity === "blocked" ? "promotion is disabled on this server (MAQ_API_ENABLE_PROMOTION)" : null,
    blocked_msg: null, since: "2026-12-07T00:00:00Z" });
  const inbox = { ...(scenarios.loaded["operator/actions"] as object), count: 1, blocked_count: 1, actions: [
    action("operator_start:campaign:rc-0040:campaign_start", "operator_start", "Start the draft campaign DRAFT-X", "/research?campaign=rc-0040"),
    { ...action("promotion_approval:approval_request:1:approval_decision", "promotion_approval", "Decide approval request #1", "/strategies?tab=manager", "blocked"),
      title_msg: { code: "operator_actions.approval_pending", params: { request: 1, action: "mark_paper_eligible", strategy: "SF", version: "0.1" } } },
  ] };
  const { calls } = mockApi(scenarios.loaded, { "operator/actions": inbox });
  renderApp("/");
  const link = await screen.findByRole("link", { name: "Start the draft campaign DRAFT-X" });
  expect(link).toHaveAttribute("href", "/research?campaign=rc-0040");
  expect(screen.queryByText(/Decide approval request/)).toBeNull(); // a blocked action is not "needs your action"
  expect(screen.getByRole("link", { name: "All" })).toHaveAttribute("href", "/actions");
  expect(calls.some((c) => c.url.startsWith("/api/v1/research/campaigns"))).toBe(false);
});
