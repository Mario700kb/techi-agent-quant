// MI wizard (rc-0044 / rc-0045 review): Local research has no AI budget and no AI continuation by default; the wizard's
// allocation never gives five requested finalists fewer versions and shows the server's allocation; hidden AI allocation
// fields never block Local research; the optional Market Intelligence level of SF2.2 comes from the server; completion
// is technical and kept apart from the financial qualification.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CampaignConfigView, CampaignInput, CampaignValidation, MarketIntelligenceView } from "../api/types";
import { autoAllocation } from "../pages/CampaignWizard";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const DEV = "d".repeat(64), MT5 = "m".repeat(64), TPL = "a".repeat(64);
const MI: MarketIntelligenceView = { format: "techi-market-intelligence/1", options: [
  { id: "price_only", available: true, reason: null, feature_sets: [] },
  { id: "price_regimes", available: true, reason: null, feature_sets: ["techi-features-regime/1"] },
  { id: "price_regimes_external", available: false, reason: "no external feature set has passed acceptance", feature_sets: [] }],
  feature_sets: [{ id: "techi-features-regime/1", status: "stale", description: "volatility and trend regimes", provenance: "M5 bars",
    coverage: "2024-01-01 .. 2025-01-01", warnings: ["coverage ends before the selection window"] }] };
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
  market_intelligence: MI,
};
const VALID: CampaignValidation = {
  format: "techi-campaign-validation/1", valid: true, problems: [], checks: [], capacity: null, records: false,
  suggestions: { robustness: null, allocation: null }, evaluation: null, effective_allocation: null,
};
const validations = (calls: Array<{ method: string; url: string; body: unknown }>): CampaignInput[] =>
  calls.filter((c) => c.method === "POST" && c.url.startsWith("/api/v1/research/campaigns/validate")).map((c) => c.body as CampaignInput);

async function openWizard(validation: CampaignValidation = VALID, config: CampaignConfigView = CONFIG) {
  const api = mockApi(scenarios.loaded, { "research/campaigns/config": config, "research/campaigns/validate": validation });
  renderApp("/research/new");
  fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "mi" } });
  return api;
}

describe("MI wizard: Local research budget and allocation", () => {
  it("five requested finalists never get four versions: the size is raised as the server does", async () => {
    // campaign_wizard.auto_allocation(4, 0, generation local finalists 5): Local reserves no initial slot, need = 0 + 0 + 5
    expect(autoAllocation(4, 0, false, 16, 20, 5, 0, true, 5)).toMatchObject({ max_generated: 5, raised: true,
      preview: { total: 5, finalists: 5, finalists_requested: 5, unallocated: 0 } });
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    fireEvent.change(screen.getByLabelText("Maximum strategy versions"), { target: { value: "4" } });
    expect(screen.getByTestId("wizard-allocation")).toHaveTextContent("5 evolution finalists · 0 unallocated · 5 versions at most");
    expect(screen.getByTestId("wizard-allocation")).toHaveTextContent("maximum versions raised to fit the rounds and the requested finalists");
    await waitFor(() => {
      const last = validations(calls).at(-1)!;
      expect(last.generation?.research_mode).toBe("local");
      expect(last.limits.max_generated).toBe(5);
      expect(last.limits.max_ai_usd).toBe(0);
      expect(last.limits).not.toHaveProperty("initial_generated");
    });
  });

  it("manual allocation in Local mode has no hidden initial-strategy field and never sends one", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Automatic allocation (always valid for the chosen mode)" }));
    fireEvent.change(screen.getByLabelText("Initial strategies"), { target: { value: "19" } }); // an AI-mode value
    fireEvent.click(screen.getByRole("button", { name: "1. Objective and market" }));
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    expect(screen.queryByLabelText("Initial strategies")).toBeNull();
    await waitFor(() => {
      const last = validations(calls).at(-1)!;
      expect(last.generation?.research_mode).toBe("local");
      expect(last.limits).not.toHaveProperty("initial_generated");
      expect(last.limits).not.toHaveProperty("max_variants_per_round");
    });
    expect(screen.queryByText(/initial strategies: 1\.\./)).toBeNull();
  });

  it("the allocation shown is the server's for exactly the body sent, and its suggestion is what is sent", async () => {
    const server: CampaignValidation = { ...VALID,
      capacity: { total: 7, initial: 4, reserved_for_improvement: 3, rounds: 2, per_round: 1, rounds_guaranteed: 2, rounds_possible: 2 },
      suggestions: { robustness: null, allocation: { limits: { max_generated: 7, max_iterations: 2, initial_generated: 4, max_variants_per_round: 1 },
        python_exploration: null, valid: true, notes: [] } } };
    const { calls } = await openWizard(server);
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    await waitFor(() => expect(validations(calls).at(-1)!.limits).toMatchObject({ max_generated: 7, initial_generated: 4 }));
    expect(screen.getByTestId("wizard-allocation")).toHaveTextContent("4 initial · 3 reserved for improvement · 2 improvement rounds · 1 per round · 7 versions at most");
  });
});

