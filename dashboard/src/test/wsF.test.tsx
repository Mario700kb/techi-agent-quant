// WS-F (research intelligence master): the dashboard side of the D-1..D-5 fixes. The wizard uses the server's
// style-aware evaluation (never the fixed defaults for a style) and the server's effective allocation (max_backtests
// default, Python room, the hybrid refusal with its minimum); the continuation lists only eligible parents and keeps
// the parent's style; the campaign detail shows a compact research workflow with the stop reason in words.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CampaignConfigView, CampaignInput, CampaignValidation, ContinuationParents, EffectiveAllocation, EvaluationResolution } from "../api/types";
import {
  NO_SERVER_FACTS, allocationKey, explorationStopText, initialParent, learnFacts, resolutionFor, resolveGeneration, type GenerationChoice,
} from "../pages/ResearchCampaigns";
import { styleTimeframe } from "../pages/CampaignWizard";
import { json, mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const DEV = "d".repeat(64), HISTDATA = "h".repeat(64), MT5 = "m".repeat(64), TPL = "a".repeat(64), TPL_H1 = "1".repeat(64);
const SWING_STYLES = { format: "techi-style-availability/1", profiles: [
  { id: "swing", label: "Swing", description: "multi-day holds", timeframes: ["H1"], holding: { min_minutes: 240, max_minutes: 4320 }, status: "available" as const, reasons: [] },
] };
const CONFIG: CampaignConfigView = {
  preset: null,
  defaults: { development: { dataset: DEV, cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: true, dataset: HISTDATA }, limits: { max_iterations: 2, max_duration_hours: 72, backtests_per_version: 4 }, problems: [] },
  generation: { available: true, reason: "ok",
    models: [{ id: "claude-opus-5-5", display_name: "Claude Opus 5.5", input_per_mtok: 5, output_per_mtok: 25, default: true,
      effort_levels: ["low", "medium", "high"], default_effort: "high", max_output_tokens: 64000 }],
    templates: [
      { template: TPL, strategy_id: "SF-XAU-M15-MOM-001", timeframe: "M15", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "b".repeat(64) },
      { template: TPL_H1, strategy_id: "SF-XAU-H1-MOM-001", timeframe: "H1", instrument: "XAUUSD", server: "ICMarketsSC-Demo", snapshot: "c".repeat(64) },
    ] },
  limits_max: { max_generated: 20, max_iterations: 5, max_backtests: 300, max_duration_hours: 336, max_ai_usd: 25 },
  styles: SWING_STYLES, statuses: [], actions: [],
  lifecycle_policy: { default_automatic: true } as CampaignConfigView["lifecycle_policy"],
};

const LIMITATION = { code: "swap_constant_current_specification", cost_profile: "cp-0002",
  detail: "constant current-specification assumption: the XAUUSD swap of IC Markets applies to the whole history" };
const SWING_RESOLUTION: EvaluationResolution = {
  format: "techi-evaluation-resolution/1", style: "swing", rule: "rule", default_profile: "cp-0001", status: "resolved", code: null,
  development: { cost_profile: "cp-0002", gating_scenario: "base", stress_scenarios: ["combined_stress", "swap_stress"] },
  requires: { cost: ["swap_modelled"], stress_scenarios: ["swap_stress"], engine: [] },
  reason: "the swing style needs cost swap_modelled and stress swap_stress: cp-0002 (the financing derivative of the default profile cp-0001) is the first registered profile that provides them",
  candidates: [
    { profile: "cp-0001", name: "IC Raw", relation: "default", satisfies: false, missing: ["swap_modelled: no documented financing"] },
    { profile: "cp-0002", name: "IC Raw + swap", relation: "financing_derivative", satisfies: true, missing: [] },
  ],
  development_backtests_per_version: 3,
  financing: { swap_modelled: true, swap_basis: "modeled", swap_application: "constant_current_specification", swap_historical_rates: "unavailable",
    swap_spec: null, swap_stress_scenarios: ["swap_stress"] },
  limitations: [LIMITATION], staged: { base: true, combined_stress: true, swap_stress: true }, problems: [],
};
const NO_STYLE: EvaluationResolution = { ...SWING_RESOLUTION, style: null, requires: null, candidates: [], financing: null, limitations: [],
  development: { cost_profile: "cp-0001", gating_scenario: "base", stress_scenarios: ["combined_stress"] }, reason: "no trading style: the OD-42 default" };
const option = (key: string, sha256: string, kind: string) => ({ key, sha256, source: key, source_kind: kind, timeframe: "M1", server: null,
  first_utc: "2018-01-02T00:00:00Z", last_utc: "2021-11-30T00:00:00Z" });

/** The backend's arithmetic, enough for the tests: backtests per version from the evaluation, the default = every version's
 * full plan, the minimum = the first opportunity's development runs + (AI reserve + 1 Python variant) full plans. */
function allocationOf(body: CampaignInput): EffectiveAllocation {
  const dev = 1 + body.development.stress_scenarios.length;
  const per = dev * (body.robustness.enabled ? 2 : 1);
  const l = body.limits;
  const initial = l.initial_generated ?? l.max_generated;
  const reserve = Math.max(Math.min(l.max_iterations * (l.max_variants_per_round ?? 1), l.max_generated - initial), 0);
  const hybrid = body.generation?.hybrid === true;
  const planned = initial * dev;
  const leftBacktests = Math.floor((l.max_backtests - planned) / per) - reserve;
  const leftVersions = l.max_generated - initial - reserve;
  const python = hybrid ? Math.max(Math.min(16, leftVersions, leftBacktests), 0) : 0;
  return { format: "techi-effective-allocation/1", mode: hybrid ? "hybrid" : "ai_only", backtests_per_version: per, development_backtests_per_version: dev,
    robustness_enabled: body.robustness.enabled, initial_versions: initial, ai_rounds: l.max_iterations, ai_versions_per_round: l.max_variants_per_round ?? 1,
    ai_improvement_versions: reserve, python_variants_first_opportunity: python,
    python_room_limited_by: hybrid ? (leftBacktests < leftVersions ? "backtests" : "versions") : null, existing_backtests: 0,
    first_opportunity_planned_backtests: planned, first_opportunity: hybrid ? { left_campaign: 16, left_versions: leftVersions, left_backtests: leftBacktests, room: python } : null,
    development_backtests: (initial + reserve + python) * dev, robustness_backtests: body.robustness.enabled ? (initial + reserve + python) * dev : 0,
    reserved_backtests: reserve * per, max_backtests: l.max_backtests, min_max_backtests: planned + (reserve + (hybrid ? 1 : 0)) * per,
    default_max_backtests: Math.min(l.max_generated * per, 300), rule: "rule" };
}

/** A validation endpoint that answers like the backend: the style's resolution, the body's allocation, and the refusals of
 * a body whose evaluation does not meet the style or whose hybrid workflow has no backtest left. */
function validateLikeServer(body: CampaignInput, suggestion = true): CampaignValidation {
  const style = body.generation?.style ?? null;
  const evaluation = style === "swing" ? SWING_RESOLUTION : NO_STYLE;
  const ea = allocationOf(body);
  const problems: CampaignValidation["problems"] = [];
  const dev = body.development;
  if (style === "swing" && (dev.cost_profile !== "cp-0002" || !dev.stress_scenarios.includes("swap_stress"))) {
    problems.push({ error: "style_evaluation_mismatch", field: "development", message: `generation.style swing: the development evaluation (cost profile ${dev.cost_profile}) does not meet the style` });
  } else if (ea.mode === "hybrid" && ea.first_opportunity && ea.first_opportunity.left_backtests < 1) {
    problems.push({ error: "hybrid_backtests_insufficient", field: "limits", message: `limits: max_backtests ${body.limits.max_backtests} leaves no backtest for Python exploration at its first opportunity; raise max_backtests to at least ${ea.min_max_backtests}` });
  }
  return { format: "techi-campaign-validation/1", valid: problems.length === 0, problems, checks: [], capacity: null, records: false,
    suggestions: { robustness: suggestion ? { dataset: option("ic-mt5", MT5, "mt5_export"), options: [option("ic-mt5", MT5, "mt5_export")], current_compatible: false } : null, allocation: null },
    evaluation, effective_allocation: ea };
}

/** mockApi plus a validation endpoint computed from the request body (``answer``); the validated bodies are returned. */
function mockWizard(answer: (body: CampaignInput) => CampaignValidation = validateLikeServer) {
  const { calls, fetchMock } = mockApi(scenarios.loaded, { "research/campaigns/config": CONFIG });
  const validated: CampaignInput[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes("/research/campaigns/validate")) {
      const body = JSON.parse(String(init?.body)) as CampaignInput;
      validated.push(body);
      return json(answer(body));
    }
    return fetchMock(input, init);
  }));
  return { calls, validated };
}

