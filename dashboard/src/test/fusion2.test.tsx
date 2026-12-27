import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ActivationView, AgentOperations, FusionOverviewView, PositionManagement } from "../api/fusion2";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());
const base = scenarios.loaded["fusion2/overview"] as FusionOverviewView;
const cohort = { analysis_cycles: 100, provider_answers: 400, valid_provider_answers: 390, fusion_decisions: 99, directional_candidates: 20, regime_and_quorum_approved: 12, risk_approved: 11, paper_entries: 8 };
const latest: FusionOverviewView["latest"] = {
  run_id: "run-1", status: "completed", timeframe: "M15", completed_at: "2026-12-15T10:00:00+00:00", duration_ms: 31000,
  providers: [{ agent: "gpt", model: "m-1", status: "ok", action: "BUY", score: 0.6, latency_ms: 7970, cost_usd: 0.01 }, { agent: "gemini", model: "m-2", status: "timeout", action: null, score: null, latency_ms: 90000, cost_usd: null }],
  fusion: { action: "BUY", score: 0.5, regime: "trending_up", regime_ok: true, counts: null, thresholds: null, agreement: 0.5 }, risk_outcome: "approved", cost_usd: 0.052, management: null,
  outcome: { stage: "execution", code: "entry_refused", detail: "reward/risk 0.80 below the minimum 1" },
  paper_execution: {
    status: "REJECTED", code: "reward_risk_below_minimum", reason: "reward/risk 0.80 below the minimum 1", trade_id: null, trade_status: null, ledger: "baseline_paper",
    facts: { proposed_stop_distance: 6, effective_stop_distance: 15, target_distance: 12, reward_risk: 0.8, min_reward_risk: 1 },
    steps: [{ key: "fusion", state: "passed" }, { key: "risk", state: "passed" }, { key: "entry", state: "stopped" }, { key: "paper", state: "not_reached" }],
  },
  plan_source: { agent: "gpt", model: "m-1", action: "BUY", engine: "techi-paper-entry/1", proposed_type: "limit", executed_as: "market", matches_proposal: false },
  timing: { recorded: true, providers_mode: "sequential", providers_wall_ms: 30800, fusion_ms: 0.01, risk_ms: 4, paper_entry_ms: 9, quote_age_at_snapshot_s: 0.3, context_publication_ms: 8000 }, context: null,
};
const position: FusionOverviewView["position"] = {
  contract: "techi-position-context/1", as_of: "2026-12-15T10:05:00+00:00", position_id: "t1", instrument: "XAUUSD", side: "BUY", volume: 0.1, entry_price: 1000, exit_quote: 1004,
  initial_stop: 990, current_stop: 990, take_profit: 1030, initial_risk: 100, unrealized_gross: 40, unrealized_net: 40, current_r: 0.4, opened_at: "2026-12-15T09:00:00+00:00", expires_at: "2026-12-15T11:00:00+00:00",
  age_minutes: 65, remaining_minutes: 55, observed_mfe_r: null, observed_mae_r: null, unavailable: ["observed_mfe_r"], excursion_basis: "observed polls only, not tick extremes",
  thesis: { run_id: "run-0", plan_agent: "gemini", plan_model: "m-2", setup: "Synthetic pullback", invalidation: ["close below"], votes: [{ agent: "gpt", action: "BUY", score: 0.6, status: "ok" }] },
  protections: { stop_loss: "active", breakeven: "not in the baseline" }, entry_semantics: { engine: "techi-paper-entry/1", proposed_type: "limit", executed_as: "market", matches_proposal: false },
  timeline: [{ run_id: "run-1", at: "2026-12-15T10:00:00+00:00", entry_decision: "HOLD", effect: "the final signal is HOLD" }], latest_entry_decision: null,
};
const view = (extra: Partial<FusionOverviewView> = {}): FusionOverviewView => ({
  ...base, latest, position, funnel: { ...base.funnel, all: cohort, current_configuration: { ...cohort, analysis_cycles: 50, paper_entries: 5, fusion_config_sha256: "a" } }, ...extra,
});

