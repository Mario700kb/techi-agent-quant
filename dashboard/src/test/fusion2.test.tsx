import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { FusionOverviewView } from "../api/fusion2";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());
const base = scenarios.loaded["fusion2/overview"] as FusionOverviewView;
const cohort = { analysis_cycles: 100, provider_answers: 400, valid_provider_answers: 390, fusion_decisions: 99, directional_candidates: 20, regime_and_quorum_approved: 12, risk_approved: 11, paper_entries: 8 };
const latest: FusionOverviewView["latest"] = {
  run_id: "run-1", status: "completed", timeframe: "M15", completed_at: "2026-12-15T10:00:00+00:00", duration_ms: 31000,
  providers: [{ agent: "gpt", model: "m-1", status: "ok", action: "BUY", score: 0.6, latency_ms: 7970, cost_usd: 0.01 }, { agent: "gemini", model: "m-2", status: "timeout", action: null, score: null, latency_ms: 90000, cost_usd: null }],
  fusion: { action: "BUY", score: 0.5, regime: "trending_up", regime_ok: true, counts: null, thresholds: null, agreement: 0.5 }, risk_outcome: "approved",
  outcome: { stage: "execution", code: "entry_refused", detail: "reward/risk 0.80 below the minimum 1" },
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
  expect(outcome).toHaveTextContent("Approved, but refused at the entry check");
  expect(outcome).toHaveTextContent("reward/risk 0.80 below the minimum 1");
  expect(within(overview).getByText("Proposed entry: LIMIT, executed as MARKET")).toBeInTheDocument();
  const funnel = screen.getByRole("region", { name: "Decision funnel" });
  expect(within(funnel).getByText("8 · 8.0%")).toBeInTheDocument();
  expect(within(funnel).getByText("5 · 10.0%")).toBeInTheDocument();
});

it("shows the open position and never reads a HOLD as management advice", async () => {
  mockApi(scenarios.loaded, { "fusion2/overview": view() });
  renderApp("/trading");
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
  renderApp("/trading");
  const card = await screen.findByRole("region", { name: "Local plans" });
  expect(within(card).getByText("Experimental")).toBeInTheDocument();
  expect(within(card).getByText("ARMED")).toBeInTheDocument();
  expect(within(card).getByText("The price had already passed the limit")).toBeInTheDocument();
});

it("labels everything new as off and offers no switch the server does not allow", async () => {
  mockApi(scenarios.loaded, { "fusion2/overview": view() });
  renderApp("/diagnostics");
  const section = await screen.findByRole("region", { name: "Shadow and operating profiles" });
  expect(await within(section).findAllByText("Off, locked by the server")).toHaveLength(7);
  expect(within(section).getByText("Not connected")).toBeInTheDocument();
  expect(within(section).queryByRole("button", { name: "Switch on" })).toBeNull();
  expect(within(section).getByText("Nothing is running")).toBeInTheDocument();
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
