// Strategy Factory 2.2: the wizard's structured research controls (mechanism families, direction, session ranges, the
// descriptive objective, the operator semantics), the SF2.2 population panel and the technical / financial outcome split.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CampaignConfigView, CampaignInput, CampaignPopulation, CampaignValidation } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const DEV = "d".repeat(64), MT5 = "m".repeat(64), TPL = "a".repeat(64), V1 = "1".repeat(64);
const FAMILIES = ["trend_following", "momentum", "mean_reversion", "pullback", "breakout", "volatility_filtered"];
const CONFIG: CampaignConfigView = {
  preset: null,
  defaults: { development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: MT5 }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] },
  generation: { available: true, reason: "ok",
    models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 5, output_per_mtok: 25, default: true,
      effort_levels: ["low", "medium", "high"], default_effort: "high", max_output_tokens: 64000 }],
    templates: [{ template: TPL, strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "b".repeat(64) }] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  styles: null, statuses: [], actions: [],
  lifecycle_policy: { default_automatic: true } as CampaignConfigView["lifecycle_policy"],
};
const VALID: CampaignValidation = {
  format: "techi-campaign-validation/1", valid: true, problems: [], checks: [], capacity: null, records: false,
  suggestions: { robustness: null, allocation: null }, evaluation: null, effective_allocation: null,
};
const validations = (calls: Array<{ method: string; url: string; body: unknown }>): CampaignInput[] =>
  calls.filter((c) => c.method === "POST" && c.url.startsWith("/api/v1/research/campaigns/validate")).map((c) => c.body as CampaignInput);

async function openWizard() {
  const api = mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG, "research/campaigns/validate": VALID });
  renderApp("/research/new");
  fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "sf22" } });
  return api;
}
const BASE = { population: 60, generations: 8, max_evaluations: 1000, max_hours: 6, finalists: 5, fitness: "techi-sf2-fitness/2", research_schema: "techi-sf22-research/1" };

describe("SF2.2 wizard", () => {
  it("a default Local campaign opts into SF2.2 with every family, any direction and session ranges", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toEqual({ ...BASE,
      mechanisms: { families: FAMILIES, direction: "any", session_ranges: true } }));
    expect(screen.getByRole("radio", { name: "Strategy Factory 2.2 · structured (recommended)" })).toBeChecked();
    const box = screen.getByTestId("wizard-mechanisms");
    for (const f of ["Trend following", "Momentum", "Mean reversion", "Pullback", "Breakout", "Volatility filtered"]) expect(within(box).getByRole("checkbox", { name: f })).toBeChecked();
    expect(box).toHaveTextContent("enters a retracement inside an existing trend");
    expect(screen.queryByTestId("wizard-learning")).toBeNull(); // whole-span learning is refused by SF2.2
  });

  it("a restricted family selection, a direction and preference weights are sent; unselected families lose their weight", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    const box = screen.getByTestId("wizard-mechanisms");
    for (const f of ["Momentum", "Mean reversion", "Pullback", "Volatility filtered"]) fireEvent.click(within(box).getByRole("checkbox", { name: f }));
    fireEvent.change(within(box).getByLabelText("Direction policy"), { target: { value: "long_only" } });
    fireEvent.click(within(box).getByRole("checkbox", { name: "London and New York opening ranges" }));
    fireEvent.change(within(box).getByLabelText("Preference Breakout"), { target: { value: "2.5" } });
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toEqual({ ...BASE,
      mechanisms: { families: ["trend_following", "breakout"], preferences: { breakout: 2.5 }, direction: "long_only", session_ranges: false } }));
    expect(within(box).queryByLabelText("Preference Momentum")).toBeNull(); // a preference exists only for a selected family
  });

  it("no family selected is a client-side problem and no body is sent for it", async () => {
    await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    const box = screen.getByTestId("wizard-mechanisms");
    for (const f of ["Trend following", "Momentum", "Mean reversion", "Pullback", "Breakout", "Volatility filtered"]) fireEvent.click(within(box).getByRole("checkbox", { name: f }));
    expect((await screen.findAllByText("Select at least one mechanism family")).length).toBeGreaterThan(0);
  });

  it("choosing 2.1 or 2.0 sends the earlier body (no research_schema); learning stays available there", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    fireEvent.click(screen.getByRole("radio", { name: "Strategy Factory 2.1 · edge-aware" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toEqual({ population: 60, generations: 8, max_evaluations: 1000, max_hours: 6, finalists: 5,
      fitness: "techi-sf2-fitness/2" }));
    expect(screen.queryByTestId("wizard-mechanisms")).toBeNull();
    expect(screen.getByTestId("wizard-learning")).toBeInTheDocument();
  });

  it("states that the objective is descriptive in Local mode and quoted to the AI only in Hybrid; the rates have operator semantics", async () => {
    await openWizard();
    expect(screen.queryByTestId("wizard-objective-note")).toBeNull(); // AI research: the objective drives the AI
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    expect(screen.getByTestId("wizard-objective-note")).toHaveTextContent("In Local mode the research objective is descriptive only; generation follows the structured mechanism settings.");
    expect(screen.getByTestId("wizard-sf22-operators")).toHaveTextContent("Immigrant share: probability of a fresh random hypothesis. Crossover: probability a child combines two parents. Mutation: probability the child is then mutated. Neither = the parent simply survives (no new hypothesis).");
    fireEvent.click(screen.getByRole("radio", { name: "Hybrid Evolution" }));
    expect(screen.getByTestId("wizard-objective-note")).toHaveTextContent("In Hybrid mode the research objective is quoted to the AI only");
  });

  it("the review lists the engine, the families, the direction and the session ranges", async () => {
    await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    fireEvent.click(within(screen.getByTestId("wizard-mechanisms")).getByRole("checkbox", { name: "Pullback" }));
    fireEvent.click(screen.getByRole("button", { name: "3. Datasets, costs and review" }));
    const review = await screen.findByLabelText("Resolved configuration");
    expect(review).toHaveTextContent("Strategy Factory 2.2 · structured (techi-sf22-research/1, fitness techi-sf2-fitness/2)");
    expect(review).toHaveTextContent("Mechanism families");
    expect(review).toHaveTextContent("Trend following, Momentum, Mean reversion, Breakout, Volatility filtered");
    expect(review).not.toHaveTextContent("Mean reversion, Pullback");
    expect(review).toHaveTextContent("Direction policy");
    expect(review).toHaveTextContent("London and New York opening ranges");
  });
});

