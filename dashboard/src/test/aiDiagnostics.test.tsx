import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const outcome = (trades: number, wins: number, avg: number | null) => ({
  trades, wins, win_rate: trades ? wins / trades : null, avg_r: avg, total_r: avg === null ? null : avg * trades,
  profit: 0, profit_factor: null, sample_ok: trades >= 30,
});
const base = scenarios.loaded["ai-diagnostics"] as Record<string, unknown>;
const view = {
  ...base,
  window: { trades: 4, limit: 2000, min_sample: 30, result_unknown: 2, first_opened_at: "2026-11-20T10:00:00+00:00", last_closed_at: "2026-11-20T14:00:00+00:00" },
  summary: { ...outcome(4, 2, 0.225), profit: 90, profit_factor: 1.6 },
  agents: [{
    agent_id: "gemini", models: ["gemini-model"], trades_seen: 4, aligned: 1, opposed: 3, hold: 0, failed: 0,
    directional_hit_rate: 0.75, aligned_win_rate: 1, aligned_avg_r: 0.4, aligned_total_r: 0.4, opposed_trades_lost: 2,
    confidence_on_wins: 0.8, confidence_on_losses: null, sample_ok: false,
  }],
  activity: [{ agent_id: "gemini", outputs: 10, ok_rate: 0.9, buy: 3, sell: 4, hold: 2, avg_confidence: 0.7, median_latency_ms: 1200, cost_usd: 0.1 }],
  frequency: {
    fused: { runs: 10, buy: 2, sell: 1, hold: 7, hold_share: 0.7 },
    hold_reasons: { quorum_not_met: 4, all_agents_hold: 3 },
    directional_decisions: 3, opened_paper: 2, conversion_rate: 2 / 3,
    agents: [{ agent_id: "gemini", outputs: 10, buy: 3, sell: 4, hold: 2, failed: 1, hold_share: 2 / 9 }],
    by_epoch: [], runs_considered: 10,
  },
  pairwise: [{ agents: ["claude", "gemini"], runs_both_answered: 4, both_directional: 4, same_side: 1, agreement_rate: 0.25 }],
  consensus: {
    by_aligned_agents: [{ aligned_agents: 2, ...outcome(3, 1, 0.1) }],
    by_agreement_ratio: [{ bucket: "1.00", ...outcome(1, 1, 0.4) }],
    contested: outcome(3, 1, 0.1), uncontested: outcome(1, 1, 0.4),
  },
  calibration: [{ bucket: "0.7-0.8", low: 0.7, high: 0.8, ...outcome(2, 1, 0.5) }],
  plan: {
    exits: [{ reason: "expired", share: 0.5, avg_held_fraction: 1, ...outcome(2, 1, -0.05) }],
    stop: { hits: 1, avg_r: -1, early_hits: 1, early_share: 1, structure_stop_share: 0 },
    target: { hits: 1, avg_r: 2, avg_planned_reward_risk: 2 },
    expiry: { expired: 2, share: 0.5, in_profit: 1, avg_r: -0.05, median_planned_minutes: 240 },
    entry: { median_spread_to_stop: 0.03, avg_exit_slippage: 0.05 },
  },
  epochs: [{ epoch: "v03.5.0 · fusion abcdef01 · profile current@1", first_opened_at: "2026-11-20T10:00:00+00:00", last_opened_at: "2026-11-20T12:00:00+00:00", ...outcome(4, 2, 0.225) }],
  policy: { ...(base.policy as object), trades_in_protected_window: 3, learning_eligible_trades: 1 },
};

it("shows real diagnostics: agents, consensus, plan and epochs (A7)", async () => {
  mockApi(scenarios.loaded, { "ai-diagnostics": view });
  renderApp("/diagnostics");
  const agents = await screen.findByRole("region", { name: "Agents and the PAPER trades" });
  expect(await within(agents).findByText("gemini")).toBeInTheDocument();
  expect(within(agents).queryByText(/%/)).not.toBeInTheDocument(); // a shared result is no agent's win rate
  expect(within(agents).getByText("1 / 3 / 0")).toBeInTheDocument();
  const summary = screen.getByRole("region", { name: "Outcome summary" });
  expect(within(summary).getByText("+0.23 R")).toBeInTheDocument();
  expect(within(summary).getByText("Small sample")).toBeInTheDocument();
  expect(screen.getByText(/3 of these trades lie in the protected hold-out window/)).toBeInTheDocument();
  expect(screen.getByText(/2 closed trades have no known result/)).toBeInTheDocument();
  const plan = screen.getByRole("region", { name: "Trade plan effectiveness" });
  expect(within(plan).getByText("Time limit")).toBeInTheDocument();
  expect(screen.getByText("v03.5.0 · fusion abcdef01 · profile current@1")).toBeInTheDocument();
  const frequency = screen.getByRole("region", { name: "Signal frequency" });
  expect(within(frequency).getByText("70.0%")).toBeInTheDocument();
  expect(within(frequency).getByText("Quorum not met")).toBeInTheDocument();
  expect(within(frequency).getByText("2 of 3")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Evidence \(JSON\)/ })).toHaveAttribute("href", "/api/v1/ai-diagnostics/evidence");
});

