// SF2 (Strategy Factory 2.0): the wizard's research mode (AI | local | hybrid evolution) and the campaign detail's
// population panel. AI research keeps its body byte for byte (no research_mode key); local research sends no model,
// effort or hybrid optimization; hybrid evolution keeps the AI agent and budget and adds the evolution settings.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CampaignConfigView, CampaignInput, CampaignPopulation, CampaignValidation } from "../api/types";
import { directorProblems, evolutionProblems, ledgerRows, operatorActions } from "../pages/ResearchCampaigns";
import { autoAllocation } from "../pages/CampaignWizard";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const DEV = "d".repeat(64), MT5 = "m".repeat(64), TPL = "a".repeat(64), TPL2 = "c".repeat(64);
const CONFIG: CampaignConfigView = {
  preset: null,
  defaults: { development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: MT5 }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] },
  generation: { available: true, reason: "ok",
    models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 5, output_per_mtok: 25, default: true,
      effort_levels: ["low", "medium", "high"], default_effort: "high", max_output_tokens: 64000 }],
    templates: [
      { template: TPL, strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "b".repeat(64) },
      { template: TPL2, strategy_id: "SF-XAU-M15-REV-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "e".repeat(64) },
    ] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  styles: null, statuses: [], actions: [],
  lifecycle_policy: { default_automatic: true } as CampaignConfigView["lifecycle_policy"],
};
const VALID: CampaignValidation = {
  format: "techi-campaign-validation/1", valid: true, problems: [], checks: [], capacity: null, records: false,
  suggestions: { robustness: null, allocation: null }, evaluation: null, effective_allocation: null,
};

function validations(calls: Array<{ method: string; url: string; body: unknown }>): CampaignInput[] {
  return calls.filter((c) => c.method === "POST" && c.url.startsWith("/api/v1/research/campaigns/validate")).map((c) => c.body as CampaignInput);
}

async function openWizard() {
  const api = mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG, "research/campaigns/validate": VALID });
  renderApp("/research/new");
  fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "sf2-1" } });
  return api;
}