const population = (extra: Partial<CampaignPopulation> = {}): CampaignPopulation => ({
  format: "techi-sf2-evolution/1", mode: "local", phase: "screening", generation: 1, fitness: "techi-sf2-fitness/2",
  config: { population: 60, generations: 8, max_evaluations: 1000, max_hours: 6, finalists: 5, mutation_rate: 0.6, crossover_rate: 0.3, immigrants: 0.15, niche_cap: 0.25,
    batch_size: 100, min_trades: 40, patience: 3 },
  members: 40, feasible: 10, niches: {}, niche_count: 4,
  ledger: { format: "techi-sf2-ledger/1", counters: { generated: 80, screened: 40 } },
  history: [{ generation: 0, best_stress_net: 1, best_expectancy_r: 0.1, front_size: 3,
    draws: { operators: { crossover: 12, mutation: 20, reproduction: 7 }, refused: { identical_buy_sell_rules: 3, direction_policy: 5 } } }],
  ...extra,
});
function openDetail(pop: CampaignPopulation, extra: Record<string, unknown> = {}) {
  const c = {
    key: "rc-0060", version: 2, name: "SF22-LOCAL", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { research_mode: "local", templates: [TPL], objective: null }, development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null }, limits: { max_generated: 6, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0.01 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: null, generated: [], iterations: [], names: {},
    progress: { planned: 0, by_state: {}, problems: [] }, evaluations: {}, outcome: null, outcome_view: null, recoverable: 0, recovered_by: null, ai: [], stop: null,
    continued_by: null, population: pop, ...extra };
  mockApi(scenarios.loaded, {
    "research/campaigns": { campaigns: [{ key: "rc-0060", version: 2, name: "SF22-LOCAL", mode: "generate", status: "completed", strategies: 0, outcome: null, evaluation: null, recovery_of: null, created_at: "2026-12-12T00:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] }, limits_max: CONFIG.limits_max,
      trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [] },
    "research/campaigns/rc-0060": c,
  });
  renderApp("/research?campaign=rc-0060");
}

describe("SF2.2 population panel and outcome", () => {
  it("shows the badge, the recorded rules, the mechanisms, the classified families, the archive and the per-generation draws", async () => {
    openDetail(population({
      sf22: { schema: "techi-sf22-research/1", classifier: "techi-sf22-classifier/1", operators: "techi-sf22-operators/1: immigrant first", entry_conflict: "abstain", benchmark_financing: "techi-benchmark-financing/1" },
      mechanisms: { families: ["breakout", "momentum"], direction: "two_sided", session_ranges: true },
      classified_families: { breakout: 7, momentum: 3 },
      behaviour: { format: "b", duplicates: 4, groups: 2, no_trade: 1, representative: "r", archived: 6 },
    }));
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByText("Strategy Factory 2.2 · structured")).toBeInTheDocument();
    const sf = within(panel).getByTestId("population-sf22");
    expect(sf).toHaveTextContent("techi-sf22-classifier/1");
    expect(sf).toHaveTextContent("techi-sf22-operators/1");
    expect(sf).toHaveTextContent("simultaneous buy/sell signals: no entry");
    expect(sf).toHaveTextContent("techi-benchmark-financing/1");
    expect(within(panel).getByTestId("population-mechanisms")).toHaveTextContent("Mechanisms: Breakout, Momentum · direction: Two-sided (buy and sell rules) · London and New York opening ranges: on");
    expect(within(panel).getByTestId("population-classified")).toHaveTextContent("Momentum 3");
    expect(within(panel).getByTestId("population-classified")).toHaveTextContent("Breakout 7");
    expect(within(panel).getByTestId("population-archived")).toHaveTextContent("structurally different alternatives archived: 6");
    fireEvent.click(within(panel).getByText(/Generation history/));
    expect(within(panel).getByText(/reproduction \(parent survives\) 7/)).toBeInTheDocument();
    expect(within(panel).getByText(/identical buy and sell rules 3 · direction policy 5/)).toBeInTheDocument();
  });

  it("a campaign without SF2.2 fields renders as before (2.1 badge, no SF2.2 block, no draws columns)", async () => {
    openDetail(population({ history: [{ generation: 0, best_stress_net: 1, best_expectancy_r: 0.1, front_size: 3 }] }));
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByText("Strategy Factory 2.1 · edge-aware")).toBeInTheDocument();
    expect(within(panel).queryByText("Strategy Factory 2.2 · structured")).toBeNull();
    expect(within(panel).queryByTestId("population-sf22")).toBeNull();
    fireEvent.click(within(panel).getByText(/Generation history/));
    expect(within(panel).queryByText("Refused draws")).toBeNull();
  });

  it("a waiting campaign recorded with the SF2.2 schema is labelled 2.2 before its first generation", async () => {
    openDetail({ format: "techi-sf2-evolution/1", mode: "local", phase: "waiting" },
      { generation: { research_mode: "local", templates: [TPL], objective: null, evolution: { fitness: "techi-sf2-fitness/2", research_schema: "techi-sf22-research/1" } } });
    expect(within(await screen.findByTestId("population-panel")).getByText("Strategy Factory 2.2 · structured")).toBeInTheDocument();
  });

  it("separates the technical run from the financial qualification: a completed campaign with no candidate is not a success", async () => {
    openDetail(population(), {
      outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
      outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false,
        technical_failures: [], runs: 6, runs_with_evidence: 6, summary: "s" } });
    const box = await screen.findByTestId("outcome-separation");
    expect(within(box).getByTestId("outcome-technical")).toHaveTextContent("Technical run complete: 6 of 6 runs with evidence");
    expect(within(box).getByTestId("outcome-financial")).toHaveTextContent("Financially qualified: none (NO_QUALIFIED_CANDIDATE)");
  });

  it("an incomplete evaluation has no financial conclusion; candidates are exploratory", async () => {
    openDetail(population(), {
      outcome_view: { result: "INCOMPLETE", recorded_result: "INCOMPLETE", evaluation: "completed_with_technical_errors", derived_at_read: false,
        technical_failures: [], runs: 6, runs_with_evidence: 4, summary: "two failed" } });
    const box = await screen.findByTestId("outcome-separation");
    expect(within(box).getByTestId("outcome-technical")).toHaveTextContent("Technical run incomplete: 4 of 6 runs with evidence");
    expect(within(box).getByTestId("outcome-financial")).toHaveTextContent("Financially qualified: no conclusion (incomplete evaluation)");
  });

  it("candidates are reported as exploratory and not independently validated", async () => {
    openDetail(population(), {
      outcome: { result: "QUALIFIED", candidates: [{ strategy_version: V1, robustness: "passed", worst_expectancy_r: 0.1, worst_profit_factor: 1.2, cost_sensitivity: 0.1 }], rejected: [], incomplete: [] },
      outcome_view: { result: "QUALIFIED", recorded_result: "QUALIFIED", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 6, runs_with_evidence: 6, summary: "s" } });
    expect(await screen.findByTestId("outcome-financial")).toHaveTextContent("Financially qualified: 1 candidate(s), exploratory and not independently validated");
  });
});