it("says there is nothing yet instead of inventing numbers, and filters by period", async () => {
  const { calls } = mockApi(scenarios.empty);
  renderApp("/diagnostics");
  expect((await screen.findAllByText("No closed AI-signal PAPER trade in this period.")).length).toBeGreaterThan(0);
  const [first, second] = screen.getAllByLabelText("Period"); // Fusion performance and Advanced diagnostics share one period
  fireEvent.change(first!, { target: { value: "30" } });
  await waitFor(() => expect(calls.some((c) => c.url.startsWith("/api/v1/ai-diagnostics?since="))).toBe(true));
  expect(second).toHaveValue("30");
});

it("never shows a 60-minute probability figure under the name of the PAPER win rate, and lists unreadable answers by shape", async () => {
  mockApi(scenarios.loaded, { "ai-diagnostics": view, "ai-diagnostics/malformed": { max_entries: 50, max_age_days: 14, entries: [
    { at: "2026-12-20T10:00:00+00:00", provider: "nvidia", model: "m", error_type: "MalformedResponseError", parser_error: "no JSON object", response_chars: 812, finish_reason: "stop", tokens_out: 300 }] } });
  renderApp("/diagnostics");
  expect(await screen.findByRole("region", { name: "Confidence and PAPER wins" })).toBeInTheDocument();
  const list = screen.getByRole("region", { name: "Answers that could not be read" });
  expect(await within(list).findByText("no JSON object")).toBeInTheDocument();
  expect(within(list).getByText("812")).toBeInTheDocument();
});

it("shows recorded shadow experiments with arms, horizons and agents (A7 V3)", async () => {
  const h = (avg: number | null, trades: number, missed: number) => ({
    trades, win_rate: null, avg_net_r: avg, median_mfe_r: null, median_mae_r: null, direction_rate: 0.5, missed, holds_measurable: 18, brier: 0.25,
  });
  const by = { "5": h(null, 0, 0), "15": h(0.2, 2, 0), "30": h(0.7, 2, 3), "60": h(-0.35, 2, 7), "120": h(-0.4, 2, 11), "240": h(-0.6, 2, 14) };
  mockApi(scenarios.loaded, {
    "ai-diagnostics": view,
    "ai-diagnostics/experiments": { experiments: [{
      kind: "a7_experiment", key: "exp1", version: 1, sha256: "a".repeat(64), created_at: "2026-11-30T16:00:00+00:00", created_by: "op",
      content: { schema: "techi-a7-exp1-results/1", authorization_ref: "OP-1", calls: 160, spent_usd: 2.66, caveats: ["20 scenarios"],
        restrictions: { independent_validation: false, prompt_tuning: false, learning: false },
        arms: { A: { decisions: { HOLD: 18, BUY: 2 }, trade_rate: 0.1, hold_reasons: {}, by_horizon: by, avoided_losses: {} } },
        agents: { "V1:gpt": { decisions: { HOLD: 19 }, hold_rate: 0.95, invalid: 0, errors: 0, by_horizon: by } } },
    }] },
  });
  renderApp("/diagnostics");
  const section = await screen.findByRole("region", { name: "Recorded V1 / V2 / V3 comparisons" });
  expect(await within(section).findByText("V1: current prompts + live fusion")).toBeInTheDocument();
  expect(within(section).getByText("Engineering diagnostic: not validation, not for tuning")).toBeInTheDocument();
  expect(within(section).getByText("V1:gpt")).toBeInTheDocument();
  expect(within(section).getByText("95%")).toBeInTheDocument();
  expect(within(section).getAllByText("−0.35 R").length).toBeGreaterThan(0);
});