describe("WS-F wizard (D-1 / D-2)", () => {
  it("a Swing campaign from the guided wizard alone: H1, the server's swing evaluation (never the fixed defaults) and the server's default backtests", async () => {
    const { validated } = mockWizard();
    renderApp("/research/new");
    fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "swing-1" } });
    expect((screen.getByLabelText("Timeframe") as HTMLSelectElement).value).toBe("M15");
    fireEvent.change(screen.getByLabelText("Research style"), { target: { value: "swing" } });
    expect((screen.getByLabelText("Timeframe") as HTMLSelectElement).value).toBe("H1"); // the style's timeframe, visible in the select
    await waitFor(() => expect(screen.getByTestId("wizard-style-evaluation")).toHaveTextContent("cost profile cp-0002 · base + combined_stress, swap_stress"));
    expect(await screen.findByText("Valid: the server would accept this campaign")).toBeInTheDocument();
    const last = validated.at(-1)!;
    expect(last.generation).toMatchObject({ style: "swing", templates: [TPL_H1] });
    expect(last.development).toEqual({ dataset: DEV, cost_profile: "cp-0002", gating_scenario: "base", stress_scenarios: ["combined_stress", "swap_stress"] });
    expect(last.robustness).toEqual({ enabled: true, dataset: MT5 }); // the server's compatible suggestion, with the swing evaluation
    // max_backtests = the server's default (8 versions x (1 + 2 stress) x 2 with robustness = 48), never 8 x a fixed 4
    expect(last.limits.max_backtests).toBe(48);
    // no body with the default profile was ever shown as valid: the first probes carried it, the verdict is for the final body
    expect(validated.some((b) => b.development.cost_profile === "cp-0001")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "3. Datasets, costs and review" }));
    const res = screen.getByTestId("evaluation-resolution");
    expect(res).toHaveTextContent("Evaluation resolved for the swing style");
    expect(res).toHaveTextContent("cp-0002 · the default profile with a documented financing (swap)");
    expect(res).toHaveTextContent("base + combined_stress, swap_stress");
    expect(res).toHaveTextContent("modelled · modeled · constant current specification · historical rates: unavailable · stress: swap_stress");
    expect(res).toHaveTextContent("Limitation (cp-0002): constant current-specification assumption");
    expect(screen.getByTestId("effective-allocation")).toHaveTextContent("Maximum backtests48 · minimum");
    const create = screen.getByRole("button", { name: "Create campaign" });
    await waitFor(() => expect(create).toBeEnabled());
    fireEvent.click(create);
    expect(await screen.findByRole("dialog")).toHaveTextContent("AI budget: 5 USD");
  });

  it("shows the effective allocation; a hybrid configuration without backtests for Python is blocked with the coded reason and the minimum", async () => {
    const { validated } = mockWizard((b) => validateLikeServer(b, false));
    renderApp("/research/new");
    fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "hybrid-1" } });
    expect(await screen.findByText("Valid: the server would accept this campaign")).toBeInTheDocument();
    expect(validated.at(-1)!.limits.max_backtests).toBe(32); // 8 x (1 + 1 stress) x 2 (the server's default)
    fireEvent.click(screen.getByRole("button", { name: "2. AI agent and budget" }));
    const ea = await screen.findByTestId("effective-allocation");
    expect(ea).toHaveTextContent("Initial AI versions3");
    expect(ea).toHaveTextContent("AI improvement versions2 (2 improvement rounds × 1)");
    expect(ea).toHaveTextContent("Python variants at the first opportunity3 · limited by the versions left after the AI reserve");
    expect(ea).toHaveTextContent("Backtests per version4 (2 development × 2 with robustness)");
    expect(ea).toHaveTextContent("Backtests reserved for the AI rounds8");
    expect(screen.getByTestId("wizard-max-backtests")).toHaveTextContent("the server's default: every version's full plan");
    fireEvent.change(screen.getByLabelText("Maximum backtests"), { target: { value: "10" } });
    const notice = await screen.findByTestId("hybrid-backtests-insufficient");
    expect(notice).toHaveTextContent("limits: max_backtests 10 leaves no backtest for Python exploration");
    expect(notice).toHaveTextContent("Minimum maximum backtests: 18");
    expect(screen.getByText("Not valid")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "3. Datasets, costs and review" }));
    expect(screen.getByRole("button", { name: "Create campaign" })).toBeDisabled();
    fireEvent.click(within(screen.getByTestId("hybrid-backtests-insufficient")).getByRole("button", { name: "Use 18 backtests" }));
    await waitFor(() => expect(validated.at(-1)!.limits.max_backtests).toBe(18));
    expect(await screen.findByText("Valid: the server would accept this campaign")).toBeInTheDocument();
    expect(screen.queryByTestId("hybrid-backtests-insufficient")).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Create campaign" })).toBeEnabled());
  });

  it("a style no registered profile can evaluate is refused by the server and cannot be created", async () => {
    const refused: EvaluationResolution = { ...SWING_RESOLUTION, status: "refused", code: "style_unsatisfiable", development: null, financing: null, limitations: [],
      reason: "no registered cost profile satisfies the swing style (cost swap_modelled, stress combined_stress, swap_stress): register one (never substituted)" };
    mockWizard((b) => ({ ...validateLikeServer(b, false), valid: false, evaluation: b.generation?.style ? refused : NO_STYLE,
      problems: b.generation?.style ? [{ error: "style_unsatisfiable", field: "generation", message: `generation.style swing: ${refused.reason}` }] : [] }));
    renderApp("/research/new");
    fireEvent.change(await screen.findByLabelText("Campaign name"), { target: { value: "swing-2" } });
    fireEvent.change(screen.getByLabelText("Research style"), { target: { value: "swing" } });
    await waitFor(() => expect(screen.getByTestId("wizard-style-evaluation")).toHaveTextContent("No registered cost profile can evaluate this style"));
    expect(await screen.findByText("Not valid")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "3. Datasets, costs and review" }));
    expect(screen.getByTestId("evaluation-resolution")).toHaveTextContent("cp-0001: swap_modelled: no documented financing");
    expect(screen.getByRole("button", { name: "Create campaign" })).toBeDisabled();
  });
});