describe("SF2 wizard: research mode", () => {
  it("AI research keeps the earlier body: no research_mode and no evolution key", async () => {
    const { calls } = await openWizard();
    await waitFor(() => expect(validations(calls).length).toBeGreaterThan(0));
    const last = validations(calls).at(-1)!;
    expect(last.generation).not.toHaveProperty("research_mode");
    expect(last.generation).not.toHaveProperty("evolution");
    expect(last.generation?.model).toBe("claude-opus-5-5");
    expect(last.generation?.templates).toEqual([TPL, TPL2]); // AI research keeps every matching template
  });

  it("local research sends research_mode local with the evolution fields, ONE template and no model / effort / hybrid", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    expect(screen.getByText(/Exploratory screening on 2024 data; at most ten finalists get one look at 2025/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Population size"), { target: { value: "120" } });
    fireEvent.change(screen.getByLabelText("Template (exactly one)"), { target: { value: TPL2 } });
    await waitFor(() => {
      const last = validations(calls).at(-1)!;
      expect(last.generation?.research_mode).toBe("local");
      // SF2.2: new evolution campaigns default to the structured research schema (fitness /2 + every mechanism family)
      expect(last.generation?.evolution).toEqual({ population: 120, generations: 8, max_evaluations: 1000, max_hours: 6, finalists: 5,
        fitness: "techi-sf2-fitness/2", research_schema: "techi-sf22-research/1",
        mechanisms: { families: ["trend_following", "momentum", "mean_reversion", "pullback", "breakout", "volatility_filtered"], direction: "any", session_ranges: true } });
      expect(last.generation?.templates).toEqual([TPL2]);
    });
    const last = validations(calls).at(-1)!;
    expect(last.generation).not.toHaveProperty("model");
    expect(last.generation).not.toHaveProperty("effort");
    expect(last.generation).not.toHaveProperty("hybrid");
    expect(last.limits.max_ai_usd).toBe(0); // MI-W1: Local research has no AI budget (never 0.01)
    expect(last.limits.max_iterations).toBe(0);
    // MI-W5: no AI allocation field is sent for Local research (a hidden value can never refuse it)
    expect(last.limits).not.toHaveProperty("initial_generated");
    expect(last.limits).not.toHaveProperty("max_variants_per_round");
    expect(last.limits).not.toHaveProperty("max_optimization_variants");
    // step 2: no AI agent and no AI budget input, the explanation instead
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    expect(screen.getByText("Local algorithmic research makes no AI request")).toBeInTheDocument();
    expect(screen.queryByLabelText("Maximum AI budget (USD)")).toBeNull();
    expect(screen.queryByLabelText("AI model")).toBeNull();
  });

  it("an advanced setting is sent only once the operator changes it (collapsed section)", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    const advanced = screen.getByText("Advanced evolution settings").closest("details")!;
    expect(advanced).not.toHaveAttribute("open");
    fireEvent.change(within(advanced).getByLabelText("Niche cap"), { target: { value: "0.3" } });
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toMatchObject({ niche_cap: 0.3, population: 60 }));
    expect(validations(calls).at(-1)!.generation?.evolution).not.toHaveProperty("mutation_rate");
  });

  it("hybrid evolution sends the AI agent, its budget and the evolution settings", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Hybrid Evolution" }));
    fireEvent.change(screen.getByLabelText("Generation limit"), { target: { value: "12" } });
    await waitFor(() => {
      const last = validations(calls).at(-1)!;
      expect(last.generation?.research_mode).toBe("hybrid_evolution");
      expect(last.generation?.evolution).toMatchObject({ generations: 12 });
    });
    const last = validations(calls).at(-1)!;
    expect(last.generation?.model).toBe("claude-opus-5-5");
    expect(last.generation?.templates).toEqual([TPL]);
    expect(last.generation).not.toHaveProperty("hybrid");
    expect(last.limits.max_ai_usd).toBe(5);
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    expect(screen.getByLabelText("Maximum AI budget (USD)")).toBeInTheDocument();
  });

  it("out-of-bound settings are refused on the client with the bound, and nothing is checked with them", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.research_mode).toBe("local"));
    const before = validations(calls).length;
    fireEvent.change(screen.getByLabelText("Population size"), { target: { value: "5" } });
    expect(await screen.findByTestId("wizard-evolution-problems")).toHaveTextContent("Population size: an integer from 10 to 400");
    await new Promise((r) => setTimeout(r, 600));
    expect(validations(calls).filter((b) => b.generation?.evolution?.population === 5)).toHaveLength(0);
    expect(validations(calls).length).toBe(before);
    expect(evolutionProblems({ mutation_rate: 0.8, crossover_rate: 0.3 })).toEqual(["Mutation rate + crossover rate: at most 1"]);
    expect(evolutionProblems({ finalists: 11, niche_cap: 0.05 })).toEqual(["Finalists: an integer from 1 to 10", "Niche cap: a number from 0.1 to 0.5"]);
    expect(evolutionProblems({ population: 60.5 })).toEqual(["Population size: an integer from 10 to 400"]);
  });
});