describe("MI wizard: Market Intelligence (SF2.2)", () => {
  it("offers the server's levels, disables an unavailable one with its reason and sends information only when not price_only", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    const box = await screen.findByTestId("wizard-market-intelligence");
    expect(within(box).getByRole("radio", { name: "Price only" })).toBeChecked();
    expect(within(box).getByRole("radio", { name: "Price, regimes and external data" })).toBeDisabled();
    expect(within(box).getByTestId("information-unavailable-price_regimes_external")).toHaveTextContent("no external feature set has passed acceptance");
    const sets = within(box).getByTestId("wizard-feature-sets");
    expect(sets).toHaveTextContent("techi-features-regime/1");
    expect(sets).toHaveTextContent("stale");
    expect(sets).toHaveTextContent("coverage: 2024-01-01 .. 2025-01-01");
    expect(sets).toHaveTextContent("coverage ends before the selection window");
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.research_mode).toBe("local"));
    expect(validations(calls).at(-1)!.generation?.evolution).not.toHaveProperty("information"); // price_only: the earlier body
    fireEvent.click(within(box).getByRole("radio", { name: "Price and market regimes" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution?.information).toBe("price_regimes"));
  });

  it("sends the common eligibility floor only when set (MI-02), the same field in every arm", async () => {
    const { calls } = await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    await screen.findByTestId("wizard-market-intelligence");
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.research_mode).toBe("local"));
    expect(validations(calls).at(-1)!.generation?.evolution).not.toHaveProperty("eligibility_floor");
    fireEvent.change(screen.getByTestId("wizard-eligibility-floor"), { target: { value: "780" } });
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.evolution?.eligibility_floor).toBe(780));
  });

  it("an older server without the view shows no section and never sends information; AI research has none", async () => {
    const { market_intelligence: _mi, ...older } = CONFIG;
    const { calls } = await openWizard(VALID, older);
    expect(screen.queryByTestId("wizard-market-intelligence")).toBeNull(); // AI research
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    await waitFor(() => expect(validations(calls).at(-1)!.generation?.research_mode).toBe("local"));
    expect(screen.queryByTestId("wizard-market-intelligence")).toBeNull();
    expect(validations(calls).at(-1)!.generation?.evolution).not.toHaveProperty("information");
  });

  it("describes Strategy Factory 2.2 and Local mode as they are (structured families, search-window learning or off, no AI request)", async () => {
    await openWizard();
    fireEvent.click(screen.getByRole("radio", { name: "Local Algorithmic Research" }));
    expect(screen.getByTestId("wizard-sf22-notice")).toHaveTextContent("structured mechanism families");
    expect(screen.getByTestId("wizard-sf22-notice")).toHaveTextContent("learning uses the 2024 search window only, or is off");
    expect(screen.getByText("Local algorithmic research makes no AI request (0 USD).")).toBeInTheDocument();
  });
});

const LOCAL_REVIEW = "local research makes no AI request and has no AI continuation: review the results; any new campaign is the operator's decision";