describe("WS-F shared helpers", () => {
  const choice: GenerationChoice = { name: "x", instrument: "XAUUSD", timeframe: "H1", model: "claude-opus-5-5", objective: "", max_generated: 6, max_ai_usd: 5,
    effort: null, max_iterations: 2, max_backtests: null, max_duration_hours: null, evaluation: null, style: "swing" };
  const args = [CONFIG.defaults, CONFIG.generation.templates!, CONFIG.generation.models!, CONFIG.limits_max] as const;

  it("a body waits for the server's style resolution and default backtests, then uses exactly them", () => {
    const first = resolveGeneration(choice, ...args);
    expect(first.pending).toEqual(["style_resolution", "max_backtests"]);
    expect(first.body!.development.cost_profile).toBe("cp-0001"); // a probe only: never created (pending)
    expect(first.body!.limits.max_backtests).toBe(300);
    const answer = validateLikeServer(first.body!);
    const facts = learnFacts(NO_SERVER_FACTS, answer, first.body!);
    const second = resolveGeneration(choice, ...args, facts);
    expect(second.pending).toEqual(["max_backtests"]); // the evaluation changed the plan: the old default is not reused
    expect(second.body!.development).toMatchObject({ cost_profile: "cp-0002", stress_scenarios: ["combined_stress", "swap_stress"] });
    const third = resolveGeneration(choice, ...args, learnFacts(facts, validateLikeServer(second.body!), second.body!));
    expect(third.pending).toEqual([]);
    expect(third.body!.limits.max_backtests).toBe(36); // 6 x 3 x 2
    // another style never takes the swing resolution; an explicit evaluation of the operator stays his own
    expect(resolutionFor(facts, "intraday")).toBeNull();
    const own = resolveGeneration({ ...choice, max_backtests: 50, evaluation: { development: { ...CONFIG.defaults!.development, dataset: DEV }, robustness: { enabled: false, dataset: null } } }, ...args, facts);
    expect(own.body!.development.cost_profile).toBe("cp-0001");
    expect(own.body!.limits.max_backtests).toBe(50);
    expect(own.pending).toEqual([]);
  });

  it("the allocation key ignores max_backtests only", () => {
    const body = resolveGeneration(choice, ...args).body!;
    expect(allocationKey({ ...body, limits: { ...body.limits, max_backtests: 7 } })).toBe(allocationKey(body));
    expect(allocationKey({ ...body, limits: { ...body.limits, max_generated: 7 } })).not.toBe(allocationKey(body));
    expect(allocationKey({ ...body, development: { ...body.development, stress_scenarios: ["combined_stress", "swap_stress"] } })).not.toBe(allocationKey(body));
  });

  it("styleTimeframe keeps an allowed timeframe and otherwise picks the style's first offered one", () => {
    expect(styleTimeframe(SWING_STYLES, "swing", ["M15", "H1"], "M15")).toBe("H1");
    expect(styleTimeframe(SWING_STYLES, "swing", ["M15", "H1"], "H1")).toBe("H1");
    expect(styleTimeframe(SWING_STYLES, null, ["M15", "H1"], "M15")).toBe("M15");
    expect(styleTimeframe(SWING_STYLES, "swing", ["M15"], "M15")).toBe("M15"); // none offered: unchanged (the server refuses it)
  });

  it("exploration stop reasons read as plain words; an unknown one is shown as written", () => {
    const t = (s: string) => s;
    expect(explorationStopText("no parent shows promise for parameter exploration (techi-allocation-policy/1): 2 excluded, e.g. abc: x; structural (AI) improvement", t))
      .toBe("No parent shows promise for parameter exploration: the next step is a structural AI round.");
    expect(explorationStopText("the backtest limit is reached", t)).toBe("The backtest limit is reached: no full version plan fits in the backtests left.");
    expect(explorationStopText("storage below 2 GiB", t)).toBe("storage below 2 GiB");
  });
});