const V1 = "1".repeat(64), V2 = "2".repeat(64), REG = "9".repeat(64);
const POPULATION: CampaignPopulation = {
  format: "techi-sf2-evolution/1", mode: "local", phase: "complete", generation: 3,
  config: { population: 60, generations: 8, max_evaluations: 1000, max_hours: 6, finalists: 5, mutation_rate: 0.6, crossover_rate: 0.3,
    immigrants: 0.15, niche_cap: 0.25, batch_size: 100, min_trades: 40, patience: 3 },
  partition: { dataset: DEV, search: { start: "2024-01-01T00:00:00Z", end: "2025-01-01T00:00:00Z" },
    selection: { start: "2025-01-01T00:00:00Z", end: "2025-12-31T00:00:00Z" }, rule: "OD-SF2-03" },
  pending_jobs: 0, members: 212, feasible: 37, niches: { "breakout|atr": 40, "pullback|time": 22 }, niche_count: 9,
  history: [{ generation: 0, best_stress_net: 120.5, best_expectancy_r: 0.08, front_size: 4 }],
  ledger: { format: "techi-sf2-ledger/1", counters: { generated: 260, invalid: 12, duplicate: 36, screened: 212, screen_errors: 1, selection_evaluated: 2,
    finalists: 2, formally_evaluated: 0, formally_qualified: 0, ai_generated: 0, mutations: 120, crossovers: 60, immigrants: 20, parameter_variants: 0 } },
  burden: 213,
  finalists: { frozen_sha256: "f".repeat(64), at: "2026-12-12T10:00:00Z", members: [
    { id: "m1".padEnd(64, "0"), version_id: V1, niche: "breakout|atr", origin: "mutation", front: 0, objectives: { stress_net: 812.25, expectancy_r: 0.21 } },
    { id: "m2".padEnd(64, "0"), version_id: V2, niche: "pullback|time", origin: "crossover", front: 0, objectives: { stress_net: 401.5, expectancy_r: 0.12 } },
  ] },
  selection: { looks: [
    { id: "m1".padEnd(64, "0"), version_id: V1, status: "ok", selected: true, stress: { trades: 44, net: 310.4, expectancy_r: 0.18, profit_factor: 1.35, max_drawdown: 120.2 } },
    { id: "m2".padEnd(64, "0"), version_id: V2, status: "ok", selected: false, stress: { trades: 12, net: -40.1, expectancy_r: -0.05, profit_factor: 0.8, max_drawdown: 90 } },
  ], selected: 1, registered: [REG], floor: 13, at: "2026-12-12T11:00:00Z", job: "job-1" },
  stop: { reason: "stagnation", at: "2026-12-12T10:00:00Z", generation: 3 },
  outcome: { result: "finalists_registered", registered: 1 },
  selection_rule: "techi-sf2-selection-rule/1",
};

function campaign(population?: CampaignPopulation, extra: Record<string, unknown> = {}) {
  return {
    key: "rc-0050", version: 2, name: "SF2-LOCAL", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { research_mode: population ? "local" : undefined, templates: [TPL], objective: null, ...(population ? {} : { model: "m" }) },
    development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 6, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0.01 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: null,
    generated: population ? [{ version: REG, parent: null, hypothesis: null, cost_usd: 0, origin: "local_evolution" }] : [], iterations: [],
    names: { [REG]: { strategy_id: "SF-EVO-RC0050-M10000", version: "1" } }, progress: { planned: 0, by_state: {}, problems: [] },
    evaluations: {}, outcome: null, outcome_view: null, recoverable: 0, recovered_by: null, ai: [], stop: null, continued_by: null,
    ...(population ? { population } : {}),
    ...extra,
  };
}

function openDetail(population?: CampaignPopulation, extra: Record<string, unknown> = {}) {
  mockApi(scenarios.loaded, {
    "research/campaigns": {
      campaigns: [{ key: "rc-0050", version: 2, name: "SF2-LOCAL", mode: "generate", status: "completed", strategies: 0, outcome: null, evaluation: null, recovery_of: null, created_at: "2026-12-12T00:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
      limits_max: CONFIG.limits_max, trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" },
      exploratory_label: "x", statuses: [], actions: [],
    },
    "research/campaigns/rc-0050": campaign(population, extra),
  });
  renderApp("/research?campaign=rc-0050");
}

describe("SF2 campaign detail: population panel", () => {
  it("renders the phase, generation and screening progress, the ledger, the finalists and the selection look", async () => {
    openDetail(POPULATION);
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByText("Complete")).toBeInTheDocument();
    expect(within(panel).getByText("4 / 8")).toBeInTheDocument(); // generation 3 (0-based) of 8
    expect(within(panel).getByText("213 / 1000")).toBeInTheDocument(); // screened + errors of max evaluations
    expect(within(panel).getByText(/breakout\|atr \(40\)/)).toBeInTheDocument();
    expect(within(panel).getByText("The first front did not improve for the configured patience (stagnation).", { exact: false })).toBeInTheDocument();
    expect(within(panel).getByText(/Selected finalists were registered as strategy versions/)).toBeInTheDocument();
    expect(within(panel).getByTestId("population-formal")).toHaveTextContent("1 selected finalist(s) continue in the existing formal evaluation");
    expect(within(panel).getByTestId("population-formal")).toHaveTextContent("SF-EVO-RC0050-M10000 v1");
    // ledger (trial accounting) and the selection burden
    expect(within(panel).getByText(/selection burden 213/)).toBeInTheDocument();
    expect(within(panel).getByText("Candidates generated")).toBeInTheDocument();
    expect(within(panel).getByText("260")).toBeInTheDocument();
    // finalists: origin and front; the selection look: selected / not selected with stress metrics
    expect(within(panel).getByText("mutation")).toBeInTheDocument();
    expect(within(panel).getByText("812.25")).toBeInTheDocument();
    expect(within(panel).getByText("selected")).toBeInTheDocument();
    expect(within(panel).getByText("not selected")).toBeInTheDocument();
    expect(within(panel).getByText("310.40")).toBeInTheDocument();
    expect(within(panel).getByText("2024-01-01 → 2025-01-01")).toBeInTheDocument();
    // the registered version is labelled as a local evolution version
    const detail = screen.getByTestId("campaign-detail");
    expect(within(detail).getAllByText(/Local evolution/).length).toBeGreaterThan(0);
    expect(within(detail).getByText("none (local algorithmic research makes no AI request)")).toBeInTheDocument();
  });

  it("a waiting campaign shows only the phase", async () => {
    openDetail({ format: "techi-sf2-evolution/1", mode: "hybrid_evolution", phase: "waiting" });
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByText("Waiting for the first generation")).toBeInTheDocument();
    expect(within(panel).queryByText("Selection look (one look, recorded)", { exact: false })).toBeNull();
  });

  it("an AI research campaign (no population key) has no population panel", async () => {
    openDetail();
    await screen.findByTestId("campaign-detail");
    expect(screen.queryByTestId("population-panel")).toBeNull();
  });
});