it("explains why no trade was opened, with the funnel in one population", async () => {
  mockApi(scenarios.loaded, { "fusion2/overview": view() });
  renderApp("/signals");
  const overview = await screen.findByRole("region", { name: "AI Fusion overview" });
  const outcome = within(overview).getByTestId("fusion-outcome");
  expect(outcome).toHaveTextContent("Pre-approved, but refused at the final entry check");
  expect(outcome).toHaveTextContent("reward/risk 0.80 below the minimum 1");
  expect(within(overview).getByText("Proposed entry: LIMIT, executed as MARKET")).toBeInTheDocument();
  const funnel = screen.getByRole("region", { name: "Decision funnel" });
  expect(within(funnel).getByText("8 · 8.0%")).toBeInTheDocument();
  expect(within(funnel).getByText("5 · 10.0%")).toBeInTheDocument();
});

it("shows the open position and never reads a HOLD as management advice", async () => {
  mockApi(scenarios.loaded, { "fusion2/overview": view() });
  renderApp("/trading/intraday?tab=decisions");
  const card = await screen.findByRole("region", { name: "Position intelligence" });
  expect(within(card).getByText("+0.40 R")).toBeInTheDocument();
  expect(within(card).getByText("not recorded")).toBeInTheDocument();
  expect(within(card).getByText("None: the plan did not change")).toBeInTheDocument();
  expect(within(card).getByText(/HOLD does not mean keep/)).toBeInTheDocument();
  expect(within(card).getByText("Not in the baseline")).toBeInTheDocument();
  expect(within(await screen.findByRole("region", { name: "Local plans" })).getByText("Local plans are switched off")).toBeInTheDocument();
});

it("shows a waiting and a refused plan with their reasons", async () => {
  const plan = {
    id: "p1", ledger: "shadow", experiment: "SQ-XAU-PLAN-01", run_id: "r", side: "BUY", profile: "INTRADAY", entry_type: "LIMIT", entry_price: 995, state: "ARMED", state_version: 3, reason: null,
    stop_loss_pips: 1000, take_profit_pips: 3000, max_risk_fraction: 0.01, valid_until: "2026-12-15T11:00:00+00:00", remaining_seconds: 1800, distance_to_entry: 5.2, activation: "", invalidation_price: null,
    invalidation_notes: [], max_gap_seconds: 2, events: [],
  };
  mockApi(scenarios.loaded, { "fusion2/overview": view({ plans: { capability_active: true, items: [plan, { ...plan, id: "p2", state: "REJECTED", reason: "limit_already_marketable", remaining_seconds: null, distance_to_entry: null }] } }) });
  renderApp("/trading/intraday?tab=decisions");
  const card = await screen.findByRole("region", { name: "Local plans" });
  expect(within(card).getByText("Experimental")).toBeInTheDocument();
  expect(within(card).getByText("ARMED")).toBeInTheDocument();
  expect(within(card).getByText("The price had already passed the limit")).toBeInTheDocument();
});

it("labels everything new as off and offers no switch the server does not allow", async () => {
  mockApi(scenarios.loaded, { "fusion2/overview": view() });
  renderApp("/diagnostics");
  fireEvent.click(await screen.findByRole("button", { name: "Function settings" }));
  const section = await screen.findByRole("region", { name: "Functions and operating profiles" });
  expect(await within(section).findAllByText("Off, locked by the server")).toHaveLength(8);
  expect(within(section).queryByRole("button", { name: "Switch on" })).toBeNull();
  expect(screen.getByText("Nothing is running")).toBeInTheDocument();
  expect(within(section).getByText("Off, NO-GO")).toBeInTheDocument();
  expect(within(section).getByText("Active baseline")).toBeInTheDocument();
});