// ---------------------------------------------------------------------------------------------------- continuation
const P = "a".repeat(64), C = "c".repeat(64), Q = "e".repeat(64), T = "t".repeat(64);
function finished(over: Record<string, unknown> = {}) {
  const run = (net: number) => ({ role: "gating", scenario: "base", job_state: "succeeded", error: null, evidence: "f".repeat(64), trades: 300, net, g2_pass: false });
  return {
    key: "rc-0030", version: 9, name: "Techi-XAU-Swing-01", mode: "generate", status: "completed", strategies: [], roles: {},
    generation: { model: "claude-opus-5-5", effort: null, templates: [T], style: "swing", objective: "multi-day trend continuation" },
    development: { dataset: DEV, cost_profile: "cp-0002", gating_scenario: "base", stress_scenarios: ["combined_stress", "swap_stress"] },
    robustness: { enabled: true, dataset: MT5 },
    limits: { max_generated: 8, max_iterations: 2, max_backtests: 48, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 6, max_variants_per_round: 1 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null, events: [], experiment: "x-0030",
    generated: [{ version: P, parent: null, hypothesis: null, cost_usd: 1 }, { version: C, parent: P, hypothesis: "h", cost_usd: 1 }, { version: Q, parent: null, hypothesis: null, cost_usd: 1 }],
    iterations: [],
    names: { [P]: { strategy_id: "SF-XAU-H1-MOM-001-C01-01", version: "1.0" }, [C]: { strategy_id: "SF-XAU-H1-MOM-001-C02-01", version: "1.0" }, [Q]: { strategy_id: "SF-XAU-H1-MOM-001-C03-01", version: "1.0" } },
    progress: { planned: 36, by_state: { succeeded: 36 }, problems: [] },
    evaluations: { [P]: { strategy_version: P, stages: { development: { status: "fail", cost_sensitivity: 1, reasons: [], runs: [run(10)] } } },
      [C]: { strategy_version: C, stages: { development: { status: "fail", cost_sensitivity: 1, reasons: [], runs: [run(20)] } } },
      [Q]: { strategy_version: Q, stages: { development: { status: "fail", cost_sensitivity: 1, reasons: [], runs: [run(5)] } } } },
    outcome: { result: "NO_QUALIFIED_CANDIDATE", candidates: [], rejected: [], incomplete: [] },
    outcome_view: { result: "NO_QUALIFIED_CANDIDATE", recorded_result: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", derived_at_read: false, technical_failures: [], runs: 36, runs_with_evidence: 36, summary: "s" },
    recoverable: 0, recovered_by: null, ai: [],
    budget: { max_ai_usd: 8, spent_usd: 3.5, remaining_usd: 4.5, ceiling_usd: 25, next_call: null },
    stop: { reason: "iteration_limit", detail: "2 of 2 improvement rounds used" }, continued_by: null,
    ...over,
  };
}
const LIST = {
  campaigns: [{ key: "rc-0030", version: 9, name: "Techi-XAU-Swing-01", mode: "generate", status: "completed", strategies: 3, outcome: "NO_QUALIFIED_CANDIDATE", evaluation: "complete", recovery_of: null, created_at: "2026-12-11T11:00:00Z" }],
  preset: null, generation: { available: true, reason: "ok", models: CONFIG.generation.models, templates: [] },
  limits_max: CONFIG.limits_max, trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [],
};
const row = (version: string, eligible: boolean, kind: string, reason: string, trades = 300) => ({ version, eligible, kind, reason, trades_min: trades,
  elite: false, pareto_front: false, merit_kind: kind, merit_selectable: eligible });
const PARENTS: ContinuationParents = {
  format: "techi-continuation-parents/1", key: "rc-0030", parent_sample: 100, policy: "techi-evolution/2", continuable: true, refusal: null,
  versions: [row(P, false, "improved_already", "improved in rc-0030"), row(C, true, "manual", "the operator's starting parent"),
    row(Q, false, "ineligible", "40 trades below the G5 sample of 100", 40)],
  merit: { eligible: false, code: "no_eligible_parent", would_select: null, reason: "no evaluated version may be a parent (1 improved_already, 1 ineligible, 1 root): the first round would stop with no_eligible_parent" },
};

async function openContinuation(parents: ContinuationParents | Response, campaign = finished()) {
  const { calls } = mockApi(scenarios.loaded, { "research/campaigns": LIST, "research/campaigns/rc-0030": campaign,
    "research/campaigns/rc-0030/continuation-parents": parents });
  renderApp("/research?campaign=rc-0030");
  fireEvent.click(await screen.findByText("Continue Research", { selector: "summary" }));
  const form = screen.getByLabelText("Starting parent").closest("div")!;
  return { calls, form };
}

describe("WS-F continuation (D-3 / D-4)", () => {
  it("lists eligible parents only, explains the ineligible ones and an unavailable merit, and keeps the parent's style", async () => {
    const { calls, form } = await openContinuation(PARENTS);
    const select = within(form).getByLabelText("Starting parent") as HTMLSelectElement;
    await waitFor(() => expect(select).toBeEnabled());
    expect(select.value).toBe(C); // merit cannot select a parent: the first eligible version
    const options = within(select).getAllByRole("option") as HTMLOptionElement[];
    expect(options.map((o) => [o.textContent, o.disabled])).toEqual([
      ["automatic (merit-based) (unavailable)", true],
      ["SF-XAU-H1-MOM-001-C01-01 v1.0 (already improved)", true],
      ["SF-XAU-H1-MOM-001-C02-01 v1.0", false],
      ["SF-XAU-H1-MOM-001-C03-01 v1.0 (sample below the parent requirement)", true],
    ]);
    const list = within(form).getByTestId("continuation-parents");
    expect(list).toHaveTextContent("By merit unavailable: no evaluated version may be a parent");
    expect(list).toHaveTextContent("SF-XAU-H1-MOM-001-C03-01 v1.0: sample below the parent requirement · 40 trades (parent sample 100) · 40 trades below the G5 sample of 100");
    expect(within(form).getByTestId("continuation-style")).toHaveTextContent("Research style: swing · locked to the parent campaign's style");
    expect(within(form).queryByRole("combobox", { name: "Research style" })).toBeNull(); // no other style can be chosen
    fireEvent.click(within(form).getByRole("button", { name: "Continue Research" }));
    const dialog = await waitFor(() => {
      const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
      if (!found) throw new Error("no reauth dialog yet");
      return found;
    });
    fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
    fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
    await waitFor(() => expect(calls.some((x) => x.method === "POST" && x.url === "/api/v1/research/campaigns/rc-0030/continuation")).toBe(true));
    const body = calls.find((x) => x.url === "/api/v1/research/campaigns/rc-0030/continuation")!.body as Record<string, unknown>;
    expect(body).toMatchObject({ parent: C, style: "swing" }); // the style equal to the parent campaign's, never another
  });

  it("by merit is the default when the first round can select a parent; a campaign without a style sends none", async () => {
    const merit = { ...PARENTS, versions: PARENTS.versions.map((v) => ({ ...v, eligible: true })),
      merit: { eligible: true, code: null, would_select: { version: C, kind: "elite", reason: "best" }, reason: "the first round would improve cccccccccccc (elite: best)" } };
    const { calls, form } = await openContinuation(merit, finished({ generation: { model: "claude-opus-5-5", effort: null, templates: [T] } }));
    const select = within(form).getByLabelText("Starting parent") as HTMLSelectElement;
    await waitFor(() => expect(select).toBeEnabled());
    expect(select.value).toBe("");
    expect(within(form).getByTestId("continuation-parents")).toHaveTextContent("By merit: the first round would improve cccccccccccc");
    expect(within(form).getByTestId("continuation-style")).toHaveTextContent("none (as the parent campaign)");
    fireEvent.click(within(form).getByRole("button", { name: "Continue Research" }));
    const dialog = await waitFor(() => {
      const found = screen.getAllByRole("dialog").find((d) => within(d).queryByLabelText("Password"));
      if (!found) throw new Error("no reauth dialog yet");
      return found;
    });
    fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "operator-password-1" } });
    fireEvent.change(within(dialog).getByLabelText("Authenticator code"), { target: { value: "123456" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Prepare" }));
    await waitFor(() => expect(calls.some((x) => x.url === "/api/v1/research/campaigns/rc-0030/continuation")).toBe(true));
    const body = calls.find((x) => x.url === "/api/v1/research/campaigns/rc-0030/continuation")!.body as Record<string, unknown>;
    expect(body.parent).toBeNull();
    expect("style" in body).toBe(false);
  });

  it("nothing continuable: the submit button is disabled with an explanation", async () => {
    const none = { ...PARENTS, versions: PARENTS.versions.map((v) => ({ ...v, eligible: false })) };
    const { form } = await openContinuation(none);
    expect(await within(form).findByTestId("continuation-blocked")).toHaveTextContent("Nothing is continuable");
    expect(within(form).getByRole("button", { name: "Continue Research" })).toBeDisabled();
  });

  it("a campaign that can never be continued shows the server's refusal; a failed load never enables the button", async () => {
    const refused = { ...PARENTS, continuable: false, refusal: { code: "nothing_to_continue", message: "rc-0030 has no evaluated strategy version" }, versions: [], merit: null };
    const { form } = await openContinuation(refused);
    expect(await within(form).findByTestId("continuation-blocked")).toHaveTextContent("This campaign cannot be continued: rc-0030 has no evaluated strategy version");
    expect(within(form).getByRole("button", { name: "Continue Research" })).toBeDisabled();
  });

  it("initialParent: merit first, else the first eligible version, else none", () => {
    expect(initialParent(undefined)).toBeNull();
    expect(initialParent(PARENTS)).toBe(C);
    expect(initialParent({ ...PARENTS, merit: { ...PARENTS.merit!, eligible: true } })).toBeNull();
  });
});

describe("WS-F research workflow panel", () => {
  it("shows stage, agent, spend, allocation used, parent eligibility, the stop reason in words and the operator action", async () => {
    const ea: EffectiveAllocation = { ...allocationOf({ name: "x", mode: "generate", strategies: [], roles: {}, generation: { model: "m", templates: [T], hybrid: true },
      development: { dataset: DEV, cost_profile: "cp-0002", gating_scenario: "base", stress_scenarios: ["combined_stress", "swap_stress"] },
      robustness: { enabled: true, dataset: MT5 }, limits: { max_generated: 8, max_iterations: 2, max_backtests: 48, max_duration_hours: 72, max_ai_usd: 8, initial_generated: 4, max_variants_per_round: 1 },
      exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null }) };
    const campaign = finished({
      generated: [{ version: P, parent: null, hypothesis: null, cost_usd: 1 }, { version: C, parent: P, hypothesis: null, cost_usd: 0, origin: "python_optimizer" }],
      lineage: [{ version: P, parent: null, generation: 0, mechanism: "breakout|two_sided|target", lineage: "new_mechanism", parent_merit: null, child_merit: null, improved: null },
        { version: C, parent: P, generation: 1, mechanism: "breakout|two_sided|target", lineage: "parameter_variant", parent_merit: null, child_merit: null, improved: false }],
      effective_allocation: ea,
      style_resolution: { format: "techi-style-resolution/1", style: "swing", reason: "r", matches: true, limitations: [],
        resolved: { cost_profile: "cp-0002", gating_scenario: "base", stress_scenarios: ["combined_stress", "swap_stress"] },
        chosen: { cost_profile: "cp-0002", gating_scenario: "base", stress_scenarios: ["combined_stress", "swap_stress"] } },
      optimization: { mode: "hybrid", policy: {}, limits: { optimization_variants_per_parent: 4, max_optimization_variants: 16, stagnation_cycles: 2 }, used: 1, stagnation: 1,
        cycles: [], versions: { ai: 1, python: 1 }, escalations: [],
        next: { none: "no parent shows promise for parameter exploration (techi-allocation-policy/1): 1 excluded, e.g. aaaaaaaaaaaa: below the sample; structural (AI) improvement" } },
      evolution: { policy: "techi-evolution/2", parent_sample: 100, elite: null, last_selection: null, trade_series: [],
        candidates: [{ version: P, rank: 1, kind: "improved_already", selectable: false, reason: "improved", trades_min: 300, attempts: 1, stress_net: 1, elite: false },
          { version: C, rank: 2, kind: "inferior_variant", selectable: false, reason: "inferior", trades_min: 300, attempts: 0, stress_net: 0, elite: false }],
        improvement: { rounds: 2, rounds_without_improvement: 2, stagnation_limit: 2 }, evidence: { inherited: 0, new: 36 } },
      lifecycle_view: { format: "techi-lifecycle-policy/1", automatic: true, recorded: true, inherited_from: null, events: [],
        steps: [{ id: "continuation", automation: "gate", gate: "operator_ai_budget" }], next: { kind: "gate", step: "continuation", gate: "operator_ai_budget" } },
      continued_by: "rc-0031",
    });
    mockApi(scenarios.loaded, { "research/campaigns": LIST, "research/campaigns/rc-0030": campaign });
    renderApp("/research?campaign=rc-0030");
    const panel = await screen.findByTestId("research-workflow");
    expect(panel).toHaveTextContent("Current stageCompleted");
    expect(panel).toHaveTextContent("AI agentclaude-opus-5-5");
    expect(panel).toHaveTextContent("Objectivemulti-day trend continuation");
    expect(panel).toHaveTextContent("Strategy mechanismsbreakout|two_sided|target");
    expect(panel).toHaveTextContent("AI spending3.5000 / 8.00 USD · remaining 4.5000 USD");
    expect(panel).toHaveTextContent("Evaluationswing · cp-0002 · base + combined_stress, swap_stress · the style's resolution");
    expect(panel).toHaveTextContent("AI versions (used / allocated)1 / 6");
    expect(panel).toHaveTextContent(`Python variants (used / first opportunity)1 / ${ea.python_variants_first_opportunity} · campaign cap 16`);
    expect(panel).toHaveTextContent("Backtests (planned / maximum)36 / 48 · 36 done · 6 per version");
    expect(panel).toHaveTextContent("Parent eligibility0 of 2 eligible · parent sample 100 trades");
    expect(within(panel).getByTestId("workflow-stop")).toHaveTextContent("Why it stopped: Every configured improvement round was used. (2 of 2 improvement rounds used)");
    expect(within(panel).getByTestId("workflow-exploration")).toHaveTextContent("Python exploration: No parent shows promise for parameter exploration: the next step is a structural AI round.");
    expect(within(panel).getByTestId("workflow-next")).toHaveTextContent("Required operator action: Next step waiting for a gate: new AI budget (operator) · Continuation");
    // the full server allocation stays in its own collapsible section, apart from the workflow
    expect(screen.getByText(/Effective allocation \(server\) · 6 backtests per version/)).toBeInTheDocument();
  });

  it("every stop rule of the server has plain words", async () => {
    const { STOP_REASON_TEXT } = await import("../pages/ResearchCampaigns");
    for (const reason of ["generation_unavailable", "iteration_limit", "version_limit", "budget_exhausted", "development_candidate", "technical_failures",
      "duplicates", "stagnation", "no_eligible_parent", "limit_reached", "evaluation_complete"]) {
      expect(STOP_REASON_TEXT[reason], reason).toBeTruthy();
    }
  });
});