describe("SF2 closure: research director, learning-guided mutation, validation availability", () => {
  it("the director and learning are off by default; enabling them sends exactly the chosen settings", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Hybrid Evolution" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.research_mode).toBe("hybrid_evolution"));
    let evo = validations(calls).at(-1)!.generation?.evolution;
    expect(evo).not.toHaveProperty("director");
    expect(evo).not.toHaveProperty("learning");
    expect(screen.queryByTestId("wizard-learning-warning")).toBeNull();
    expect(screen.queryByTestId("wizard-learning")).toBeNull(); // SF2.2 refuses whole-span learning: no such control
    fireEvent.click(screen.getByRole("radio", { name: "Strategy Factory 2.1 · edge-aware" })); // the earlier engine keeps it
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).not.toHaveProperty("research_schema"));
    const director = screen.getByTestId("wizard-director");
    fireEvent.click(within(director).getByRole("checkbox"));
    fireEvent.change(within(director).getByLabelText("AI director rounds"), { target: { value: "1" } });
    fireEvent.change(within(director).getByLabelText("Candidates per AI round"), { target: { value: "4" } });
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toMatchObject({ director: { every: 2, ai_rounds: 1, candidates: 4 } }));
    fireEvent.click(within(screen.getByTestId("wizard-learning")).getByRole("checkbox"));
    expect(screen.getByTestId("wizard-learning-warning")).toHaveTextContent("including 2025");
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toMatchObject({ learning: true }));
    evo = validations(calls).at(-1)!.generation?.evolution;
    expect(evo?.director?.ai_rounds).toBe(1);
  });

  it("SF2.1: the edge-aware fitness is the default, 2.0 can be chosen, and search-window learning needs 2.1", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toMatchObject({ fitness: "techi-sf2-fitness/2" }));
    expect(screen.getByTestId("wizard-fitness-notice")).toHaveTextContent("G1-G5, the official benchmark and the DSR are unchanged");
    fireEvent.click(screen.getByTestId("wizard-search-learning"));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toMatchObject({ learning: "search_window" }));
    fireEvent.click(screen.getByRole("radio", { name: "Strategy Factory 2.0 (previous objectives)" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).not.toHaveProperty("fitness"));
    const evo = validations(calls).at(-1)!.generation?.evolution;
    expect(evo).not.toHaveProperty("learning"); // search-window learning is dropped with 2.0
    expect(screen.queryByTestId("wizard-search-learning")).toBeNull();
  });

  it("local research never sends AI director rounds", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    const director = screen.getByTestId("wizard-director");
    fireEvent.click(within(director).getByRole("checkbox"));
    expect(within(director).getByLabelText("AI director rounds")).toBeDisabled();
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution).toMatchObject({ director: { every: 2, ai_rounds: 0, candidates: 6 } }));
    expect(directorProblems({ every: 2, ai_rounds: 1, candidates: 6 }, "local")).toEqual([
      "AI director rounds need hybrid evolution: local algorithmic research makes no AI request"]);
    expect(directorProblems({ every: 0, ai_rounds: 5, candidates: 6 }, "hybrid_evolution")).toHaveLength(2);
  });

  it("the campaign list shows that no independent validation is available", async () => {
    mockApi(scenarios.loaded, {
      "research/campaigns": {
        campaigns: [], preset: null, generation: { available: true, reason: "ok", models: [], templates: [] },
        limits_max: CONFIG.limits_max, trial_accounting: { n_raw: 662, n_sel: 258, binding: "N_sel", format: "techi-trial-accounting/2" },
        validation: { available: false, validation_spans: [], reserved_spans: ["xauusd-histdata-v-candidate"], notice: "x" },
        exploratory_label: "x", statuses: [], actions: [],
      },
    });
    renderApp("/research?view=campaigns");
    expect(await screen.findByText("Independent validation")).toBeInTheDocument();
    expect(screen.getByText("research results cannot be validated or promoted")).toBeInTheDocument();
    expect(screen.getByText("258")).toBeInTheDocument();
  });

  it("the population panel reports director rounds and the learning exposure", async () => {
    openDetail({ ...POPULATION,
      director: { format: "techi-sf2-direction/1", weights: null, rounds: [
        { round: 1, after_generation: 1, ai: "queued", request: "r1", seeded: 2, directions: [{ family: "mean_reversion", reason: "untried", members: 0 }] }] },
      learning: { format: "techi-sf2-learning/1", status: "applied", memory_id: "m".repeat(64), family_weights: { breakout: 0.5 } } });
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByTestId("population-director")).toHaveTextContent("1 round(s), 1 with an AI request");
    expect(within(panel).getByTestId("population-director")).toHaveTextContent("mean_reversion");
    expect(within(panel).getByTestId("population-learning")).toHaveTextContent("including 2025");
  });
});

