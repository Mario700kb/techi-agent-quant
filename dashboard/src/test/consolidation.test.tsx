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

it("has exactly the eight operator areas and no Strategy Factory or Research Laboratory workflow", () => {
  expect(NAV_GROUPS.map((g) => g.group)).toEqual(["Dashboard", "Strategy Research", "Strategy Manager", "Learning", "PAPER Trading",
    "DEMO Trading", "Advanced Tools", "Settings"]);
  const paths = NAV_GROUPS.flatMap((g) => g.items.map((i) => i.to));
  expect(paths).not.toContain("/factory");
  expect(paths).toEqual(expect.arrayContaining(["/research", "/strategies", "/learning", "/advanced", "/trading", "/control", "/mt5"]));
  expect(new Set(paths).size).toBe(paths.length); // no duplicate navigation entry
});

it("one campaign workflow: AI model, objective, families, counts, rounds, budget and the factory cost preview", async () => {
  const { calls } = mockApi(scenarios.loaded, {
    "research/campaigns": campaigns, "research/inputs": { configured: true, strategies: [], datasets: [], cost_models: [] },
    "factory/lab/preview": { cost: { first_call_worst_case_usd: 0.3827, later_call_bound_usd: 0, calls_worst_case_usd: 0.3827, budget_usd: 2,
      campaign_worst_case_usd: 0.3827, basis: "b" } },
  });
  renderApp("/factory?tab=lab"); // the former Research Lab link opens Strategy Research
  expect(await screen.findByText("Paid AI generation is disabled")).toBeInTheDocument();
  fireEvent.click(screen.getByText("New campaign"));
  expect(screen.getByRole("option", { name: /Claude Opus 5.5 · 4 \/ 20 USD/ })).toBeInTheDocument();
  expect(screen.getByLabelText("Research objective")).toBeInTheDocument();
  expect(screen.getByLabelText("Maximum generated strategies")).toBeInTheDocument();
  expect(screen.getByLabelText("Maximum improvement iterations")).toBeInTheDocument();
  expect(screen.getByLabelText("Maximum AI spending (USD)")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Maximum AI spending (USD)"), { target: { value: "5" } });
  fireEvent.click(screen.getByLabelText("SF-XAU-M15-MOM-001 · M15 · ICMarketsSC-Demo"));
  fireEvent.click(screen.getByRole("button", { name: "Preview the cost of one AI call" }));
  expect(await screen.findByText(/Worst case per call: 0.3827 USD · calls covered by the budget: 13/)).toBeInTheDocument();
  const posted = calls.find((c) => c.url === "/api/v1/factory/lab/preview")!.body as { form: Record<string, unknown> };
  expect(posted.form).toMatchObject({ template_version_id: TPL, model: "claude-opus-5-5", max_calls: 1 });
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/generate"))).toBe(false)); // nothing generates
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
  renderApp("/strategies");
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
          refused_proposals: 1, cost_usd: 0.1, error: null }] },
    },
  });
  renderApp("/learning");
  expect(await screen.findByText("Development learning (tier D)")).toBeInTheDocument();
  expect(screen.getByText(/reproduced observations: generator-visible/)).toBeInTheDocument();
  expect(screen.getByText(/restricted observations: diagnostics only/)).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "Propose hypothesis" })).toBeNull(); // no manual improvement workflow here
});