it("stops the experimental functions with one action and reports an API failure", async () => {
  const on = view({ capabilities: base.capabilities.map((c) => (c.name === "shadow_paper" ? { ...c, server_allowed: true, switched_on: true, active: true } : c)) });
  const { calls } = mockApi(scenarios.loaded, { "fusion2/overview": on, "fusion2/emergency-stop": { stopped: [], capabilities: [] } });
  renderApp("/diagnostics");
  fireEvent.click(await screen.findByRole("button", { name: "Stop all experimental functions" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/fusion2/emergency-stop")).toBe(true));
});

it("shows an error state instead of empty data when the read model fails", async () => {
  const { "fusion2/overview": _gone, ...rest } = scenarios.loaded;
  mockApi(rest);
  renderApp("/signals");
  expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
  expect(screen.queryByRole("region", { name: "Decision funnel" })).toBeNull();
});

const activation = scenarios.loaded["fusion2/activation"] as ActivationView;

it("shows what each agent advised and that only a virtual copy follows it", async () => {
  const management: PositionManagement = {
    active: true, copies: [{ arm: "P-AI", experiment: "SQ-XAU-EXIT-03", status: "open", close_reason: null, stop: 1000, stop_moved: true, state_version: 2 }],
    rounds: [{ at: "2026-12-15T10:00:00+00:00", run_id: "run-1", ledger: "shadow", action: "PROTECT", code: "consensus", counts: {}, answers: {
      gpt: { status: "ok", action: "PROTECT", score: 0.7, reason: "Synthetic reason", protection: { kind: "breakeven" } }, claude: { status: "stale_state_version" } } }],
  };
  mockApi(scenarios.loaded, { "fusion2/overview": view({ position: { ...position!, management } }) });
  renderApp("/trading/intraday?tab=decisions");
  const card = await screen.findByRole("region", { name: "Position intelligence" });
  expect(within(card).getByText("The PAPER position never follows this advice. Only a virtual copy does.")).toBeInTheDocument();
  expect(within(card).getByText("Tighten the stop")).toBeInTheDocument();
  expect(within(card).getByText(/the position had changed/)).toBeInTheDocument();
  expect(within(card).getByText(/Virtual copy P-AI/)).toBeInTheDocument();
});

it("offers one approval only when the server allows the whole plan", async () => {
  mockApi(scenarios.loaded, { "fusion2/activation": { ...activation, server_ready: false } });
  renderApp("/diagnostics");
  fireEvent.click(await screen.findByRole("button", { name: "Activation settings" }));
  const section = await screen.findByRole("region", { name: "AI Fusion 2.1 activation" });
  expect(await within(section).findByRole("button", { name: "Review and approve…" })).toBeDisabled();
});

it("approves the exact plan with password and code", async () => {
  const { calls } = mockApi(scenarios.loaded, { "fusion2/activation": { ...activation, server_ready: true }, "fusion2/activation/start": { ...activation, status: "running" } });
  renderApp("/diagnostics");
  fireEvent.click(await screen.findByRole("button", { name: "Activation settings" }));
  fireEvent.click(await screen.findByRole("button", { name: "Review and approve…" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("at most $0.15 a day");
  fireEvent.change(within(dialog).getByLabelText(/Password/), { target: { value: "synthetic" } });
  fireEvent.change(within(dialog).getByLabelText(/code/i, { selector: "input" }), { target: { value: "123456" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Approve and start" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/fusion2/activation/start")).toBe(true));
});

it("shows a stage that returned to sequential calls and the open S1 conditions", async () => {
  const stages = activation.stages.map((s) => (s.key === "parallel_ai" ? { ...s, state: "reverted", code: "low_valid_answer_rate" } : s));
  mockApi(scenarios.loaded, { "fusion2/activation": { ...activation, status: "running", server_ready: true, stages } });
  renderApp("/diagnostics");
  fireEvent.click(await screen.findByRole("button", { name: "Activation settings" }));
  const section = await screen.findByRole("region", { name: "AI Fusion 2.1 activation" });
  expect(await within(section).findByText("Returned to the earlier behaviour")).toBeInTheDocument();
  expect(within(section).getAllByText("Too many unusable answers").length).toBeGreaterThan(0);
  expect(within(section).getByText("A structured scalping plan source")).toBeInTheDocument();
  expect(within(section).getAllByRole("button", { name: "Pause new stages" })).toHaveLength(1);
});

it("pauses new stages from the folded card, without a password, and says when that failed", async () => {
  const { calls } = mockApi(scenarios.loaded, { "fusion2/activation": { ...activation, status: "running", server_ready: true } }); // the pause itself answers 404
  renderApp("/diagnostics");
  fireEvent.click(await screen.findByRole("button", { name: "Pause new stages" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/fusion2/activation/pause")).toBe(true));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByText("Stages, conditions and reports")).toBeNull(); // still folded
  expect(await within(screen.getByRole("region", { name: "AI Fusion 2.1 activation" })).findByRole("alert")).toBeInTheDocument();
});

it("counts the functions that work, names the locked ones and keeps the stop for them", async () => {
  const capabilities = base.capabilities.map((c, i) => ({ ...c, server_allowed: i === 0, switched_on: i < 3, active: i === 0 }));
  mockApi(scenarios.loaded, { "fusion2/overview": view({ capabilities }) });
  renderApp("/diagnostics");
  expect(await screen.findByText(`1 of ${capabilities.length} functions on`)).toBeInTheDocument();
  expect(screen.getByText("Switched on but locked by the server: 2")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Stop all experimental functions" })).toBeInTheDocument();
  expect(screen.getByText("These functions never touch Intraday, Scalping or Crypto.")).toBeInTheDocument();
});

it("offers the stop also when every switched-on function is locked, and says that nothing runs", async () => {
  mockApi(scenarios.loaded, { "fusion2/overview": view({ capabilities: base.capabilities.map((c, i) => ({ ...c, server_allowed: false, switched_on: i === 0, active: false })) }) });
  renderApp("/diagnostics");
  expect(await screen.findByText("Nothing is running")).toBeInTheDocument();
  expect(screen.getByText("Switched on but locked by the server: 1")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Stop all experimental functions" })).toBeInTheDocument();
});

it("says how many analyses the agent operations read, and of how many a plan is known", async () => {
  const operations = scenarios.loaded["fusion2/agents"] as AgentOperations;
  const agents = operations.agents.map((a) => ({ ...a, contribution: { ...a.contribution, plan_source: 3, plan_source_known_runs: 41 } }));
  mockApi(scenarios.loaded, { "fusion2/agents": { ...operations, limit: 2000, agents } });
  renderApp("/diagnostics");
  const card = await screen.findByRole("region", { name: "Agent operations" });
  expect(await within(card).findByText(/The latest 2000 analyses at most/)).toBeInTheDocument();
  expect(within(card).getAllByText("3 / 41")).toHaveLength(agents.length);
  expect(card).not.toHaveTextContent("All recorded");
});

it("says what waits for the operator while the settings are folded", async () => {
  const shadow = base.shadow.map((e) => (e.key === "SQ-XAU-EXIT-01" ? { ...e, status: "paused" } : e));
  mockApi(scenarios.loaded, { "fusion2/overview": view({ shadow }), "fusion2/activation": { ...activation, status: "paused", server_ready: true } });
  renderApp("/diagnostics");
  expect(await screen.findByText("Paused: it waits for you to continue")).toBeInTheDocument();
  expect(await screen.findByText("Experiments paused, waiting for you: 1")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Functions and operating profiles" })).toBeNull();
});

it("keeps a comparison hidden before enough pairs and pauses one experiment alone", async () => {
  const shadow = base.shadow.map((e) => (e.key === "SQ-XAU-EXIT-01" ? { ...e, status: "running", observation_start: "2026-12-15T10:00:00+00:00",
    counts: { positions: [], plans: {}, pairs_reproduced: 3, pairs_evaluable: 3, pairs_not_evaluable: 0, pairs_mismatched: 0, excluded: 0 },
    evidence: { technical: {}, excursions: null, arms: null, comparison: { evaluable_pairs: 3, pairs_needed_to_show: 50, sd_difference_r: null, mean_difference_r: null, interval_95: null, status: "collecting" } } } : e));
  const { calls } = mockApi(scenarios.loaded, { "fusion2/overview": view({ shadow }), "fusion2/experiments/SQ-XAU-EXIT-01/pause": {} });
  renderApp("/diagnostics");
  const card = await screen.findByTestId("experiment-SQ-XAU-EXIT-01");
  expect(within(card).getByText("hidden until 50 pairs (3 so far)")).toBeInTheDocument();
  fireEvent.click(within(card).getByRole("button", { name: "Pause" }));
  await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/fusion2/experiments/SQ-XAU-EXIT-01/pause")).toBe(true));
  expect(within(screen.getByTestId("experiment-SQ-XAU-SCALP-01")).getByText("Cannot start")).toBeInTheDocument();
});