it("shows the tokens of each provider with the way to the costs, snapshot coverage, zero-call replay and the estimated saving (A7)", async () => {
  mockApi(scenarios.loaded, {
    "ai-diagnostics": {
      ...view,
      costs: {
        providers: [{ agent_id: "gemini", model: "gemini-4-hydrogen", calls: 10, avg_input_tokens: 8959, avg_output_tokens: 3032, avg_reasoning_tokens: 2400,
          reasoning_reported: 10, avg_cached_tokens: null, cached_reported: 0, cost_usd: 0.36, cost_per_call: 0.036 }],
        analyses: 10, total_cost_usd: 0.66, cost_per_analysis: 0.066, actionable_signals: 2, cost_per_actionable_signal: 0.33, paper_trades: 1, cost_per_paper_trade: 0.66,
      },
      snapshots: { runs: 3, with_snapshot: 1, coverage: 1 / 3, protected_window: 1, learning_eligible: 0, prompt_versions: {} },
    },
    "ai-diagnostics/replay": {
      schema: "techi-a7-recorded-replay/1", ai_calls: 0, runs_with_snapshot: 1, integrity: { v1_live_reproduces_recorded: 1, compared: 1 },
      variants: { "V1-live": { decisions: { HOLD: 1 }, same_as_recorded: 1, changed_vs_recorded: 0, outside_live_bounds: false },
        "V1-quorum1": { decisions: { BUY: 1 }, same_as_recorded: 0, changed_vs_recorded: 1, outside_live_bounds: true } },
      compatibility: {}, outcomes: "not computed",
    },
    "ai-diagnostics/cost-optimization": { runs: 1, input_reduction: 0.44, analysis_cost_now: 0.065, analysis_cost_compact_cached: 0.044, saving_per_analysis: 0.021, saving_share: 0.32, live_requests_changed: false },
  });
  renderApp("/diagnostics");
  const cost = await screen.findByRole("region", { name: "Tokens per call" });
  expect(within(cost).getByRole("link", { name: "Costs are in Usage and cost" })).toHaveAttribute("href", "/signals?view=usage");
  expect(within(cost).getByText("2,400")).toBeInTheDocument();
  expect(await within(cost).findByText("gemini-4-hydrogen")).toBeInTheDocument();
  expect(within(cost).getByText("not reported")).toBeInTheDocument();
  const replay = screen.getByRole("region", { name: "Decision snapshots and replay" });
  expect(await within(replay).findByText("diagnostic only")).toBeInTheDocument();
  expect(within(replay).getByText("100%")).toBeInTheDocument();
  expect(await within(replay).findByText("44%")).toBeInTheDocument();
});

it("shows AI cost & usage with budget warnings and saves warnings only (A7)", async () => {
  const usage = scenarios.loaded["ai-usage"] as Record<string, unknown>;
  const day = { day: "2026-11-30", calls: 4, analyses: 1, input_tokens: 32000, output_tokens: 3600, reasoning_tokens: 1200, reasoning_reported: 4, cached_tokens: 0, cached_reported: 0, usd: 0.08 };
  const data = {
    ...usage,
    today: { usd: 0.08, calls: 4 },
    month: { start: "2026-11-01", usd: 1.5, analyses: 20, projected_usd: 1.55, projected_usd_7d_rate: 2.1, cost_per_analysis: 0.075, actionable_signals: 3, cost_per_actionable_signal: 0.5, paper_trades: 1, cost_per_paper_trade: 1.5 },
    by_day: [day],
    budget: { daily_usd: 0.1, monthly_usd: 1.0, warn_at: 0.8, limit_mode: "warn_only", daily: { used: 0.08, level: "warn" },
      monthly: { used: 1.5, level: "over", projected_level: "over" }, enforcement: { active: false, scheduler_affected: false, note: "warnings only" } },
  };
  const { calls } = mockApi(scenarios.loaded, { "ai-diagnostics": view, "ai-usage": data, "settings/ai-budget": data });
  renderApp("/signals?view=usage");
  const section = await screen.findByRole("region", { name: "AI cost and usage" });
  expect(await within(section).findByText("Month to date")).toBeInTheDocument();
  expect(within(section).getByText(/Near budget/)).toBeInTheDocument();
  expect(within(section).getByText(/Over budget/)).toBeInTheDocument();
  expect(within(section).getByText("1,200")).toBeInTheDocument();
  fireEvent.change(within(section).getByLabelText("Daily budget (USD)"), { target: { value: "2" } });
  fireEvent.click(within(section).getByRole("button", { name: "Save warnings" }));
  await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url === "/api/v1/settings/ai-budget")).toBe(true));
  const put = calls.find((c) => c.method === "PUT" && c.url === "/api/v1/settings/ai-budget");
  expect(put?.body).toMatchObject({ daily_usd: 2, limit_mode: "warn_only" });
  expect(await screen.findByRole("region", { name: "Snapshot evidence" })).toBeInTheDocument();
});