describe("SF2 closure: ledger origin reconciliation", () => {
  it("shows the initial random draws as generated minus the other origins (rc-0040: 1095 = 626 + 245 + 152 + 15 + 57)", () => {
    const rows = ledgerRows({ generated: 1095, mutations: 626, crossovers: 245, immigrants: 152, ai_generated: 15, invalid: 142, duplicate: 53, screened: 900 });
    const random = rows.find((r) => r.k === "random_initial");
    expect(random?.value).toBe(57);
    expect(rows.find((r) => r.k === "ai_generated")?.label).toBe("AI candidates (seeds and director)");
    expect(ledgerRows({ generated: 10, mutations: 20 }).find((r) => r.k === "random_initial")?.value).toBe(0);
  });
});



describe("SF2.1 follow-up: fitness label, Local allocation, lifecycle none, finalist rule and behaviour", () => {
  it("the wizard's evolution notice names the SELECTED engine: 2.2 by default, 2.1 or 2.0 only when chosen", async () => {
    await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    const evo = screen.getByTestId("wizard-evolution");
    expect(within(evo).getByText("Strategy Factory 2.2 · structured")).toBeInTheDocument(); // SF2.2 is the default of a new campaign
    fireEvent.click(screen.getByRole("radio", { name: "Strategy Factory 2.1 · edge-aware" }));
    expect(within(evo).queryByText("Strategy Factory 2.2 · structured")).toBeNull();
    expect(within(evo).getAllByText("Strategy Factory 2.1 · edge-aware")).toHaveLength(2); // the banner and the engine's radio label
    expect(within(evo).queryByText("Strategy Factory 2.0")).toBeNull(); // the earlier banner said 2.0 whatever was selected
    fireEvent.click(screen.getByRole("radio", { name: "Strategy Factory 2.0 (previous objectives)" }));
    expect(within(evo).getByText("Strategy Factory 2.0")).toBeInTheDocument();
    expect(within(evo).getAllByText("Strategy Factory 2.1 · edge-aware")).toHaveLength(1); // only the radio label remains
  });

  it("the population badge shows 2.1 for a recorded fitness /2", async () => {
    openDetail({ ...POPULATION, fitness: "techi-sf2-fitness/2" });
    expect(await within(await screen.findByTestId("population-panel")).findByText("Strategy Factory 2.1 · edge-aware")).toBeInTheDocument();
  });

  it("a waiting 2.1 campaign (no fitness reported yet) is not labelled 2.0; an older campaign stays 2.0", async () => {
    const waiting: CampaignPopulation = { format: "techi-sf2-evolution/1", mode: "local", phase: "waiting" };
    openDetail(waiting, { generation: { research_mode: "local", templates: [TPL], objective: null, evolution: { fitness: "techi-sf2-fitness/2" } } });
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByText("Strategy Factory 2.1 · edge-aware")).toBeInTheDocument();
    expect(within(panel).queryByText("Strategy Factory 2.0")).toBeNull();
  });

  it("an earlier campaign (fitness /1 or absent) keeps the 2.0 label", async () => {
    openDetail({ ...POPULATION, fitness: "techi-sf2-fitness/1" });
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByText("Strategy Factory 2.0")).toBeInTheDocument();
    expect(within(panel).queryByText("Strategy Factory 2.1 · edge-aware")).toBeNull();
  });

  it("Local mode: the wizard preview has no AI versions and matches the backend allocation (RC-0043: 10 versions, 5 finalists)", async () => {
    // campaigns.allocation(limits, "generate", local generation) of RC-0043
    expect(autoAllocation(10, 0, false, 16, 20, 5, 0, true, 5).preview).toEqual({ total: 10, initial: 0, reserved_for_improvement: 0, rounds: 0,
      per_round: 1, finalists: 5, finalists_requested: 5, unallocated: 5 });
    // MI-W4: five requested finalists never get fewer versions: the size is raised as the server's auto_allocation does
    // (Local: no initial slot, rounds + finalists), never "5 requested, 4 versions at most"
    expect(autoAllocation(3, 0, false, 16, 20, 5, 0, true, 5)).toMatchObject({ max_generated: 5, raised: true });
    expect(autoAllocation(4, 0, false, 16, 20, 5, 0, true, 5).preview).toMatchObject({ total: 5, finalists: 5, finalists_requested: 5, unallocated: 0 });
    // hybrid evolution (AI seeds + finalists): initial = total - rounds - finalists, the reserve = the rounds
    expect(autoAllocation(10, 2, false, 16, 20, 5, 5, false, 5).preview).toMatchObject({ total: 10, initial: 3, reserved_for_improvement: 2, rounds: 2, finalists: 5, unallocated: 0 });
    // AI research: no finalist fields (the earlier report)
    expect(autoAllocation(6, 2, false).preview).toEqual({ total: 6, initial: 4, reserved_for_improvement: 2, rounds: 2, per_round: 1 });
    await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    fireEvent.change(screen.getByLabelText("Maximum strategy versions"), { target: { value: "10" } });
    const text = screen.getByTestId("wizard-allocation");
    expect(text).toHaveTextContent("5 evolution finalists · 5 unallocated · 10 versions at most (no AI versions: local research makes no AI request)");
    expect(text).not.toHaveTextContent("initial");
    // hybrid evolution and AI keep their wording
    fireEvent.click(screen.getByRole("button", { name: "1. Objective and market" }));
    fireEvent.click(screen.getByRole("radio", { name: "Hybrid Evolution" }));
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    expect(screen.getByTestId("wizard-allocation")).toHaveTextContent(/initial · 2 improvement rounds × 1 · 0 for Python exploration · 10 versions at most · 5 evolution finalists/);
  });

  it("Local mode: the campaign detail shows the evolution finalists, not AI versions (RC-0043 allocation)", async () => {
    const ea = { format: "techi-effective-allocation/1", mode: "ai_only", backtests_per_version: 2, development_backtests_per_version: 2, robustness_enabled: false,
      initial_versions: 0, finalist_versions: 5, ai_rounds: 0, ai_versions_per_round: 1, ai_improvement_versions: 0, python_variants_first_opportunity: 0,
      python_room_limited_by: null, existing_backtests: 0, first_opportunity_planned_backtests: 0, first_opportunity: null, development_backtests: 10,
      robustness_backtests: 0, reserved_backtests: 0, max_backtests: 24, min_max_backtests: 10, default_max_backtests: 20, rule: "r" };
    openDetail(POPULATION, { allocation: { total: 10, initial: 0, reserved_for_improvement: 0, rounds: 0, per_round: 1, rounds_guaranteed: 0, rounds_possible: 0,
      finalists: 5, finalists_requested: 5, unallocated: 5 }, effective_allocation: ea });
    const detail = await screen.findByTestId("campaign-detail");
    expect(within(detail).getByText("10 versions · Evolution finalists: 5 · 5 unallocated")).toBeInTheDocument();
    expect(within(detail).queryByText(/0 initial/)).toBeNull();
    const workflow = within(detail).getByTestId("research-workflow");
    expect(within(workflow).getByText("1 / 5")).toBeInTheDocument(); // the one registered local-evolution version of the 5 allocated
    expect(within(workflow).queryByText("AI versions (used / allocated)")).toBeNull();
    const panel = within(detail).getByTestId("effective-allocation");
    expect(within(panel).getByText("Evolution finalists")).toBeInTheDocument();
    expect(within(panel).queryByText("Initial AI versions")).toBeNull();
    expect(within(panel).queryByText("AI improvement versions")).toBeNull();
  });

  const NONE = "no strategy version was evaluated: nothing can be continued; a new campaign is needed";
  const noneView = { format: "techi-lifecycle-policy/1", automatic: true, recorded: true, inherited_from: null, events: [],
    steps: [{ id: "continuation", automation: "gate", gate: "operator_ai_budget" }], next: { kind: "none", step: null, gate: null, detail: NONE } };

  it("lifecycle next = none: the detail text is shown and no Continue Research call to action or recommendation remains", async () => {
    openDetail(undefined, { generation: { templates: [TPL], objective: null, model: "m" }, lifecycle_view: noneView,
      next_action: { action: "continuation", step: "continuation", gate: "operator_ai_budget", kind: "gate", detail: null, reauth: true, method: "POST",
        path: "x", performed_by: "operator", blocked: null, params: {} } });
    const detail = await screen.findByTestId("campaign-detail");
    expect(within(detail).getByTestId("workflow-next")).toHaveTextContent(`nothing further: ${NONE}`);
    expect(within(detail).queryByTestId("campaign-next-action")).toBeNull();
    expect(within(detail).queryAllByText("Continue Research")).toHaveLength(0);
    expect(within(detail).getByTestId("workflow-next")).not.toHaveTextContent("Continue Research");
    const c = campaign(undefined, { generation: { templates: [TPL], model: "m" } }) as never;
    expect(operatorActions(c, (x) => x).map((a) => a.id)).toContain("continue"); // without the lifecycle verdict the earlier rule applies
    expect(operatorActions({ ...(c as object), lifecycle_view: noneView } as never, (x) => x).map((a) => a.id)).not.toContain("continue");
  });

  it("the finalist rule, the behavioural duplicates and the no_eligible_finalist outcome render; absent fields render as before", async () => {
    openDetail({ ...POPULATION, outcome: { result: "no_eligible_finalist", ineligible: 7 },
      finalist_rule: "techi-sf21-finalist-rule/1: search-window combined-stress net > 0, stress expectancy_r > 0, worst confirmation edge_z > 0 (level 3), feasible",
      behaviour: { format: "techi-sf21-behaviour/1", duplicates: 14, groups: 5, no_trade: 3, representative: "x" } });
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).getByTestId("population-behaviour")).toHaveTextContent("Behavioural duplicates: 14 (in 5 groups), no-trade: 3");
    expect(within(panel).getByText(/techi-sf21-finalist-rule\/1: search-window combined-stress net > 0/)).toBeInTheDocument();
    expect(within(panel).getByText("Finalist rule")).toBeInTheDocument();
    expect(within(panel).getByText(/No screened candidate passed the finalist eligibility rule; there are no finalists\./)).toHaveTextContent("Ineligible candidates: 7");
  });

  it("existing campaigns (no finalist_rule / behaviour) render exactly as before", async () => {
    openDetail(POPULATION);
    const panel = await screen.findByTestId("population-panel");
    expect(within(panel).queryByTestId("population-behaviour")).toBeNull();
    expect(within(panel).queryByText("Finalist rule")).toBeNull();
    expect(within(panel).getByText("Selection rule")).toBeInTheDocument();
  });
});