function openDetail(extra: Record<string, unknown> = {}) {
  const c = {
    key: "rc-0044", version: 3, name: "Local SF2.2", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { research_mode: "local", templates: [TPL], objective: null }, development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress", "spread_stress"] },
    robustness: { enabled: true, dataset: MT5 }, limits: { max_generated: 6, max_iterations: 0, max_backtests: 40, max_duration_hours: 72, max_ai_usd: 0.01 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: null, generated: [], iterations: [], names: {},
    progress: { planned: 6, by_state: { succeeded: 6 }, problems: [] }, evaluations: {}, recoverable: 0, recovered_by: null, ai: [], stop: null, continued_by: null,
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false,
      technical_failures: [], runs: 6, runs_with_evidence: 6, summary: "s" },
    budget: { max_ai_usd: 0, spent_usd: 0, remaining_usd: 0, ceiling_usd: 25, unconfirmed_usd: 0, next_call: null, applicable: false, recorded_max_ai_usd: 0.01 },
    effective_allocation: { format: "techi-effective-allocation/1", mode: "local", research_mode: "local", python_exploration: false, uses_ai: false, max_ai_usd: 0,
      backtests_per_version: 6, development_backtests_per_version: 3, robustness_enabled: true, initial_versions: 0, finalist_versions: 5, ai_rounds: 0,
      ai_versions_per_round: 1, ai_improvement_versions: 0, python_variants_first_opportunity: 0, python_room_limited_by: null, existing_backtests: 0,
      first_opportunity_planned_backtests: 15, first_opportunity: null, development_backtests: 15, robustness_backtests: 15, reserved_backtests: 0,
      max_backtests: 40, min_max_backtests: 15, default_max_backtests: 36, rule: "r" },
    lifecycle_view: { format: "techi-lifecycle-policy/1", automatic: true, recorded: true, inherited_from: null, events: [],
      steps: [{ id: "continuation", automation: "gate", gate: "operator_ai_budget" }], next: { kind: "none", step: null, gate: null, detail: LOCAL_REVIEW } },
    next_action: null,
    ...extra };
  mockApi(scenarios.loaded, {
    "research/campaigns": { campaigns: [{ key: "rc-0044", version: 3, name: "Local SF2.2", mode: "generate", status: "completed", strategies: 0, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-12T00:00:00Z" }],
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] }, limits_max: CONFIG.limits_max,
      trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [] },
    "research/campaigns/rc-0044": c,
  });
  renderApp("/research?campaign=rc-0044");
}

describe("MI campaign detail: a completed Local campaign (rc-0044 / rc-0045)", () => {
  it("shows no AI budget, no Continue Research recommendation, capacity apart from executed backtests and technical completion apart from qualification", async () => {
    openDetail();
    const detail = await screen.findByTestId("campaign-detail");
    const progress = within(detail).getByTestId("campaign-progress");
    expect(progress).toHaveTextContent("not applicable");
    expect(progress).not.toHaveTextContent("0.01");
    expect(within(progress).getByTestId("completion-note")).toHaveTextContent("technical run complete; financially qualified: none");
    const workflow = within(detail).getByTestId("research-workflow");
    expect(workflow).toHaveTextContent("AI spendingnot applicable: local research makes no AI request (0 USD)");
    expect(workflow).toHaveTextContent(`nothing further: ${LOCAL_REVIEW}`);
    expect(workflow).toHaveTextContent("Backtests (planned / maximum)6 / 40 · 6 done · 6 per version · allocated at most 30");
    expect(within(detail).queryByTestId("campaign-next-action")).toBeNull();
    expect(within(detail).queryAllByText("Continue Research")).toHaveLength(0);
    const panel = within(detail).getByTestId("effective-allocation");
    expect(panel).toHaveTextContent("Development backtests (at most)15");
    expect(panel).toHaveTextContent("Robustness backtests (at most)15");
    expect(panel).toHaveTextContent("Backtests planned / executed6 / 6");
    expect(panel).not.toHaveTextContent("Backtests reserved for the AI rounds");
    expect(within(detail).getByTestId("outcome-financial")).toHaveTextContent("Financially qualified: none (NO_QUALIFIED_CANDIDATE)");
  });
});
